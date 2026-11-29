"""Typed contracts for the parser boundary layer.

``TypedDict``s describing the *output* shapes of the defensive parsers in
``innertube.py`` and the raw item shapes returned by the Data API v3 client
(``datapi.py``). These are static contracts only — zero runtime cost, no
runtime validation. The parsers stay defensive at runtime (InnerTube layout
drift degrades to partial data with a warning, never an exception), but the
shape the parsers *produce* is now checkable by mypy at every consumer: a
key typo on the consumer side is a type error, not a silent ``None``.
"""

from __future__ import annotations

from typing import Any, TypedDict


# --------------------------------------------------------------------------- #
# InnerTube parser outputs (innertube.py)
# --------------------------------------------------------------------------- #
class VideoInfo(TypedDict):
    """Output of ``extract_video_info`` (watch page ``/next``)."""

    title: str
    comment_count: int | None
    continuation: str | None
    published_at: str  # ISO date, best effort ("" on failure)


class ParsedComment(TypedDict):
    """Output of ``parse_comment_renderer`` / ``parse_comment_entity_payload``."""

    id: str
    channel_id: str
    name: str
    text: str
    relative_time: str
    like_count: int | None
    reply_count: int | None


class BrowseInfo(TypedDict):
    """Output of ``parse_browse`` (channel ``/browse``)."""

    name: str
    handle: str
    subscriber_count: int | None
    video_count: int | None
    available_countries: list[str]  # country codes (≤50)


class AboutInfo(TypedDict):
    """Output of ``parse_about`` (channel about page ``ytInitialData``)."""

    created_at: str  # ISO date, best effort ("" on failure)
    country: str
    view_count: int | None
    description: str
    links: list[str]
    subscriber_count: int | None
    video_count: int | None
    name: str


# --------------------------------------------------------------------------- #
# Data API v3 item shapes (datapi.py)
# --------------------------------------------------------------------------- #
class DataApiCommentSnippet(TypedDict, total=False):
    """``snippet`` of a Data API v3 comment item.

    ``total=False``: the API omits fields per item (e.g. ``likeCount`` on
    deleted comments) — consumers must treat every field as optional.
    """

    publishedAt: str  # exact ISO 8601
    likeCount: int
    textDisplay: str
    videoId: str
    authorChannelId: dict[str, Any]  # {"value": channel_id}


class DataApiCommentItem(TypedDict):
    """One item of ``comments.list`` (``DataApiClient.comments_list``)."""

    id: str
    snippet: DataApiCommentSnippet


class DataApiCommentThreadReplies(TypedDict, total=False):
    """``snippet.replies`` of a ``commentThreads.list`` item."""

    comments: list[DataApiCommentItem]


class DataApiCommentThreadSnippet(TypedDict, total=False):
    """``snippet`` of a ``commentThreads.list`` item."""

    topLevelComment: DataApiCommentItem
    replies: DataApiCommentThreadReplies


class DataApiCommentThreadItem(TypedDict):
    """One item of ``commentThreads.list`` (``comment_threads_list``)."""

    snippet: DataApiCommentThreadSnippet


class DataApiVideoSnippet(TypedDict, total=False):
    """``snippet`` of a ``videos.list`` item."""

    title: str
    publishedAt: str  # exact ISO 8601
    channelId: str
    channelTitle: str


class DataApiVideoItem(TypedDict, total=False):
    """One item of ``videos.list`` (``DataApiClient.video_snippet``)."""

    id: str
    snippet: DataApiVideoSnippet
