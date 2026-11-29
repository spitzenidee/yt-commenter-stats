"""Site builder tests: data.js generation + no key leakage."""

from __future__ import annotations

import json
import re
from pathlib import Path

from yt_commenter_stats.models import Comment, Commenter, Video
from yt_commenter_stats.site import SiteBuilder, build_payload

REPO = Path(__file__).resolve().parents[1]
SITE_DIR = REPO / "site"


def _payload() -> dict:
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", is_input=True, captured_at="2026-10-12T12:00:00Z")
    commenter = Commenter(channel_id="UC1", name="Alice", country="DE",
                          created_at="2015-03-12", subscriber_count=100,
                          cross_video_count=3)
    comment = Comment(id="c1", commenter_channel_id="UC1", video_id="vid1",
                      text="hello", published_at="2019-11-21T07:44:28Z",
                      like_count=10, source="harvest")
    return build_payload(video, [video], [commenter], [comment],
                         "2026-10-12T12:00:00Z")


def test_payload_shape():
    p = _payload()
    assert p["input_video"]["id"] == "vid1"
    assert p["videos"][0]["is_input"] is True
    assert p["commenters"][0]["name"] == "Alice"
    assert p["comments"][0]["ts"] == "2019-11-21T07:44:28Z"
    assert p["comments"][0]["len"] == 5


def test_payload_includes_published_at():
    """The input video's exact publish date reaches the payload (basis for
    the UI's 'age at video release'); per-video entries carry it too."""
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", is_input=True, captured_at="2026-10-12T12:00:00Z",
                  published_at="2009-10-24T09:00:00Z")
    cross = Video(id="vid2", url="https://www.youtube.com/watch?v=vid2",
                  title="Cross", is_input=False, captured_at="2026-10-12T12:00:00Z")
    p = build_payload(video, [video, cross], [], [], "2026-10-12T12:00:00Z")
    assert p["input_video"]["published_at"] == "2009-10-24T09:00:00Z"
    by_id = {v["id"]: v for v in p["videos"]}
    assert by_id["vid1"]["published_at"] == "2009-10-24T09:00:00Z"
    assert by_id["vid2"]["published_at"] == ""  # not resolvable → empty


def test_payload_published_at_defaults_empty():
    """Legacy Video objects (no published_at) → empty string, not a key error."""
    p = _payload()
    assert p["input_video"]["published_at"] == ""
    assert p["videos"][0]["published_at"] == ""


def test_payload_enriched_flag():
    """Commenters carry an `enriched` flag (False = cap left them bare)."""
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", is_input=True, captured_at="2026-10-12T12:00:00Z")
    enriched = Commenter(channel_id="UC1", name="Alice", enriched=True)
    bare = Commenter(channel_id="UC2", name="", enriched=False)
    comment = Comment(id="c1", commenter_channel_id="UC2", video_id="vid1",
                      text="hello", published_at="2019-11-21T07:44:28Z")
    p = build_payload(video, [video], [enriched, bare], [comment],
                      "2026-10-12T12:00:00Z")
    by_id = {c["id"]: c for c in p["commenters"]}
    assert by_id["UC1"]["enriched"] is True
    assert by_id["UC2"]["enriched"] is False
    # A comment referencing a commenter missing from the payload is
    # treated as unenriched (defensive; should not happen in practice).
    orphan = Comment(id="c2", commenter_channel_id="UC9", video_id="vid1",
                     text="orphan", published_at="2019-11-21T07:44:28Z")
    p2 = build_payload(video, [video], [enriched], [orphan],
                       "2026-10-12T12:00:00Z")
    assert len(p2["commenters"]) == 1  # orphan is not a commenter row


