"""DataApiClient — thin httpx wrapper for the official YouTube Data API v3.

Key required. Used for:

- ``comments.list?id=…`` — exact ``snippet.publishedAt`` per comment
  (≤50 IDs per call at runtime — see ``_MAX_IDS_PER_CALL``; 1 quota
  unit/call).
- ``commentThreads.list?channelId=…`` — a channel's full cross-video
  comment history (1 quota unit/call, ``pageToken`` pagination).

Rate limiting: the project limit is 60 requests/minute, so a politeness
delay (default 1.0 s) is enforced between calls. Quota usage is tracked and
reported; a 403 ``quotaExceeded`` stops the run with a clear error.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .innertube import RateLimiter, with_retries
from .parsetypes import (
    DataApiCommentItem,
    DataApiCommentThreadItem,
    DataApiVideoItem,
)

log = logging.getLogger(__name__)

_BASE = "https://www.googleapis.com/youtube/v3"
# Validated 12.10.2026: the id filter 400s above ~50 ids per call (the
# documented "≤100" is not honored at runtime).
_MAX_IDS_PER_CALL = 50

# 403 reasons that are permanent — retrying is pointless.
_PERMANENT_REASONS = {
    "commentsDisabled",
    "keyInvalid",
    "ipRefererBlocked",
    "forbidden",
    "dailyLimitExceeded",
}


class DataApiError(RuntimeError):
    """Data API v3 failure (with the API reason when available)."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason


class QuotaExceeded(DataApiError):
    """Daily quota exhausted — stop the run."""


class OperationNotSupported(DataApiError):
    """``operationNotSupported`` (e.g. pre-2009 comments on the id filter)."""


class DataApiClient:
    """Official Data API v3 client (key required)."""

    def __init__(
        self,
        api_key: str,
        delay: float = 1.0,
        jitter: bool = False,
        timeout: float = 30.0,
        max_retries: int = 3,
        session: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("DataApiClient requires a non-empty API key")
        self._key = api_key
        self._limiter = RateLimiter(delay, jitter)
        self._timeout = timeout
        self._max_retries = max_retries
        self._session = session or httpx.Client(timeout=timeout)
        self.quota_used = 0
        self.requests_made = 0

    # -- low level ---------------------------------------------------------- #
    def _get(self, path: str, params: dict[str, Any]) -> dict:
        params = dict(params)
        params["key"] = self._key

        def _attempt() -> dict:
            resp = self._session.get(f"{_BASE}{path}", params=params)
            self.requests_made += 1
            if resp.status_code == 403:
                reason = self._reason(resp)
                if reason == "quotaExceeded":
                    raise QuotaExceeded(
                        f"Data API quota exceeded ({self.quota_used} units used this run). "
                        "Daily quota resets at midnight PDT."
                    )
                if reason == "operationNotSupported":
                    raise OperationNotSupported(
                        "operationNotSupported (typically pre-2009 comments on the id filter)"
                    )
                if reason in _PERMANENT_REASONS:
                    # No retry: the condition will not go away.
                    raise DataApiError(f"Data API 403 ({reason})", reason)
                raise DataApiError(f"Data API 403 ({reason or 'unknown'})", reason)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise DataApiError(f"HTTP {resp.status_code} from {path}")
            resp.raise_for_status()
            data = resp.json()
            self.quota_used += 1  # 1 unit per call for both endpoints
            return data

        def _retryable(e: Exception) -> bool:
            # Permanent failures: no point retrying.
            if isinstance(e, (QuotaExceeded, OperationNotSupported)):
                return False
            if isinstance(e, DataApiError) and e.reason in _PERMANENT_REASONS:
                return False
            return isinstance(e, (httpx.HTTPError, DataApiError, json.JSONDecodeError))

        return with_retries(
            self._limiter, self._max_retries, 30.0, f"Data API {path}", _attempt,
            _retryable, error_cls=DataApiError,
        )

    @staticmethod
    def _reason(resp: httpx.Response) -> str:
        try:
            return resp.json().get("error", {}).get("errors", [{}])[0].get("reason", "")
        except Exception:
            return ""

    # -- endpoints ---------------------------------------------------------- #
    def video_snippet(self, video_id: str) -> DataApiVideoItem:
        """``videos.list?part=snippet`` for one id → the item dict ({} if absent).

        1 quota unit. Used for the input video's exact ``snippet.publishedAt``
        (ISO 8601) — the InnerTube watch page carries only a locale-formatted
        date, at best.
        """
        data = self._get("/videos", {"part": "snippet", "id": video_id})
        items = data.get("items", [])
        return items[0] if items else {}

    def comments_list(self, comment_ids: list[str]) -> list[DataApiCommentItem]:
        """``comments.list`` for up to 50 ids → list of item dicts.

        Each item has ``id`` and ``snippet`` (``publishedAt`` exact ISO 8601,
        ``likeCount``, ``textDisplay``, ``videoId``, ``authorChannelId``).
        """
        if not comment_ids:
            return []
        if len(comment_ids) > _MAX_IDS_PER_CALL:
            raise ValueError(f"at most {_MAX_IDS_PER_CALL} ids per call")
        data = self._get("/comments", {"part": "snippet", "id": ",".join(comment_ids)})
        return data.get("items", [])

    def comment_threads_list(
        self, channel_id: str, page_token: str | None = None
    ) -> tuple[list[DataApiCommentThreadItem], str | None]:
        """``commentThreads.list?allThreadsRelatedToChannelId=…`` →
        (items, next_page_token).

        Returns the comment threads of all the channel's videos + the
        channel comments. (The ``channelId`` filter is documented in the
        discovery schema but 404s at runtime — see crossvideo.py.) Callers
        must filter for comments *posted by* the channel.
        """
        params: dict[str, Any] = {
            "part": "snippet",
            "allThreadsRelatedToChannelId": channel_id,
            "maxResults": 100,
            "textFormat": "plainText",
        }
        if page_token:
            params["pageToken"] = page_token
        data = self._get("/commentThreads", params)
        return data.get("items", []), data.get("nextPageToken")

    def close(self) -> None:
        self._session.close()
