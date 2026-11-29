"""CrossVideoFetcher — per-commenter cross-video comment history.

Uses Data API v3 ``commentThreads.list`` with ``pageToken`` pagination to
collect a channel's cross-video comment history, producing new ``Comment``
rows (with ``video_id`` and exact ``published_at``) and new ``Video`` rows
for the videos discovered.

Endpoint note (validated 12.10.2026 against the live API + discovery
schema): the ``channelId`` filter is documented in the discovery schema
("Returns the comment threads for all the channel comments") but returns
HTTP 404 at runtime — it is not implemented server-side. The working
alternative is ``allThreadsRelatedToChannelId`` (works with a plain API
key), which returns the comment threads of *all the channel's videos* plus
the channel comments. We therefore fetch those threads (bounded by a page
cap) and keep only the comments **posted by** the channel
(``snippet.authorChannelId.value == channel_id``). For small channels this
is complete; for very large channels it is best-effort (capped).
"""

from __future__ import annotations

import logging

from .datapi import DataApiClient, DataApiError, QuotaExceeded
from .models import Comment, Video
from .parsetypes import DataApiCommentItem, DataApiCommentSnippet

log = logging.getLogger(__name__)

_DEFAULT_MAX_PAGES = 20  # 20 × 100 threads = 2000 threads per commenter


def _is_by(snippet: DataApiCommentSnippet, channel_id: str) -> bool:
    author = snippet.get("authorChannelId", {})
    return author.get("value", "") == channel_id if isinstance(author, dict) else False


def _snippet_comment(
    item: DataApiCommentItem, parent_id: str | None, is_reply: bool
) -> dict | None:
    """Data API comment item → comment dict.

    The comment ``id`` lives on the item, not in the snippet (Data API v3
    shape) — the snippet carries only the content/author fields.
    """
    cid = item.get("id", "")
    if not cid:
        return None
    snippet = item.get("snippet", {})
    author = snippet.get("authorChannelId", {})
    channel_id = author.get("value", "") if isinstance(author, dict) else ""
    text = snippet.get("textDisplay", "")
    return {
        "id": cid,
        "commenter_channel_id": channel_id,
        "video_id": snippet.get("videoId", ""),
        "text": text,
        "length": len(text),
        "published_at": snippet.get("publishedAt", ""),
        "like_count": snippet.get("likeCount"),
        "is_reply": is_reply,
        "parent_id": parent_id,
        "source": "cross-video",
    }


class CrossVideoFetcher:
    """Fetch all comments posted by a channel across YouTube (best effort)."""

    def __init__(
        self,
        api: DataApiClient,
        captured_at: str,
        max_pages: int = _DEFAULT_MAX_PAGES,
    ) -> None:
        self._api = api
        self._captured_at = captured_at
        self._max_pages = max(1, max_pages)

    def fetch_commenter(self, channel_id: str) -> tuple[list[Comment], list[Video], bool]:
        """All comments posted by ``channel_id`` → (comments, videos, ok).

        ``ok`` is False when the API failed (the caller must not mark the
        commenter as done in that case, so a later run can retry).
        """
        comments: list[Comment] = []
        videos: dict[str, Video] = {}
        page_token: str | None = None
        ok = True
        pages = 0
        while True:
            pages += 1
            try:
                items, page_token = self._api.comment_threads_list(channel_id, page_token)
            except QuotaExceeded:
                # Quota exhaustion stops the run with a clear error (matches
                # harvest mode and the datapi.py contract) — continuing would
                # fail every remaining commenter after retries.
                raise
            except DataApiError as e:
                log.warning("cross-video fetch failed for %s: %s", channel_id, e)
                ok = False
                break
            for item in items:
                snippet = item.get("snippet", {})
                # The comment id lives on the item, not in the snippet —
                # keep the item for the reply parent_id.
                top_item = snippet.get("topLevelComment")
                top_snippet = top_item.get("snippet", {}) if top_item else {}
                if top_item and _is_by(top_snippet, channel_id):
                    c = _snippet_comment(top_item, None, False)
                    if c:
                        comments.append(Comment(**c))
                        self._track_video(c["video_id"], videos)
                for reply in snippet.get("replies", {}).get("comments", []):
                    r_snippet = reply.get("snippet", {})
                    if _is_by(r_snippet, channel_id):
                        parent_id = top_item.get("id") if top_item else None
                        rc = _snippet_comment(reply, parent_id, True)
                        if rc:
                            comments.append(Comment(**rc))
                            self._track_video(rc["video_id"], videos)
            if not page_token:
                break
            if pages >= self._max_pages:
                log.info(
                    "cross-video: page cap reached for %s (%d pages) — result may be partial",
                    channel_id, pages,
                )
                break
        return comments, list(videos.values()), ok

    def _track_video(self, vid: str, videos: dict[str, Video]) -> None:
        if vid and vid not in videos:
            videos[vid] = Video(
                id=vid,
                url=f"https://www.youtube.com/watch?v={vid}",
                title="",
                is_input=False,
                captured_at=self._captured_at,
            )
