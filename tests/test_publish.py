"""Publish tests: staging, deterministic naming, Netlify + GitHub publishers
(mocked HTTP / git), independent targets."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from yt_commenter_stats.models import Comment, Commenter, Video
from yt_commenter_stats.publish import (
    GitHubPublisher,
    NetlifyPublisher,
    PublishError,
    deterministic_name,
    publish_site,
    stage_site,
    zip_staging,
)
from yt_commenter_stats.site import SiteBuilder
from yt_commenter_stats.store import Store

REPO = Path(__file__).resolve().parents[1]
SITE_DIR = REPO / "site"


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
def _make_out_dir(tmp_path: Path, single_file: bool = False) -> Path:
    """A realistic output dir: comments.db + rendered site + junk files."""
    out = tmp_path / "out"
    out.mkdir()
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", comment_count=2, is_input=True,
                  captured_at="2026-10-12T12:00:00Z")
    commenter = Commenter(channel_id="UC1", name="Alice", enriched=True)
    comment = Comment(id="c1", commenter_channel_id="UC1", video_id="vid1",
                      text="hello", published_at="2019-11-21T07:44:28Z",
                      like_count=1, source="harvest")
    store = Store(out, fresh=True)
    store.upsert_many([video], [commenter], [comment])
    store.close()
    # Render the site (multi-file by default).
    SiteBuilder(SITE_DIR, out).build(_payload_from(out))
    # Junk that must NEVER be staged.
    (out / "run-config.json").write_text("{}", encoding="utf-8")
    (out / ".tmp").mkdir()
    (out / ".tmp" / "scratch.txt").write_text("x", encoding="utf-8")
    return out


def _payload_from(out: Path) -> dict:
    from yt_commenter_stats.site import build_payload

    store = Store(out, fresh=False)
    try:
        videos = store.load_videos()
        commenters = store.load_commenters()
        comments = store.load_comments()
    finally:
        store.close()
    iv = next(v for v in videos if v.is_input)
    return build_payload(iv, videos, commenters, comments, iv.captured_at)


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #
def test_tokens_redacted_in_resolved_config():
    from yt_commenter_stats.config import Config

    cfg = Config(output_dir=Path("out"), publish=True, target="both",
                 netlify_token="nfp_SECRET", github_token="ghp_SECRET")
    d = cfg.resolved_redacted()
    assert d["netlify_token"] == "<redacted>"
    assert d["github_token"] == "<redacted>"
    assert "nfp_SECRET" not in json.dumps(d)
    assert "ghp_SECRET" not in json.dumps(d)


# --------------------------------------------------------------------------- #
# naming
# --------------------------------------------------------------------------- #
def test_deterministic_name():
    assert deterministic_name("dQw4w9WgXcQ") == "ytcs-dqw4w9wgxcq"
    assert deterministic_name("AbC_dEf-Gh1") == "ytcs-abc-def-gh1"
    # Idempotent: same input → same name (re-publish hits the same URL).
    assert deterministic_name("dQw4w9WgXcQ") == deterministic_name("dQw4w9WgXcQ")


# --------------------------------------------------------------------------- #
# staging
# --------------------------------------------------------------------------- #
def test_stage_multi_file_allowlist(tmp_path: Path):
    out = _make_out_dir(tmp_path)
    staged = stage_site(out, single_file=False)
    try:
        names = sorted(p.relative_to(staged.staging_dir).as_posix()
                       for p in staged.staging_dir.rglob("*") if p.is_file())
        assert names == [
            "app.js", "data.js", "index.html",
            "style.css", "vendor/echarts.min.js",
        ]
        assert staged.video_id == "vid1"
    finally:
        staged.close()


def test_stage_never_includes_db_or_junk(tmp_path: Path):
    out = _make_out_dir(tmp_path)
    staged = stage_site(out, single_file=False)
    try:
        all_names = {p.name for p in staged.staging_dir.rglob("*")}
        assert "comments.db" not in all_names
        assert "run-config.json" not in all_names
        assert ".tmp" not in all_names
    finally:
        staged.close()


def test_stage_single_file_only_index(tmp_path: Path):
    out = _make_out_dir(tmp_path)
    staged = stage_site(out, single_file=True)
    try:
        names = sorted(p.name for p in staged.staging_dir.iterdir())
        assert names == ["index.html"]
        html = (staged.staging_dir / "index.html").read_text(encoding="utf-8")
        assert "window.YTCS_DATA = " in html
        from test_site import _external_refs
        assert _external_refs(html) == []  # zero external requests
    finally:
        staged.close()


def test_stage_missing_site_files(tmp_path: Path):
    out = _make_out_dir(tmp_path)
    (out / "data.js").unlink()
    with pytest.raises(PublishError, match="Missing"):
        stage_site(out, single_file=False)


def test_stage_missing_db(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PublishError, match="No comments.db"):
        stage_site(empty, single_file=False)


def test_zip_staging_files_at_root(tmp_path: Path):
    out = _make_out_dir(tmp_path)
    staged = stage_site(out, single_file=False)
    try:
        buf = io.BytesIO(zip_staging(staged.staging_dir))
        with zipfile.ZipFile(buf) as zf:
            names = sorted(zf.namelist())
        assert names == [
            "app.js", "data.js", "index.html",
            "style.css", "vendor/echarts.min.js",
        ]
    finally:
        staged.close()


# --------------------------------------------------------------------------- #
# Netlify (mocked HTTP)
# --------------------------------------------------------------------------- #
class _NetlifyMock:
    """Records requests; serves a scripted Netlify API."""

    def __init__(self, existing: list | None = None, create_status: int = 200):
        self.existing = existing or []
        self.create_status = create_status
        self.requests: list[tuple[str, str, dict, bytes | None]] = []
        self.deployed: list[bytes] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        body = request.content
        self.requests.append((method, path, dict(request.headers), body))
        if method == "GET" and path == "/api/v1/sites":
            return httpx.Response(200, json=self.existing)
        if method == "POST" and path == "/api/v1/sites":
            if self.create_status != 200:
                return httpx.Response(self.create_status, json={"message": "name taken"})
            return httpx.Response(200, json={"id": "site-123", "name": json.loads(body)["name"]})
        if method == "POST" and path.startswith("/api/v1/sites/") and path.endswith("/deploys"):
            self.deployed.append(body)
            return httpx.Response(201, json={"id": "deploy-1"})
        if method == "PATCH" and path.startswith("/api/v1/sites/"):
            return httpx.Response(200, json={"id": path.split("/")[3], "sso_login": False})
        return httpx.Response(404, json={"message": "not found"})


def _netlify_client(mock: _NetlifyMock) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(mock.handler),
                        base_url="https://api.netlify.com")


def test_netlify_creates_site_and_deploys(tmp_path: Path):
    mock = _NetlifyMock()
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "index.html").write_text("<html></html>", encoding="utf-8")
    (staging / "data.js").write_text("window.YTCS_DATA = {};\n", encoding="utf-8")
    pub = NetlifyPublisher("nfp_test", client=_netlify_client(mock))
    url = pub.publish("ytcs-vid1", staging)
    pub.close()
    assert url == "https://ytcs-vid1.netlify.app"
    methods = [(m, p) for m, p, _, _ in mock.requests]
    assert ("GET", "/api/v1/sites") in methods
    assert ("POST", "/api/v1/sites") in methods
    # Fresh sites are forced public (SSO off) before deploy.
    assert ("PATCH", "/api/v1/sites/site-123") in methods
    assert ("POST", "/api/v1/sites/site-123/deploys") in methods
    # Auth header carries the token (and the token is a plain value, not logged).
    get_req = mock.requests[0]
    assert get_req[2]["authorization"] == "Bearer nfp_test"
    # Deploy body is a ZIP with files at the root.
    assert len(mock.deployed) == 1
    with zipfile.ZipFile(io.BytesIO(mock.deployed[0])) as zf:
        assert zf.namelist()  # non-empty
    # Deploy request used the ZIP content type.
    deploy_req = [r for r in mock.requests if r[1].endswith("/deploys")][0]
    assert deploy_req[2]["content-type"] == "application/zip"


def test_netlify_reuses_existing_site(tmp_path: Path):
    mock = _NetlifyMock(existing=[{"id": "site-999", "name": "ytcs-vid1", "sso_login": False}])
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "index.html").write_text("<html></html>", encoding="utf-8")
    pub = NetlifyPublisher("nfp_test", client=_netlify_client(mock))
    url = pub.publish("ytcs-vid1", staging)
    pub.close()
    assert url == "https://ytcs-vid1.netlify.app"
    methods = [m for m, _, _, _ in mock.requests]
    assert methods.count("POST") == 1  # only the deploy — no site creation
    assert "PATCH" not in methods  # already public — no SSO patch needed
    assert ("POST", "/api/v1/sites/site-999/deploys") in [(m, p) for m, p, _, _ in mock.requests]


def test_netlify_reuse_patches_sso_when_protected(tmp_path: Path):
    """A reused site locked behind SSO must be forced public."""
    mock = _NetlifyMock(existing=[{"id": "site-999", "name": "ytcs-vid1", "sso_login": True}])
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "index.html").write_text("<html></html>", encoding="utf-8")
    pub = NetlifyPublisher("nfp_test", client=_netlify_client(mock))
    url = pub.publish("ytcs-vid1", staging)
    pub.close()
    assert url == "https://ytcs-vid1.netlify.app"
    assert ("PATCH", "/api/v1/sites/site-999") in [(m, p) for m, p, _, _ in mock.requests]


def test_netlify_name_taken_fails(tmp_path: Path):
    mock = _NetlifyMock(existing=[], create_status=422)
    staging = tmp_path / "staging"
    staging.mkdir()
    pub = NetlifyPublisher("nfp_test", client=_netlify_client(mock))
    with pytest.raises(PublishError, match="422"):
        pub.publish("ytcs-taken", staging)
    pub.close()


def test_netlify_requires_token():
    with pytest.raises(PublishError):
        NetlifyPublisher("")


# --------------------------------------------------------------------------- #
# GitHub (mocked HTTP + mocked git)
# --------------------------------------------------------------------------- #
class _GitHubMock:
    def __init__(self, repo_status: int = 201, pages_status: int = 201):
        self.repo_status = repo_status
        self.pages_status = pages_status
        self.requests: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/user":
            return httpx.Response(200, json={"login": "testowner"})
        if request.method == "POST" and request.url.path == "/user/repos":
            return httpx.Response(self.repo_status, json={"full_name": "testowner/ytcs-vid1"})
        if request.method == "POST" and request.url.path == "/repos/testowner/ytcs-vid1/pages":
            return httpx.Response(self.pages_status, json={"html_url": "https://testowner.github.io/ytcs-vid1/"})
        return httpx.Response(404, json={"message": "not found"})


def _github_client(mock: _GitHubMock) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(mock.handler),
                        base_url="https://api.github.com")


def _fake_git(monkeypatch, calls: list[list[str]]):
    def fake(args: list[str], cwd: Path, token: str | None = None):
        calls.append(args)
        import subprocess
        return subprocess.CompletedProcess(args=["git"] + args, returncode=0,
                                           stdout="", stderr="")
    monkeypatch.setattr("yt_commenter_stats.publish._run_git", fake)


def test_github_full_flow(monkeypatch, tmp_path: Path):
    mock = _GitHubMock()
    calls: list[list[str]] = []
    _fake_git(monkeypatch, calls)
    pub = GitHubPublisher("ghp_test", client=_github_client(mock))
    url = pub.publish("ytcs-vid1", tmp_path)
    pub.close()
    assert url == "https://testowner.github.io/ytcs-vid1/"
    # API sequence: owner → repo → pages.
    assert mock.requests == [
        ("GET", "/user"),
        ("POST", "/user/repos"),
        ("POST", "/repos/testowner/ytcs-vid1/pages"),
    ]
    # Git sequence: init → config → add → commit → remote → push.
    assert calls[0] == ["init", "-b", "main"]
    assert ["add", "-A"] in calls
    assert any(a[:2] == ["remote", "add"] and a[3].startswith("https://x-access-token:ghp_test@") for a in calls)
    assert calls[-1] == ["push", "--force", "origin", "main"]


def test_github_repo_exists_422_continues(monkeypatch, tmp_path: Path):
    mock = _GitHubMock(repo_status=422)
    calls: list[list[str]] = []
    _fake_git(monkeypatch, calls)
    pub = GitHubPublisher("ghp_test", client=_github_client(mock))
    url = pub.publish("ytcs-vid1", tmp_path)
    pub.close()
    assert url == "https://testowner.github.io/ytcs-vid1/"


def test_github_pages_already_configured_409_continues(monkeypatch, tmp_path: Path):
    mock = _GitHubMock(pages_status=409)
    calls: list[list[str]] = []
    _fake_git(monkeypatch, calls)
    pub = GitHubPublisher("ghp_test", client=_github_client(mock))
    url = pub.publish("ytcs-vid1", tmp_path)
    pub.close()
    assert url == "https://testowner.github.io/ytcs-vid1/"


def test_github_api_failure_raises(monkeypatch, tmp_path: Path):
    class _Fail(_GitHubMock):
        def handler(self, request: httpx.Request) -> httpx.Response:
            self.requests.append((request.method, request.url.path))
            return httpx.Response(500, json={"message": "boom"})

    calls: list[list[str]] = []
    _fake_git(monkeypatch, calls)
    pub = GitHubPublisher("ghp_test", client=_github_client(_Fail()))
    with pytest.raises(PublishError, match="GET /user"):
        pub.publish("ytcs-vid1", tmp_path)
    pub.close()


def test_run_git_redacts_token_on_failure(monkeypatch, tmp_path: Path):
    """_run_git must redact the token from git's stderr before raising."""
    import subprocess

    from yt_commenter_stats.publish import _run_git

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=["git"], returncode=128, stdout="",
            stderr="fatal: auth failed for https://x-access-token:ghp_SECRET@github.com/o/r.git",
        )

    monkeypatch.setattr("yt_commenter_stats.publish.subprocess.run", fake_run)
    with pytest.raises(PublishError) as ei:
        _run_git(["push", "--force", "origin", "main"], tmp_path, token="ghp_SECRET")
    assert "ghp_SECRET" not in str(ei.value)
    assert "<redacted>" in str(ei.value)


