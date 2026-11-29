"""InnertubeClient — low-level httpx wrapper for YouTube InnerTube (keyless).

Endpoints used:

- ``/next``   watch page  → video title, stated comment count, comments
  continuation token.
- ``/next``   comments    → continuation pages of the comment section
  (top-level comments + replies continuations).
- ``/browse`` channel     → name, subscriber/video counts,
  ``availableCountries`` (country codes).
- HTML ``/channel/<id>/about`` → ``ytInitialData`` with the channel's
  creation (join) date, country name, view count, description, links.

The InnerTube JSON layout drifts without notice, so all parsing here is
*defensive*: it looks for the known keys recursively and degrades to
partial data (with a warning) instead of failing the whole run.

No API key is used anywhere in this module.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import httpx

from .parsetypes import AboutInfo, BrowseInfo, ParsedComment, VideoInfo

log = logging.getLogger(__name__)

MWEB_CONTEXT: dict[str, Any] = {
    "context": {
        "client": {
            "clientName": "MWEB",
            "clientVersion": "2.20250101.00.00",
            "hl": "en",
            "gl": "US",
        }
    }
}

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_INNERTUBE_BASE = "https://www.youtube.com/youtubei/v1"
_ABOUT_URL = "https://www.youtube.com/channel/{channel_id}/about"


class InnertubeError(RuntimeError):
    """Raised when InnerTube returns nothing usable."""


# --------------------------------------------------------------------------- #
# Retries
# --------------------------------------------------------------------------- #
def with_retries[T](
    limiter: RateLimiter,
    max_retries: int,
    backoff_cap: float,
    label: str,
    request: Callable[[], T],
    retryable: Callable[[Exception], bool],
    error_cls: type[RuntimeError] = InnertubeError,
) -> T:
    """Run ``request()`` with a politeness delay and bounded exponential
    backoff (``min(2**attempt, backoff_cap)`` seconds between attempts).

    ``request`` performs a single attempt (HTTP call + status check) and
    returns the parsed result, or raises. Exceptions for which
    ``retryable(exc)`` is False are re-raised immediately (permanent
    failures — retrying is pointless). After ``max_retries`` attempts the
    last error is wrapped in ``error_cls``.
    """
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        limiter.wait()
        try:
            return request()
        except Exception as e:
            if not retryable(e):
                raise
            last_err = e
            backoff = min(2.0**attempt, backoff_cap)
            log.warning(
                "%s attempt %d/%d failed (%s); retrying in %.1fs",
                label, attempt, max_retries, e, backoff,
            )
            time.sleep(backoff)
    raise error_cls(f"{label} failed after {max_retries} attempts") from last_err


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #
class RateLimiter:
    """Thread-safe minimum-interval limiter (politeness delay + optional jitter).

    Guarantees at least ``delay`` seconds between the *start* of consecutive
    requests across all threads. With ``jitter`` the interval is multiplied
    by a uniform factor in [0.5, 1.5] (off by default → deterministic).
    """

    def __init__(self, delay: float = 1.0, jitter: bool = False) -> None:
        self._delay = max(0.0, float(delay))
        self._jitter = jitter
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            interval = self._delay
            if self._jitter and interval > 0:
                interval *= 0.5 + random.random()
            now = time.monotonic()
            sleep_for = self._last + interval - now
            if sleep_for > 0:
                time.sleep(sleep_for)
            self._last = time.monotonic()


# --------------------------------------------------------------------------- #
# Generic JSON helpers (defensive parsing)
# --------------------------------------------------------------------------- #
def find_all(node: Any, key: str) -> Iterator[Any]:
    """Yield every value stored under ``key`` anywhere in nested JSON."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from find_all(v, key)
    elif isinstance(node, list):
        for item in node:
            yield from find_all(item, key)


def first(node: Any, key: str, default: Any = None) -> Any:
    """First value under ``key`` anywhere in the tree, or ``default``."""
    for v in find_all(node, key):
        return v
    return default