def test_build_site(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    data_js = builder.build(_payload())
    assert data_js.is_file()
    for name in ("index.html", "app.js", "style.css", "vendor/echarts.min.js"):
        assert (tmp_path / name).is_file(), f"missing {name}"

    text = data_js.read_text(encoding="utf-8")
    assert text.startswith("window.YTCS_DATA = ")
    payload = json.loads(text[len("window.YTCS_DATA = "):].rstrip(";\n"))
    assert payload["input_video"]["id"] == "vid1"


def test_no_key_leakage_in_site(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    builder.build(_payload())
    for f in tmp_path.iterdir():
        if f.is_file():
            content = f.read_text(encoding="utf-8", errors="ignore")
            assert "AIza" not in content, f"key material found in {f.name}"


# --- single-file mode ------------------------------------------------------- #

def _csp_of(html: str) -> tuple[str | None, list[tuple[str, str]]]:
    """(CSP meta content, [(tag, nonce) …]) for style/script tags in the HTML."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.csp = None
            self.nonces = []

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if tag == "meta" and d.get("http-equiv", "").lower() == "content-security-policy":
                self.csp = d.get("content", "")
            if tag in ("style", "script") and "nonce" in d:
                self.nonces.append((tag, d["nonce"]))

    p = P()
    p.feed(html)
    return p.csp, p.nonces


def _external_refs(html: str) -> list:
    """(tag, url) pairs for external script/link references in the HTML."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.refs = []

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if tag == "script" and "src" in d:
                self.refs.append(("script", d["src"]))
            if tag == "link" and d.get("rel") == "stylesheet":
                self.refs.append(("link", d.get("href")))

    p = P()
    p.feed(html)
    return p.refs


def test_build_single_file_writes_only_index(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    out = builder.build(_payload(), single_file=True)
    assert out.name == "index.html"
    # Only the self-contained index.html is written — no data.js, no vendor/.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.html"]


def test_build_single_file_zero_external_requests(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    out = builder.build(_payload(), single_file=True)
    html = out.read_text(encoding="utf-8")
    assert _external_refs(html) == []
    # All four assets are inlined: one <style>, three <script> blocks —
    # each carrying the per-build CSP nonce (the meta tag adds no refs).
    assert html.count('<style nonce=') == 1 and html.count("</style>") == 1
    assert html.count('<script nonce=') == 3 and html.count("</script>") == 3
    # The inlined data carries the payload.
    assert 'window.YTCS_DATA = ' in html
    assert '"input_video"' in html


def test_build_single_file_inlines_template_assets(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    out = builder.build(_payload(), single_file=True)
    html = out.read_text(encoding="utf-8")
    css = (SITE_DIR / "style.css").read_text(encoding="utf-8")
    app_js = (SITE_DIR / "app.js").read_text(encoding="utf-8")
    echarts = (SITE_DIR / "vendor" / "echarts.min.js").read_text(encoding="utf-8")
    from yt_commenter_stats.site import _escape_inline
    nonce = _csp_of(html)[1][0][1]
    # style.css inlined verbatim (no `</` in the stylesheet today), nonce-tagged.
    assert f'<style nonce="{nonce}">\n{css}\n</style>' in html
    # app.js inlined with the `</` → `<\/` escape applied.
    assert f'<script nonce="{nonce}">\n{_escape_inline(app_js)}\n</script>' in html
    assert f'<script nonce="{nonce}">\n{_escape_inline(echarts)}\n</script>' in html


def test_build_single_file_data_matches_multifile(tmp_path: Path):
    """For payloads without `</`, the inlined data is byte-identical to data.js."""
    payload = _payload()
    multi = SiteBuilder(SITE_DIR, tmp_path / "multi").build(payload)
    single = SiteBuilder(SITE_DIR, tmp_path / "single").build(payload, single_file=True)
    from yt_commenter_stats.site import data_js_content
    data = multi.read_text(encoding="utf-8")
    html = single.read_text(encoding="utf-8")
    assert data == data_js_content(payload)
    nonce = _csp_of(html)[1][0][1]
    assert f'<script nonce="{nonce}">\n{data}\n</script>' in html


def test_build_single_file_escapes_script_breakout(tmp_path: Path):
    """User comment text containing </script> must not close the inlined block."""
    video = Video(id="vid1", url="u", title="T", is_input=True, captured_at="x")
    comment = Comment(id="c1", commenter_channel_id="UC1", video_id="vid1",
                      text='evil </script><script>alert(1)</script> end',
                      published_at="2019-11-21T07:44:28Z")
    payload = build_payload(video, [video], [], [comment], "x")
    builder = SiteBuilder(SITE_DIR, tmp_path)
    out = builder.build(payload, single_file=True)
    html = out.read_text(encoding="utf-8")
    # No raw breakout sequence survives inlining (only `</` is escaped;
    # the inner `<script>` open tag has no `</` and stays as-is — an open
    # tag in data is harmless, only a closing `</script>` ends the block).

    assert "</script><script>alert(1)</script>" not in html
    assert "<\\/script><script>alert(1)<\\/script>" in html  # escaped form present
    # Exactly 3 legitimate closing tags — the parser will close each inlined
    # block only at its own end, never at user text.
    assert html.count("</script>") == 3


def test_no_key_leakage_in_single_file(tmp_path: Path):
    builder = SiteBuilder(SITE_DIR, tmp_path)
    builder.build(_payload(), single_file=True)
    content = (tmp_path / "index.html").read_text(encoding="utf-8", errors="ignore")
    assert "AIza" not in content


# --- CSP (Option C: static 'self' multi-file, per-build nonce single-file) -- #

def test_build_site_csp_meta_tag(tmp_path: Path):
    """Multi-file build ships the static 'self' CSP meta tag (from the template)."""
    builder = SiteBuilder(SITE_DIR, tmp_path)
    builder.build(_payload())
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    csp, nonces = _csp_of(html)
    assert csp is not None
    assert "default-src 'self'" in csp and "script-src 'self'" in csp
    assert "'unsafe-inline'" not in csp
    assert nonces == []  # no inline blocks in multi-file mode → no nonces


def test_build_single_file_csp_nonce(tmp_path: Path):
    """Single-file build: per-build nonce in the CSP + on every inlined tag."""
    builder = SiteBuilder(SITE_DIR, tmp_path)
    out = builder.build(_payload(), single_file=True)
    html = out.read_text(encoding="utf-8")
    csp, nonces = _csp_of(html)
    assert csp is not None
    # Policy: no 'unsafe-inline', no 'self' (default-src 'none' + nonces).
    assert "'unsafe-inline'" not in csp
    assert "'self'" not in csp
    assert "default-src 'none'" in csp
    # All inlined blocks (1 style + 3 script) carry the same 128-bit nonce.
    assert len(nonces) == 4
    nonce = nonces[0][1]
    assert all(n == nonce for _, n in nonces)
    assert re.fullmatch(r"[0-9a-f]{32}", nonce)
    assert f"script-src 'nonce-{nonce}'" in csp
    assert f"style-src 'nonce-{nonce}'" in csp


def test_build_single_file_csp_nonce_per_build(tmp_path: Path):
    """The nonce is per-build: two builds of the same payload get different nonces."""
    payload = _payload()
    a = SiteBuilder(SITE_DIR, tmp_path / "a").build(payload, single_file=True)
    b = SiteBuilder(SITE_DIR, tmp_path / "b").build(payload, single_file=True)
    csp_a, nonces_a = _csp_of(a.read_text(encoding="utf-8"))
    csp_b, nonces_b = _csp_of(b.read_text(encoding="utf-8"))
    assert nonces_a[0][1] != nonces_b[0][1]
    assert csp_a != csp_b


def test_no_unsafe_inline_in_artifacts(tmp_path: Path):
    """No 'unsafe-inline' anywhere in the built artifacts (both modes)."""
    SiteBuilder(SITE_DIR, tmp_path / "multi").build(_payload())
    SiteBuilder(SITE_DIR, tmp_path / "single").build(_payload(), single_file=True)
    for root in (tmp_path / "multi", tmp_path / "single"):
        for f in root.rglob("*"):
            if f.is_file():
                content = f.read_text(encoding="utf-8", errors="ignore")
                assert "'unsafe-inline'" not in content, f"'unsafe-inline' in {f.name}"
