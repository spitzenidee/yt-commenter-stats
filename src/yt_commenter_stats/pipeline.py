"""Pipeline — owns the stages + cleanup for both run modes.

Mode A (``harvest``, default):
  1. Resolve video URL → id, title, comment count      (CommentHarvester)
  2. Walk comment section (continuation pagination)    (CommentHarvester)
  3. Enrich every comment with exact publishedAt       (TimestampEnricher)
  4. Dedup distinct commenter channel ids              (Pipeline)
  5. Enrich each commenter (capped, prioritized)       (ChannelEnricher)
  6. Persist to sqlite                                 (Store)
  7. Render static site                                (SiteBuilder)
  8. Write run-config.json (key redacted)              (Store)
  9. Clean up temp/intermediate files                  (Pipeline)

Mode B (``cross-video-only``): separate later run against an existing output
dir. Reads everything already in sqlite and only fetches what is missing
(``cross_video_done`` guard), appends to the DB, re-renders the site, and
appends a run record.

Mode C (``enrich-only``): separate later run against an existing output dir.
Enriches the commenters that a previous run left unenriched (the
``--max-commenters`` cap was reached), capped again by ``--max-commenters``,
prioritized by comment count. Upserts the enriched rows, re-renders the
site, and appends a run record.

Mode D (``publish``): no YouTube calls at all (no API key needed). Stages
the publishable site files and deploys them to Netlify and/or GitHub
Pages (``--target netlify|github|both``); targets run independently, one
failure does not block the other.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from .config import Config
from .crossvideo import CrossVideoFetcher
from .datapi import DataApiClient, DataApiError
from .enrich import ChannelEnricher, TimestampEnricher
from .innertube import InnertubeClient, InnertubeError, extract_video_info
from .models import Comment, Commenter, Video
from .publish import PublishError, find_input_video, publish_site, stage_site
from .site import SiteBuilder, build_payload, resolve_site_dir
from .store import Store, utcnow_iso

log = logging.getLogger(__name__)

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video_id(url_or_id: str) -> str:
    """Video URL (watch/youtu.be/shorts/embed) or bare 11-char id → id."""
    s = url_or_id.strip()
    if _VIDEO_ID_RE.match(s):
        return s
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})", s)
    if m:
        return m.group(1)
    raise ValueError(f"Could not extract a YouTube video id from: {url_or_id!r}")


class CommentHarvester:
    """Stages 1–2: resolve the video + walk the comment section."""

    def __init__(self, client: InnertubeClient, cfg: Config,
                 datapi: DataApiClient | None = None) -> None:
        self._client = client
        self._cfg = cfg
        self._datapi = datapi  # optional: guaranteed publish-date fallback

    def resolve_video(self, video_id: str, captured_at: str) -> Video:
        data = self._client.watch_page(video_id)
        info = extract_video_info(data)
        if not info["continuation"]:
            raise InnertubeError(
                "No comments continuation found on the watch page — "
                "comments may be disabled for this video."
            )
        video = Video(
            id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=info["title"],
            comment_count=info["comment_count"],
            is_input=True,
            captured_at=captured_at,
            published_at=self._resolve_published_at(video_id, info.get("published_at", "")),
        )
        log.info(
            "Video: %r (stated comments: %s, published: %s)",
            video.title, video.comment_count, video.published_at or "unknown",
        )
        self._continuation = info["continuation"]
        return video

    def _resolve_published_at(self, video_id: str, from_innertube: str) -> str:
        """Input video's publish date: InnerTube best-effort, then the
        guaranteed Data API v3 ``videos.list?part=snippet`` fallback
        (exact ISO 8601, 1 quota unit, input video only). A failed fallback
        never breaks the run — the release-age basis is simply unavailable.
        """
        if from_innertube:
            return from_innertube
        if self._datapi is None:
            return ""
        try:
            snippet = self._datapi.video_snippet(video_id)
        except DataApiError as e:
            log.warning("Publish-date fallback (Data API videos.list) failed: %s", e)
            return ""
        published_at = (snippet.get("snippet") or {}).get("publishedAt", "")
        if published_at:
            log.info("Video published %s (Data API fallback)", published_at)
        return published_at

    def harvest(self, video: Video) -> list[Comment]:
        """Walk the comment section (top-level; replies if enabled)."""
        comments: list[Comment] = []
        seen: set[str] = set()
        token: str | None = getattr(self, "_continuation", None)
        page = 0
        while token:
            page += 1
            items, token, reply_tokens = self._client.comments_page(token)
            for c in items:
                if c["id"] in seen:
                    continue
                seen.add(c["id"])
                comments.append(Comment(
                    id=c["id"],
                    commenter_channel_id=c["channel_id"],
                    video_id=video.id,
                    text=c["text"],
                    length=len(c["text"]),
                    like_count=c["like_count"],
                    is_reply=False,
                    parent_id=None,
                    source="harvest",
                    relative_time=c["relative_time"],
                ))
                if self._cfg.max_comments and len(comments) >= self._cfg.max_comments:
                    break
            # Replies (opt-in): fetch the continuation of each thread.
            if self._cfg.include_replies:
                for parent_id, rt in reply_tokens:
                    ritems, _, _ = self._client.comments_page(rt)
                    for c in ritems:
                        if c["id"] in seen:
                            continue
                        seen.add(c["id"])
                        comments.append(Comment(
                            id=c["id"],
                            commenter_channel_id=c["channel_id"],
                            video_id=video.id,
                            text=c["text"],
                            length=len(c["text"]),
                            like_count=c["like_count"],
                            is_reply=True,
                            parent_id=parent_id,
                            source="harvest",
                            relative_time=c["relative_time"],
                        ))
                        if self._cfg.max_comments and len(comments) >= self._cfg.max_comments:
                            break
                    if self._cfg.max_comments and len(comments) >= self._cfg.max_comments:
                        break
            log.info("Page %d: +%d comments (total %d)", page, len(items), len(comments))
            if self._cfg.max_comments and len(comments) >= self._cfg.max_comments:
                break
        if (
            self._cfg.max_comments == 0
            and video.comment_count
            and len(comments) < video.comment_count * 0.5
        ):
            log.warning(
                "Harvested %d comments but the video states %d — InnerTube "
                "pagination may have stopped early.", len(comments), video.comment_count,
            )
        return comments


class Pipeline:
    """Owns stages + cleanup for both modes."""

    def __init__(self, cfg: Config, argv: list[str]) -> None:
        self.cfg = cfg
        self.argv = argv
        self.output_dir = Path(cfg.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._tmp_dir = self.output_dir / ".tmp"
        # Publish mode makes no YouTube API calls — no clients, no key.
        if cfg.publish:
            self._innertube = None
            self._datapi = None
        else:
            self._innertube = InnertubeClient(delay=cfg.delay, jitter=cfg.jitter)
            self._datapi = DataApiClient(api_key=cfg.api_key, delay=cfg.delay, jitter=cfg.jitter)
        self._store: Store | None = None

    # -- public ------------------------------------------------------------- #
    def run(self) -> None:
        started_at = utcnow_iso()
        try:
            if self.cfg.publish:
                self._run_publish()
            elif self.cfg.cross_video_only:
                self._run_cross_video_only(started_at)
            elif self.cfg.enrich_only:
                self._run_enrich_only(started_at)
            else:
                self._run_harvest(started_at)
        finally:
            self._cleanup()
            if self._innertube is not None:
                self._innertube.close()
            if self._datapi is not None:
                self._datapi.close()
            if self._store is not None:
                self._store.close()

    # -- mode A ------------------------------------------------------------- #
    def _run_harvest(self, started_at: str) -> int:
        # YouTube modes always have both clients (publish mode does not).
        assert self._innertube is not None and self._datapi is not None
        cfg = self.cfg
        if not cfg.video_url:
            raise ValueError("harvest mode requires a video URL")
        video_id = extract_video_id(cfg.video_url)
        captured_at = started_at

        # Stage 1+2: resolve + harvest (datapi = guaranteed publish-date
        # fallback for the input video).
        harvester = CommentHarvester(self._innertube, cfg, self._datapi)
        video = harvester.resolve_video(video_id, captured_at)
        comments = harvester.harvest(video)
        log.info("Harvested %d comments", len(comments))
        if not comments:
            log.warning("No comments harvested — nothing to do.")

        # Stage 3: exact timestamps (Data API v3).
        enricher = TimestampEnricher(self._datapi)
        n_ts = enricher.enrich(comments)
        log.info("Enriched %d comments with exact publishedAt", n_ts)

        # Stage 4: dedup commenters.
        counts: dict[str, int] = {}
        for c in comments:
            if c.commenter_channel_id:
                counts[c.commenter_channel_id] = counts.get(c.commenter_channel_id, 0) + 1
        commenters = [
            Commenter(channel_id=cid, name="") for cid in sorted(counts)
        ]
        log.info("Distinct commenters: %d", len(commenters))

        # Stage 5: channel 'who' enrichment (capped, prioritized).
        channel_enricher = ChannelEnricher(
            self._innertube, cap=cfg.max_commenters, concurrency=cfg.concurrency
        )
        n_enr = channel_enricher.enrich(commenters, counts)
        log.info("Enriched %d commenters", n_enr)

        # Stage 6: persist.
        self._store = Store(self.output_dir, fresh=True)
        self._store.upsert_many([video], commenters, comments)

        # Stage 7: site.
        self._render_site(captured_at)

        # Optional inline cross-video (append + re-render, same run).
        if cfg.cross_video:
            commenters = self._store.load_commenters()
            self._fetch_cross_video(commenters, captured_at)

        # Stage 8: run config (one record per process invocation).
        # Distinct mode label for inline cross-video (provenance clarity).
        mode = "harvest+cross-video" if cfg.cross_video else "harvest"
        self._finish_run(started_at, mode, len(comments))
        return len(comments)

    # -- mode B ------------------------------------------------------------- #
    def _run_cross_video_only(self, started_at: str) -> int:
        assert self._datapi is not None
        db = self.output_dir / "comments.db"
        if not db.is_file():
            raise FileNotFoundError(
                f"No comments.db in {self.output_dir} — run a harvest first."
            )
        self._store = Store(self.output_dir, fresh=False)
        commenters = self._store.load_commenters()
        if not commenters:
            raise ValueError("The existing DB has no commenters — nothing to fetch.")
        added = self._fetch_cross_video(commenters, started_at)
        self._finish_run(started_at, "cross-video-only", added)
        return added

    def _run_enrich_only(self, started_at: str) -> int:
        """Mode C: enrich the commenters a previous run left unenriched.

        The harvest caps channel 'who' enrichment at ``--max-commenters``
        (prioritized by comment count); everyone beyond the cap is stored
        with an empty name and ``enriched=0``. This mode fills those in —
        again capped by ``--max-commenters`` per run, so a large remainder
        can be filled in over several runs. Returns # commenters enriched.
        """
        assert self._innertube is not None
        cfg = self.cfg
        db = self.output_dir / "comments.db"
        if not db.is_file():
            raise FileNotFoundError(
                f"No comments.db in {self.output_dir} — run a harvest first."
            )
        self._store = Store(self.output_dir, fresh=False)
        commenters = self._store.load_commenters()
        pending = [c for c in commenters if not c.enriched]
        if not pending:
            log.info(
                "All %d commenters are already enriched — nothing to do.",
                len(commenters),
            )
            self._finish_run(started_at, "enrich-only", 0)
            return 0
        log.info(
            "%d of %d commenters are not enriched (cap was %d) — enriching…",
            len(pending), len(commenters), cfg.max_commenters,
        )
        counts = self._store.comment_counts_by_commenter()
        channel_enricher = ChannelEnricher(
            self._innertube, cap=cfg.max_commenters, concurrency=cfg.concurrency
        )
        n_enr = channel_enricher.enrich(pending, counts)
        log.info("Enriched %d of %d remaining commenters", n_enr, len(pending))
        # Upsert only what got enriched (the upsert never clobbers existing
        # metadata; unenriched rows are left untouched for a later run).
        self._store.upsert_many([], [c for c in pending if c.enriched], [])
        self._render_site(started_at)
        # No comments are added in this mode — the run record stays honest
        # (comments_added=0); the enriched count is in the log line above.
        self._finish_run(started_at, "enrich-only", 0)
        return n_enr

    def _fetch_cross_video(self, commenters: list[Commenter], captured_at: str) -> int:
        cfg = self.cfg
        assert self._store is not None
        assert self._datapi is not None
        counts = self._store.comment_counts_by_commenter()
        # Default: top N by comment count on the input video; 0 = all not done.
        pending = [c for c in commenters if not c.cross_video_done]
        pending.sort(key=lambda c: (-counts.get(c.channel_id, 0), c.channel_id))
        targets = pending[: cfg.cross_video_limit] if cfg.cross_video_limit > 0 else pending
        log.info("Cross-video: fetching %d commenters (limit=%d)", len(targets), cfg.cross_video_limit)

        fetcher = CrossVideoFetcher(
            self._datapi, captured_at, max_pages=cfg.cross_video_max_pages
        )
        total_added = 0
        for i, c in enumerate(targets, 1):
            log.info("Cross-video %d/%d: %s (%s)", i, len(targets), c.name, c.channel_id)
            new_comments, new_videos, ok = fetcher.fetch_commenter(c.channel_id)
            self._store.upsert_many(new_videos, [], new_comments)
            if ok:
                # Only mark done on success so a later run can retry failures.
                c.cross_video_done = True
                c.cross_video_count = len(new_comments)
                self._store.upsert_commenter(c)
            total_added += len(new_comments)
            log.info("  +%d comments%s", len(new_comments), "" if ok else " (fetch failed — not marked done)")

        # Re-render the site with the appended data.
        self._render_site(captured_at)
        return total_added

    # -- mode D ------------------------------------------------------------- #
    def _run_publish(self) -> None:
        """Publish the rendered site (no YouTube clients, no API key).

        Stages the publishable files, runs the selected target(s)
        independently, prints the resulting URL(s), and raises if any
        target failed (→ non-zero exit).
        """
        cfg = self.cfg
        staged = stage_site(self.output_dir, cfg.single_file, cfg.site_dir)
        try:
            results = publish_site(
                cfg.target, staged,
                netlify_token=cfg.netlify_token, github_token=cfg.github_token,
            )
        finally:
            staged.close()

        print(f"\nPublished {staged.video_id} → {cfg.target}:")
        failures = 0
        for res in results:
            if res.ok:
                print(f"  {res.target}: {res.url}")
            else:
                failures += 1
                print(f"  {res.target}: FAILED — {res.error}")
        if failures:
            raise PublishError(f"{failures} of {len(results)} publish target(s) failed.")

    # -- shared ------------------------------------------------------------- #
    def _render_site(self, captured_at: str) -> None:
        assert self._store is not None
        videos = self._store.load_videos()
        commenters = self._store.load_commenters()
        comments = self._store.load_comments()
        input_video = find_input_video(videos)
        if input_video is None:
            raise ValueError("No input video in the store — cannot render site.")
        payload = build_payload(input_video, videos, commenters, comments, captured_at)
        site_dir = resolve_site_dir(self.cfg.site_dir)
        builder = SiteBuilder(site_dir, self.output_dir)
        builder.build(payload, single_file=self.cfg.single_file)

    def _finish_run(self, started_at: str, mode: str, comments_added: int) -> None:
        assert self._store is not None
        assert self._innertube is not None and self._datapi is not None
        finished_at = utcnow_iso()
        api_calls = self._innertube.requests_made + self._datapi.requests_made
        self._store.save_run_config(
            self.cfg, self.argv, mode, started_at, finished_at, api_calls, comments_added
        )
        log.info(
            "Run finished: mode=%s api_calls=%d quota_used=%d comments_added=%d",
            mode, api_calls, self._datapi.quota_used, comments_added,
        )

    def _cleanup(self) -> None:
        """Transient run: remove any temp/intermediate files."""
        if self._tmp_dir.exists():
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