def text_of(node: Any) -> str:
    """Extract text from a ``{simpleText}`` / ``{runs:[{text}]}`` /
    ``{content}`` / plain-string / number node."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, (int, float)):
        return str(node)
    if isinstance(node, dict):
        if "simpleText" in node:
            return str(node["simpleText"])
        if "content" in node:
            return str(node["content"])
        if "runs" in node:
            return "".join(r.get("text", "") for r in node["runs"] if isinstance(r, dict))
    return ""


def parse_count_text(text: str) -> int | None:
    """Parse '104K', '4.55M', '2,570,271,276 views', '78 subscribers' → int."""
    if not text:
        return None
    t = text.strip().lower().replace(",", "")
    m = re.search(r"([\d.]+)\s*([kmb])?", t)
    if not m:
        return None
    num = float(m.group(1))
    suffix = m.group(2)
    if suffix == "k":
        num *= 1_000
    elif suffix == "m":
        num *= 1_000_000
    elif suffix == "b":
        num *= 1_000_000_000
    return int(num)


# The locale formats InnerTube uses for dates (plus ISO passthrough).
_DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d")


def _parse_date(text: str, label: str, strip_prefix: str = "") -> str:
    """Best-effort date parse → 'YYYY-MM-DD' (empty string on failure).

    ``strip_prefix`` drops a leading word (case-insensitive) before parsing
    (e.g. the 'Joined' prefix of channel join dates). Same defensive style
    for every date source: any failure yields an empty string with a
    warning, never an exception.
    """
    if not text:
        return ""
    t = text.strip()
    if strip_prefix and t.lower().startswith(strip_prefix):
        t = t[len(strip_prefix):].strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    log.warning("Unparseable %s date: %r", label, text)
    return ""


def parse_joined_date(text: str) -> str:
    """'Joined Mar 12, 2015' → '2015-03-12' (best effort)."""
    return _parse_date(text, "joined", strip_prefix="joined")


def parse_publish_date(text: str) -> str:
    """'Sep 15, 2026' → '2026-09-15' (best effort; ISO passthrough).

    ``playerMicroformatRenderer.publishDate`` is a locale-formatted string
    (not ISO) when present. Same defensive style as ``parse_joined_date``:
    any failure yields an empty string, never an exception.
    """
    return _parse_date(text, "publish")


# --------------------------------------------------------------------------- #
# Parsers (pure functions — unit-testable)
# --------------------------------------------------------------------------- #
def extract_video_info(data: dict) -> VideoInfo:
    """From a watch-page ``/next`` response: title, stated comment count,
    comments continuation token.

    Layouts drift without notice, so every known source is tried
    defensively (first hit wins):

    - title: ``slimVideoInformationRenderer`` (MWEB),
      ``videoPrimaryInfoRenderer`` (WEB), ``videoDescriptionHeaderRenderer``
      (MWEB description panel — current layout), ``playerMicroformatRenderer``.
    - comment count: ``commentsEntryPointHeaderRenderer`` (WEB), the comments
      engagement-panel header's ``contextualInfo`` (MWEB — current layout),
      the "Comments" carousel-title subtitle (MWEB fallback).
    """
    info: VideoInfo = {
        "title": "", "comment_count": None, "continuation": None, "published_at": "",
    }

    # Title: try all known renderers.
    for key in (
        "slimVideoInformationRenderer",
        "videoPrimaryInfoRenderer",
        "videoDescriptionHeaderRenderer",
    ):
        for r in find_all(data, key):
            title = text_of(r.get("title"))
            if title:
                info["title"] = title
                break
        if info["title"]:
            break
    mf = first(data, "playerMicroformatRenderer")
    if isinstance(mf, dict):
        if not info["title"]:
            info["title"] = text_of(mf.get("title"))
        # Publish date (best effort): locale-formatted string, presence in the
        # MWEB /next payload unconfirmed — empty on any failure.
        info["published_at"] = parse_publish_date(text_of(mf.get("publishDate")))

    # Stated comment count + comments continuation.
    # WEB: commentsEntryPointHeaderRenderer carries both.
    for r in find_all(data, "commentsEntryPointHeaderRenderer"):
        info["comment_count"] = parse_count_text(text_of(r.get("commentCount")))
        tok = first(r, "token")
        if isinstance(tok, str) and tok:
            info["continuation"] = tok
        if info["continuation"]:
            break

    # MWEB (current layout): the comments engagement panel header carries the
    # count in contextualInfo ("2.4M"); the panel is identified by
    # panelIdentifier "engagement-panel-comments-section".
    if info["comment_count"] is None:
        for panel in find_all(data, "engagementPanelSectionListRenderer"):
            if not isinstance(panel, dict):
                continue
            if panel.get("panelIdentifier") != "engagement-panel-comments-section":
                continue
            header = first(panel, "engagementPanelTitleHeaderRenderer")
            if isinstance(header, dict):
                info["comment_count"] = parse_count_text(text_of(header.get("contextualInfo")))
            break

    # MWEB fallback: the "Comments" carousel title's subtitle ("2.4M").
    if info["comment_count"] is None:
        for ct in find_all(data, "carouselTitleViewModel"):
            if not isinstance(ct, dict):
                continue
            if text_of(ct.get("title")).strip().lower() == "comments":
                info["comment_count"] = parse_count_text(text_of(ct.get("subtitle")))
                break

    # MWEB: the comments continuation is the second continuationCommand on
    # the watch page (first is the engagement/related panel).
    if not info["continuation"]:
        tokens = [
            c.get("token")
            for c in find_all(data, "continuationCommand")
            if isinstance(c, dict) and isinstance(c.get("token"), str)
        ]
        # Heuristic: the comments token decodes to a payload containing the
        # video id and a "comments" continuation marker; simplest robust rule
        # is "the last one" (verified: related panel first, comments last).
        if tokens:
            info["continuation"] = tokens[-1]

    return info


def parse_comment_renderer(cr: dict) -> ParsedComment | None:
    """Classic ``commentRenderer`` → comment dict (MWEB / older WEB)."""
    if "commentId" not in cr:
        return None
    author_endpoint = cr.get("authorEndpoint") or {}
    browse = (
        author_endpoint.get("browseEndpoint", {})
        if isinstance(author_endpoint, dict)
        else {}
    )
    channel_id = browse.get("browseId") or ""
    if not channel_id:
        # Fallback: author.channelId on some layouts.
        channel_id = first(cr, "channelId", "") or ""
    name = text_of(cr.get("authorText")) or text_of(cr.get("author", {}).get("displayName"))
    return {
        "id": cr["commentId"],
        "channel_id": channel_id,
        "name": name,
        "text": text_of(cr.get("contentText")),
        "relative_time": text_of(cr.get("publishedTimeText")),
        "like_count": parse_count_text(text_of(cr.get("likeCount") or cr.get("voteCount"))),
        "reply_count": cr.get("replyCount"),
    }


def parse_comment_entity_payload(payload: dict) -> ParsedComment | None:
    """Newer WEB ``commentEntityPayload`` → comment dict (defensive)."""
    props = payload.get("properties", {})
    public = props.get("publicInfo", {})
    author = public.get("author", {})
    return {
        "id": payload.get("key", ""),
        "channel_id": author.get("channelId", "") or "",
        "name": author.get("displayName", ""),
        "text": props.get("content", {}).get("content", ""),
        "relative_time": public.get("publishedTime", ""),
        "like_count": public.get("likeCount"),
        "reply_count": props.get("threading", {}).get("replyCount"),
    }


def parse_comment_items(
    items: list[dict],
    payloads: dict[str, dict] | None = None,
) -> tuple[list[ParsedComment], str | None, list[tuple[str, str]]]:
    """One comments continuation page → (comments, next_page_token,
    reply_tokens).

    ``payloads`` is the page's entity-payload index (see
    :func:`index_entity_payloads`) — needed to resolve the newer WEB
    ``commentViewModel`` items. ``reply_tokens`` is a list of
    (top-level comment id, reply continuation token) pairs, so a fetched
    reply can be linked to its thread's parent.

    Handles both the MWEB shape (``commentThreadRenderer.comment``) and the
    classic WEB shape (bare ``commentRenderer`` items).
    """
    payloads = payloads or {}
    comments: list[ParsedComment] = []
    next_token: str | None = None
    reply_tokens: list[tuple[str, str]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        ctr = item.get("commentThreadRenderer")
        if ctr:
            # MWEB wraps the renderer: {"comment": {"commentRenderer": {...}}}
            # (older layouts put the renderer directly under "comment").
            comment_node = ctr.get("comment", {})
            if isinstance(comment_node, dict) and "commentRenderer" in comment_node:
                comment_node = comment_node["commentRenderer"]
            c = parse_comment_renderer(comment_node)
            if c:
                comments.append(c)
            # Replies continuation (per thread): keep the top-level id so
            # the reply can be linked to its parent.
            tok = first(ctr.get("replies"), "token")
            if c and isinstance(tok, str) and tok:
                reply_tokens.append((c["id"], tok))
            continue
        cr = item.get("commentRenderer")
        if cr:
            c = parse_comment_renderer(cr)
            if c:
                comments.append(c)
            continue
        # Newer WEB: commentViewModel referencing an entity payload.
        cvm = item.get("commentViewModel")
        if cvm:
            c = _entity_payload_for(cvm.get("commentId", ""), payloads)
            if c:
                comments.append(c)
            continue
        cir = item.get("continuationItemRenderer")
        if cir:
            tok = first(cir, "token")
            if isinstance(tok, str) and tok:
                # The trailing continuation of a page is the next page.
                next_token = tok

    return comments, next_token, reply_tokens


def _entity_payload_for(comment_id: str, payloads: dict[str, dict]) -> ParsedComment | None:
    """Look up a ``commentEntityPayload`` by id in the page's payload index."""
    payload = payloads.get(comment_id)
    if payload is None:
        return None
    return parse_comment_entity_payload(payload)