def test_github_requires_token():
    with pytest.raises(PublishError):
        GitHubPublisher("")


# --------------------------------------------------------------------------- #
# orchestration: independent targets
# --------------------------------------------------------------------------- #
def test_publish_site_both_independent(monkeypatch, tmp_path: Path):
    out = _make_out_dir(tmp_path)
    staged = stage_site(out, single_file=False)

    # Netlify fails (500 on every request), GitHub succeeds.
    def net_fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "boom"})

    gh_mock = _GitHubMock()
    calls: list[list[str]] = []
    _fake_git(monkeypatch, calls)

    import yt_commenter_stats.publish as pubmod
    monkeypatch.setattr(
        pubmod, "NetlifyPublisher",
        lambda token: NetlifyPublisher(token, client=httpx.Client(
            transport=httpx.MockTransport(net_fail))),
    )
    monkeypatch.setattr(
        pubmod, "GitHubPublisher",
        lambda token: GitHubPublisher(token, client=_github_client(gh_mock)),
    )

    try:
        results = publish_site("both", staged,
                               netlify_token="nfp_x", github_token="ghp_x")
    finally:
        staged.close()

    assert len(results) == 2
    by_target = {r.target: r for r in results}
    assert by_target["netlify"].ok is False
    assert by_target["netlify"].error is not None
    assert "500" in by_target["netlify"].error
    assert by_target["github"].ok is True
    assert by_target["github"].url == "https://testowner.github.io/ytcs-vid1/"


def test_publish_site_single_target(monkeypatch):
    gh_mock = _GitHubMock()
    import yt_commenter_stats.publish as pubmod

    class _Staged:
        staging_dir = Path("/nonexistent")
        video_id = "vid1"

    monkeypatch.setattr(pubmod, "GitHubPublisher",
                        lambda token: GitHubPublisher(token, client=_github_client(gh_mock)))
    monkeypatch.setattr(pubmod, "_run_git", lambda *a, **k: None)
    results = publish_site("github", _Staged(), github_token="ghp_x")
    assert len(results) == 1
    assert results[0].target == "github"
    assert results[0].url == "https://testowner.github.io/ytcs-vid1/"
