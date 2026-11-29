"""Enrichers: exact timestamps (Data API) + channel 'who' (InnerTube).

- ``TimestampEnricher`` batches comment IDs (50/call — the documented
  "≤100 ids" limit is not honored at runtime; >~50 ids in the ``id``
  filter returns HTTP 400, validated 12.10.2026) through
  ``DataApiClient.comments.list`` and maps ``snippet.publishedAt`` onto
  ``Comment.published_at``. ``operationNotSupported`` (pre-2009 comments)
  is handled gracefully: the offending comments are retried individually
  and, if they still fail, kept with an empty timestamp (warning logged).

- ``ChannelEnricher`` enriches distinct commenters via InnerTube ``/browse``
  (name, counts, country codes) + the channel about page (creation date,
  country name, view count, description, links). Capped and prioritized by
  comment count, rate-limited, low concurrency.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from .datapi import DataApiClient, OperationNotSupported
from .innertube import InnertubeClient, InnertubeError, parse_about, parse_browse
from .models import Comment, Commenter
from .parsetypes import DataApiCommentItem

log = logging.getLogger(__name__)

# Validated 12.10.2026: the id filter 400s above ~50 ids per call
# (the documented "≤100" is not honored at runtime).
_BATCH_SIZE = 50


class TimestampEnricher:
    """Attach exact ``published_at`` to comments via Data API v3."""

    def __init__(self, api: DataApiClient) -> None:
        self._api = api

    def enrich(self, comments: list[Comment]) -> int:
        """Fill ``published_at`` in place. Returns # comments enriched."""
        enriched = 0
        pending = [c for c in comments if not c.published_at]
        for i in range(0, len(pending), _BATCH_SIZE):
            batch = pending[i : i + _BATCH_SIZE]
            by_id = {c.id: c for c in batch}
            try:
                items = self._api.comments_list([c.id for c in batch])
            except OperationNotSupported:
                log.warning(
                    "operationNotSupported for a batch of %d ids — retrying individually",
                    len(batch),
                )
                items = self._enrich_individually(batch)
            for item in items:
                cid = item.get("id", "")
                comment = by_id.get(cid)
                if comment is None:
                    continue
                snippet = item.get("snippet", {})
                comment.published_at = snippet.get("publishedAt", "")
                if snippet.get("likeCount") is not None:
                    comment.like_count = int(snippet["likeCount"])
                if not comment.text and snippet.get("textDisplay"):
                    comment.text = snippet["textDisplay"]
                    comment.length = len(comment.text)
                enriched += 1
        missing = [c.id for c in comments if not c.published_at]
        if missing:
            log.warning("%d comments have no exact timestamp (pre-2009 or unavailable)", len(missing))
        return enriched


    def _enrich_individually(self, comments: list[Comment]) -> list[DataApiCommentItem]:
        items: list[DataApiCommentItem] = []
        for c in comments:
            try:
                items.extend(self._api.comments_list([c.id]))
            except OperationNotSupported:
                log.warning("comment %s: operationNotSupported — no exact timestamp", c.id)
            except Exception as e:  # noqa: BLE001 — keep going, best effort
                log.warning("comment %s: %s", c.id, e)
        return items


class ChannelEnricher:
    """Enrich commenter 'who' metadata (capped, prioritized, rate-limited)."""

    def __init__(
        self,
        client: InnertubeClient,
        cap: int = 500,
        concurrency: int = 2,
    ) -> None:
        self._client = client
        self._cap = cap
        self._concurrency = max(1, concurrency)

    def enrich(self, commenters: list[Commenter], comment_counts: dict[str, int]) -> int:
        """Enrich in place. ``comment_counts`` maps channel_id → # comments
        on the input video (prioritization). Returns # enriched."""
        # Prioritize by comment count (desc), then channel id (stable).
        ordered = sorted(
            commenters,
            key=lambda c: (-comment_counts.get(c.channel_id, 0), c.channel_id),
        )
        targets = ordered[: self._cap]
        skipped = len(ordered) - len(targets)
        if skipped > 0:
            log.info("Enriching %d of %d commenters (cap=%d)", len(targets), len(ordered), self._cap)

        enriched = 0
        with ThreadPoolExecutor(max_workers=self._concurrency) as pool:
            futures = {pool.submit(self._enrich_one, c): c for c in targets}
            for fut in as_completed(futures):
                c = futures[fut]
                try:
                    if fut.result():
                        enriched += 1
                except Exception as e:  # noqa: BLE001 — one channel must not kill the run
                    log.warning("Enrichment failed for %s (%s): %s", c.channel_id, c.name, e)
        return enriched

    def _enrich_one(self, c: Commenter) -> bool:
        ok = False
        try:
            browse = self._client.browse(c.channel_id)
            b = parse_browse(browse)
            if b["name"]:
                c.name = b["name"]
            if b["subscriber_count"] is not None:
                c.subscriber_count = b["subscriber_count"]
            if b["video_count"] is not None:
                c.video_count = b["video_count"]
            if b["available_countries"]:
                c.available_countries = b["available_countries"]
            ok = True
        except InnertubeError as e:
            log.warning("browse failed for %s: %s", c.channel_id, e)

        try:
            about = self._client.about_page(c.channel_id)
            a = parse_about(about)
            if a["name"] and not c.name:
                c.name = a["name"]
            if a["created_at"]:
                c.created_at = a["created_at"]
            if a["country"]:
                c.country = a["country"]
            if a["view_count"] is not None:
                c.view_count = a["view_count"]
            if a["description"]:
                c.description = a["description"]
            if a["links"]:
                c.links = a["links"]
            if a["subscriber_count"] is not None and c.subscriber_count is None:
                c.subscriber_count = a["subscriber_count"]
            if a["video_count"] is not None and c.video_count is None:
                c.video_count = a["video_count"]
            ok = True
        except InnertubeError as e:
            log.warning("about page failed for %s: %s", c.channel_id, e)

        if ok:
            c.enriched = True
        return ok