def index_entity_payloads(data: dict) -> dict[str, dict]:
    """Index ``frameworkUpdates.entityBatchUpdate.mutations`` of a page →
    comment_id → commentEntityPayload.

    Pure: returns a fresh index. The payloads are per-request state of the
    caller (``InnertubeClient.comments_page``) — no module-level stash, so
    paging stays safe to call concurrently.
    """
    payloads: dict[str, dict] = {}
    for mutations in find_all(data, "mutations"):
        if not isinstance(mutations, list):
            continue
        for m in mutations:
            if not isinstance(m, dict):
                continue
            key = m.get("key", "")
            payload = m.get("payload", {})
            if isinstance(payload, dict) and "commentEntityPayload" in payload:
                payloads[key] = payload["commentEntityPayload"]
    return payloads


def parse_browse(data: dict) -> BrowseInfo:
    """Channel ``/browse`` response → name, counts, available countries."""
    out: BrowseInfo = {
        "name": "",
        "handle": "",
        "subscriber_count": None,
        "video_count": None,
        "available_countries": [],
    }
    # Name: pageHeaderRenderer.pageTitle (MWEB/WEB), c4 headers (older).
    phr = first(data, "pageHeaderRenderer")
    if isinstance(phr, dict):
        out["name"] = text_of(phr.get("pageTitle"))
    if not out["name"]:
        for key in ("c4TabbedHeaderRenderer", "c4TabHeaderRenderer"):
            r = first(data, key)
            if isinstance(r, dict):
                out["name"] = text_of(r.get("title"))
                if out["name"]:
                    break

    # Metadata rows: handle / "N subscribers" / "N videos".
    cmv = first(data, "contentMetadataViewModel")
    rows: list[list[str]] = []
    if isinstance(cmv, dict):
        for row in cmv.get("metadataRows", []):
            parts = []
            for p in row.get("metadataParts", []):
                t = text_of(p.get("text"))
                if t:
                    parts.append(t)
            if parts:
                rows.append(parts)
    for parts in rows:
        for t in parts:
            tl = t.lower()
            if tl.endswith("subscribers"):
                out["subscriber_count"] = parse_count_text(t)
            elif tl.endswith("videos"):
                out["video_count"] = parse_count_text(t)
            elif t.startswith("@"):
                out["handle"] = t

    # Country codes.
    ac = first(data, "availableCountries")
    if isinstance(ac, list):
        out["available_countries"] = [c for c in ac if isinstance(c, str)][:50]

    return out


