"""SiteBuilder — renders the static site (template + data.js).

The site is a single page that opens directly from ``file://`` (no server):
all data is embedded as a ``window.YTCS_DATA`` global in ``data.js``
(``fetch()`` of local files is blocked under ``file://``).

Two build modes:

- **multi-file** (default): copy the template + write ``data.js``.
- **single-file**: one self-contained ``index.html`` with ``style.css``,
  ``vendor/echarts.min.js``, ``data.js`` and ``app.js`` inlined — for
  chat/email attachment and hosts that block ``file://`` (mobile browsers).
  Inlined JS is escaped (``</`` → ``<\\/``) so user-generated comment text
  cannot break out of a ``<script>`` block.

Both modes ship a Content-Security-Policy meta tag (no ``'unsafe-inline'``,
defense-in-depth against future XSS regressions): multi-file uses a static
``'self'`` policy (the template has no inline blocks); single-file uses a
per-build nonce (``secrets.token_hex(16)``) on the inlined blocks, with
``default-src 'none'`` (no ``'self'`` → no ``file://`` ambiguity).

The API key must never appear in ``data.js`` or any site artifact — the
data payload is built exclusively from the sqlite rows (which never contain
key material).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
from pathlib import Path

from .models import Comment, Commenter, Video

log = logging.getLogger(__name__)

_TEMPLATE_FILES = ("index.html", "app.js", "style.css")

# Exact template markers replaced by their inlined equivalents in
# single-file mode (fail loudly if the template drifts).
_CSS_LINK = '<link rel="stylesheet" href="style.css">'
_ECHARTS_SCRIPT = '<script src="vendor/echarts.min.js"></script>'
_DATA_SCRIPT = '<script src="data.js"></script>'
_APP_SCRIPT = '<script src="app.js"></script>'

# CSP policies (Option C): multi-file = static 'self' (no inline blocks in
# the template); single-file = per-build nonce, no 'self', no 'unsafe-inline'
# (img-src data:/blob: covers ECharts canvas rendering).
_CSP_MULTI_FILE = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)
_CSP_SINGLE_FILE = (
    "default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
    "img-src data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)


def _csp_meta(policy: str) -> str:
    """Render a CSP meta tag for the given policy string."""
    return f'<meta http-equiv="Content-Security-Policy" content="{policy}">'


# The static (multi-file) CSP meta tag as it appears in the template —
# replaced by the nonce-based policy in single-file mode.
_CSP_META_STATIC = _csp_meta(_CSP_MULTI_FILE)


def _escape_inline(content: str) -> str:
    """Escape ``</`` → ``<\\/`` for safe inlining inside ``<script>`` blocks.

    Applied to inlined JS content only (trusted CSS is inlined verbatim).
    Comment text is user-generated and may contain ``</script>``-like
    sequences; the backslash escape is a no-op for the browser (``\\/`` is
    the same character in JS strings) but prevents the parser from closing
    the inlined block early.
    """
    return content.replace("</", "<\\/")


def resolve_site_dir(explicit: Path | None) -> Path:
    """Find the static-site template directory.

    Order: explicit arg → ``YTCS_SITE_DIR`` env → repo layout
    (``<repo>/site`` relative to this file, works for editable installs) →
    ``/app/site`` (Docker image).
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("YTCS_SITE_DIR")
    if env:
        candidates.append(Path(env))
    candidates.append(Path(__file__).resolve().parents[2] / "site")
    candidates.append(Path("/app/site"))
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    raise FileNotFoundError(
        "Static site template not found. Looked for: "
        + ", ".join(str(c) for c in candidates)
        + ". Pass --site-dir or set YTCS_SITE_DIR."
    )


