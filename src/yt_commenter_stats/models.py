"""Data model: Video, Commenter, Comment dataclasses.

These are the in-memory representations of the sqlite rows. All timestamps
are ISO 8601 strings (UTC where known) so the models stay JSON-serializable
and deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Video:
    """A YouTube video (the input video, or one discovered via cross-video)."""

    id: str
    url: str
    title: str = ""
    comment_count: int | None = None  # stated comment count (sanity check)
    is_input: bool = False
    captured_at: str = ""  # ISO datetime of the run that first saw this video
    published_at: str = ""  # exact ISO 8601 publish date (Data API v3), best effort

    @property
    def watch_url(self) -> str:
        return self.url or f"https://www.youtube.com/watch?v={self.id}"


@dataclass
class Commenter:
    """A distinct commenter account (channel) with 'who' metadata.

    ``created_at`` is the channel creation (join) date as an ISO date
    (``YYYY-MM-DD``) — best effort, empty when not available.
    """

    channel_id: str
    name: str = ""
    country: str = ""  # country name from the about page (best effort)
    available_countries: list[str] = field(default_factory=list)  # codes, InnerTube
    created_at: str = ""
    subscriber_count: int | None = None
    view_count: int | None = None
    video_count: int | None = None
    description: str = ""
    links: list[str] = field(default_factory=list)
    enriched: bool = False
    cross_video_done: bool = False
    cross_video_count: int = 0


@dataclass
class Comment:
    """A single comment (top-level or reply).

    ``published_at`` is the *exact* ISO 8601 datetime from Data API v3
    ``snippet.publishedAt`` (harvest and cross-video alike). The InnerTube
    relative time is kept only as a sanity check (``relative_time``).
    """

    id: str
    commenter_channel_id: str
    video_id: str
    text: str = ""
    length: int = 0
    published_at: str = ""  # exact ISO 8601 (Data API v3)
    like_count: int | None = None
    is_reply: bool = False
    parent_id: str | None = None
    source: str = "harvest"  # 'harvest' | 'cross-video'
    relative_time: str = ""  # InnerTube relative text (sanity only)

    def __post_init__(self) -> None:
        if not self.length:
            self.length = len(self.text)