def parse_about(data: dict) -> AboutInfo:
    """Channel about page ``ytInitialData`` → creation date, country,
    view count, description, links (+ counts as fallback)."""
    out: AboutInfo = {
        "created_at": "",
        "country": "",
        "view_count": None,
        "description": "",
        "links": [],
        "subscriber_count": None,
        "video_count": None,
        "name": "",
    }
    acv = first(data, "aboutChannelViewModel")
    if isinstance(acv, dict):
        out["created_at"] = parse_joined_date(text_of(acv.get("joinedDateText")))
        out["country"] = text_of(acv.get("country")).strip()
        out["view_count"] = parse_count_text(text_of(acv.get("viewCountText")))
        out["description"] = text_of(acv.get("description"))
        out["subscriber_count"] = parse_count_text(text_of(acv.get("subscriberCountText")))
        out["video_count"] = parse_count_text(text_of(acv.get("videoCountText")))
        for link in acv.get("links", []) if isinstance(acv.get("links"), list) else []:
            if isinstance(link, dict):
                url = text_of(link.get("link"))
                if url:
                    out["links"].append(url)

    # Older layout: aboutFullMetadata.
    afm = first(data, "aboutFullMetadata")
    if isinstance(afm, dict):
        if not out["created_at"]:
            out["created_at"] = parse_joined_date(text_of(afm.get("joinedDateText")))
        if not out["country"]:
            out["country"] = text_of(afm.get("country")).strip()
        if out["view_count"] is None:
            out["view_count"] = parse_count_text(text_of(afm.get("viewCountText")))
        if not out["description"]:
            out["description"] = text_of(afm.get("description"))
        if out["subscriber_count"] is None:
            out["subscriber_count"] = parse_count_text(text_of(afm.get("subscriberCountText")))

    # Links (older layout).
    for link in find_all(data, "channelExternalLinkViewModel"):
        if isinstance(link, dict):
            url = text_of(link.get("link"))
            if url and url not in out["links"]:
                out["links"].append(url)

    # Channel name fallback.
    if not out["name"]:
        cmr = first(data, "channelMetadataRenderer")
        if isinstance(cmr, dict):
            out["name"] = text_of(cmr.get("title"))

    return out


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class InnertubeClient:
    """Keyless InnerTube + about-page client with politeness delay, jitter,
    and bounded retries."""

    def __init__(
        self,
        delay: float = 1.0,
        jitter: bool = False,
        timeout: float = 30.0,
        max_retries: int = 3,
        session: httpx.Client | None = None,
    ) -> None:
        self._limiter = RateLimiter(delay, jitter)
        self._timeout = timeout
        self._max_retries = max_retries
        self._session = session or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
            # SOCS/CONSENT skip the EU consent wall on HTML about pages.
            cookies={"SOCS": "CAI", "CONSENT": "YES+cb.20220301-11-p0.en+FX+418"},
        )
        self.requests_made = 0

    # -- low level ---------------------------------------------------------- #
    def _post(self, path: str, payload: dict) -> dict:
        url = f"{_INNERTUBE_BASE}{path}?prettyPrint=false"

        def _attempt() -> dict:
            resp = self._session.post(
                url, json=payload, headers={"Content-Type": "application/json"}
            )
            self.requests_made += 1
            if resp.status_code == 429 or resp.status_code >= 500:
                raise InnertubeError(f"HTTP {resp.status_code} from {path}")
            resp.raise_for_status()
            return resp.json()

        return with_retries(
            self._limiter, self._max_retries, 15.0, f"InnerTube {path}", _attempt,
            lambda e: isinstance(e, (httpx.HTTPError, InnertubeError, json.JSONDecodeError)),
        )

    def _get_html(self, url: str) -> str:
        def _attempt() -> str:
            # Per-request consent cookies: the session jar can be
            # clobbered by InnerTube Set-Cookie responses, which would
            # route HTML GETs to the EU consent wall.
            resp = self._session.get(
                url,
                cookies={"SOCS": "CAI", "CONSENT": "YES+cb.20220301-11-p0.en+FX+418"},
            )
            self.requests_made += 1
            if resp.status_code == 429 or resp.status_code >= 500:
                raise InnertubeError(f"HTTP {resp.status_code} from {url}")
            resp.raise_for_status()
            return resp.text

        return with_retries(
            self._limiter, self._max_retries, 15.0, f"GET {url}", _attempt,
            lambda e: isinstance(e, (httpx.HTTPError, InnertubeError)),
        )

    # -- endpoints ---------------------------------------------------------- #
    def watch_page(self, video_id: str) -> dict:
        """Watch page: title, stated comment count, comments continuation."""
        payload = dict(MWEB_CONTEXT)
        payload["videoId"] = video_id
        return self._post("/next", payload)

    def comments_page(
        self, continuation: str
    ) -> tuple[list[ParsedComment], str | None, list[tuple[str, str]]]:
        """One comments continuation page → (comments, next_token,
        reply_tokens) — reply_tokens are (top-level id, token) pairs."""
        payload = dict(MWEB_CONTEXT)
        payload["continuation"] = continuation
        data = self._post("/next", payload)
        payloads = index_entity_payloads(data)

        items: list[dict] = []
        # First page: reloadContinuationItemsCommand; later pages:
        # appendContinuationItemsAction. Both carry `continuationItems`.
        for key in ("reloadContinuationItemsCommand", "appendContinuationItemsAction"):
            for cmd in find_all(data, key):
                if isinstance(cmd, dict):
                    items.extend(cmd.get("continuationItems", []))
        if not items:
            # Classic WEB shape.
            for cmd in find_all(data, "updateContinuationItemCommand"):
                if isinstance(cmd, dict):
                    content = cmd.get("content", {})
                    if isinstance(content, dict):
                        items.extend(content.get("items", []))
        return parse_comment_items(items, payloads)

    def browse(self, channel_id: str) -> dict:
        """Channel browse: name, counts, available countries."""
        payload = dict(MWEB_CONTEXT)
        payload["browseId"] = channel_id
        return self._post("/browse", payload)

    def about_page(self, channel_id: str) -> dict:
        """Channel about page (HTML) → ytInitialData."""
        html = self._get_html(_ABOUT_URL.format(channel_id=channel_id))
        m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", html, re.S)
        if not m:
            raise InnertubeError("ytInitialData not found in about page")
        return json.loads(m.group(1))

    def close(self) -> None:
        self._session.close()