def build_payload(
    input_video: Video,
    videos: list[Video],
    commenters: list[Commenter],
    comments: list[Comment],
    captured_at: str,
) -> dict:
    """Build the ``window.YTCS_DATA`` payload (deterministic ordering)."""
    commenter_by_id = {c.channel_id: c for c in commenters}
    video_by_id = {v.id: v for v in videos}

    def commenter_ref(cid: str) -> dict:
        c = commenter_by_id.get(cid)
        if c is None:
            return {"id": cid, "name": "", "country": "", "created_at": "",
                    "subs": None, "views": None, "cross_video_count": 0,
                    "enriched": False}
        return {
            "id": c.channel_id,
            "name": c.name,
            "country": c.country,
            "created_at": c.created_at,
            "subs": c.subscriber_count,
            "views": c.view_count,
            "cross_video_count": c.cross_video_count,
            # True when the channel 'who' metadata was fetched (InnerTube
            # browse + about). False = the enrichment cap was reached and
            # only the channel id is known — the UI shows a "not enriched"
            # badge instead of a bare channel id.
            "enriched": c.enriched,
        }

    payload_comments = []
    for c in comments:
        v = video_by_id.get(c.video_id)
        payload_comments.append({
            "id": c.id,
            "commenter": c.commenter_channel_id,
            "video": c.video_id,
            "video_title": v.title if v else "",
            "ts": c.published_at,
            "len": c.length,
            "likes": c.like_count,
            "text": c.text,
            "is_reply": c.is_reply,
            "source": c.source,
        })

    return {
        "input_video": {
            "id": input_video.id,
            "title": input_video.title,
            "url": input_video.watch_url,
            "comment_count": input_video.comment_count,
            # Exact ISO 8601 publish date (Data API v3) — basis for the
            # UI's "age at video release"; empty when not resolvable.
            "published_at": input_video.published_at,
        },
        "videos": [
            {"id": v.id, "title": v.title, "url": v.watch_url, "is_input": v.is_input,
             "published_at": v.published_at}
            for v in sorted(videos, key=lambda v: (not v.is_input, v.title, v.id))
        ],
        "captured_at": captured_at,
        "commenters": [commenter_ref(c.channel_id) for c in
                       sorted(commenters, key=lambda c: (c.name.lower(), c.channel_id))],
        "comments": payload_comments,
    }


def data_js_content(payload: dict) -> str:
    """The exact ``data.js`` file content (shared by both build modes)."""
    return (
        "window.YTCS_DATA = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + ";\n"
    )


class SiteBuilder:
    """Render the site into the output dir.

    ``build(payload)`` — multi-file (default): template copies + ``data.js``.
    ``build(payload, single_file=True)`` — one self-contained ``index.html``
    (all CSS/JS inlined, zero external requests); nothing else is written.
    """

    def __init__(self, site_dir: Path, out_dir: Path) -> None:
        self.site_dir = Path(site_dir)
        self.out_dir = Path(out_dir)

    def build(self, payload: dict, single_file: bool = False) -> Path:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if single_file:
            return self._build_single_file(payload)
        for name in _TEMPLATE_FILES:
            src = self.site_dir / name
            if not src.is_file():
                raise FileNotFoundError(f"site template missing: {src}")
            shutil.copy2(src, self.out_dir / name)
        vendor_src = self.site_dir / "vendor"
        vendor_dst = self.out_dir / "vendor"
        if vendor_src.is_dir():
            if vendor_dst.exists():
                shutil.rmtree(vendor_dst)
            shutil.copytree(vendor_src, vendor_dst)

        data_js = self.out_dir / "data.js"
        data_js.write_text(data_js_content(payload), encoding="utf-8")
        log.info("Site written to %s (data.js: %d bytes)", self.out_dir, data_js.stat().st_size)
        return data_js

    def _build_single_file(self, payload: dict) -> Path:
        """Inline CSS + JS into one self-contained ``index.html``.

        Emits a per-build CSP nonce (``secrets.token_hex(16)``): the static
        ``'self'`` CSP meta tag from the template is replaced by a nonce-based
        policy, and every inlined ``<style>``/``<script>`` tag carries the
        matching ``nonce`` attribute.
        """
        index_src = self.site_dir / "index.html"
        if not index_src.is_file():
            raise FileNotFoundError(f"site template missing: {index_src}")
        html = index_src.read_text(encoding="utf-8")

        css = (self.site_dir / "style.css").read_text(encoding="utf-8")
        echarts = (self.site_dir / "vendor" / "echarts.min.js").read_text(encoding="utf-8")
        app_js = (self.site_dir / "app.js").read_text(encoding="utf-8")

        for marker in (_CSP_META_STATIC, _CSS_LINK, _ECHARTS_SCRIPT, _DATA_SCRIPT, _APP_SCRIPT):
            if marker not in html:
                raise FileNotFoundError(
                    f"site template drifted — marker not found in index.html: {marker!r}"
                )

        nonce = secrets.token_hex(16)
        data_js = _escape_inline(data_js_content(payload))
        html = html.replace(_CSP_META_STATIC, _csp_meta(_CSP_SINGLE_FILE.format(nonce=nonce)))
        html = html.replace(_CSS_LINK, f'<style nonce="{nonce}">\n{css}\n</style>')
        html = html.replace(_ECHARTS_SCRIPT, f'<script nonce="{nonce}">\n{_escape_inline(echarts)}\n</script>')
        html = html.replace(_DATA_SCRIPT, f'<script nonce="{nonce}">\n{data_js}\n</script>')
        html = html.replace(_APP_SCRIPT, f'<script nonce="{nonce}">\n{_escape_inline(app_js)}\n</script>')

        index_out = self.out_dir / "index.html"
        index_out.write_text(html, encoding="utf-8")
        log.info("Single-file site written to %s (%d bytes)", index_out, index_out.stat().st_size)
        return index_out
