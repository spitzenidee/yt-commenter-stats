"""Publish (Mode D) — staging + Netlify / GitHub Pages publishers.

One command publishes the rendered site to both hosts:

- :func:`stage_site` copies the *publishable* site files into a clean
  staging dir (``comments.db`` / ``run-config.json`` / ``.tmp/`` are
  **never** staged). With ``single_file`` the self-contained
  ``index.html`` is rebuilt from ``comments.db`` first.
- :class:`NetlifyPublisher` — pure REST via httpx (no new deps): look the
  site up by name, create it if absent, deploy the staged files as a ZIP.
- :class:`GitHubPublisher` — REST API (owner lookup, repo create, Pages
  enable) + git CLI push (token-in-URL remote, redacted on error).

Deterministic naming (``ytcs-<video_id>``) means re-publishing the same
result updates the *same* URL on both hosts — no duplicate sites/repos.

Tokens are never logged or persisted: they live only in the in-memory
Config (redacted in run-config.json) and in the request headers / git
remote URL (redacted from any error output).
"""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .models import Video
from .site import SiteBuilder, build_payload, resolve_site_dir
from .store import Store

log = logging.getLogger(__name__)

_NETLIFY_BASE = "https://api.netlify.com/api/v1"
_GITHUB_API = "https://api.github.com"
_GITHUB_WEB = "https://github.com"

# Multi-file staging allowlist — anything else in the output dir
# (comments.db, run-config.json, .tmp/, …) is never staged.
_STAGE_FILES = ("index.html", "app.js", "style.css", "data.js")
_STAGE_DIRS = ("vendor",)

_HTTP_TIMEOUT = 120.0  # seconds (ZIP deploy of a ~1.3 MB site is fast)
_GIT_TIMEOUT = 180.0  # seconds (fresh clone-free push of a few MB)


class PublishError(Exception):
    """A publish target failed (message is token-free)."""


# --------------------------------------------------------------------------- #
# Naming + staging
# --------------------------------------------------------------------------- #
def deterministic_name(video_id: str) -> str:
    """Deterministic site/repo name for both hosts.

    ``ytcs-`` + video id lowercased, ``_`` → ``-`` (Netlify site names allow
    only lowercase letters/digits/hyphens; one name for both hosts keeps
    re-publishing idempotent — same URL, no duplicates).
    """
    return "ytcs-" + video_id.lower().replace("_", "-")


@dataclass
class StagedSite:
    """A clean staging dir with exactly the publishable site files."""

    staging_dir: Path
    video_id: str

    def close(self) -> None:
        shutil.rmtree(self.staging_dir, ignore_errors=True)


def find_input_video(videos: list[Video]) -> Video | None:
    """The input video of a result set: the first ``is_input`` row, else
    the first row (a cross-video-only DB may carry no input video)."""
    return next((v for v in videos if v.is_input), videos[0] if videos else None)


def input_video_id(out_dir: Path) -> str:
    """The input video id from the output dir's comments.db."""
    db = Path(out_dir) / "comments.db"
    if not db.is_file():
        raise PublishError(
            f"No comments.db in {out_dir} — run a harvest first (publish "
            "needs an existing result dir)."
        )
    store = Store(out_dir, fresh=False)
    try:
        videos = store.load_videos()
    finally:
        store.close()
    input_video = find_input_video(videos)
    if input_video is None:
        raise PublishError(f"No input video in {out_dir}/comments.db — cannot publish.")
    return input_video.id


def stage_site(out_dir: Path, single_file: bool, site_dir: Path | None = None) -> StagedSite:
    """Copy the publishable site files into a clean temp staging dir.

    - multi-file: ``index.html``, ``app.js``, ``style.css``, ``data.js``,
      ``vendor/`` (explicit allowlist — nothing else is ever staged).
    - single-file: rebuild the self-contained ``index.html`` from
      ``comments.db`` via the single-file builder; stage only that file.
    """
    out_dir = Path(out_dir)
    video_id = input_video_id(out_dir)
    staging = Path(tempfile.mkdtemp(prefix="ytcs-stage-"))

    if single_file:
        store = Store(out_dir, fresh=False)
        try:
            videos = store.load_videos()
            commenters = store.load_commenters()
            comments = store.load_comments()
        finally:
            store.close()
        input_video = find_input_video(videos)
        if input_video is None:
            raise PublishError(f"No input video in {out_dir}/comments.db — cannot publish.")
        payload = build_payload(
            input_video, videos, commenters, comments, input_video.captured_at
        )
        builder = SiteBuilder(resolve_site_dir(site_dir), staging)
        builder.build(payload, single_file=True)
    else:
        for name in _STAGE_FILES:
            src = out_dir / name
            if not src.is_file():
                raise PublishError(
                    f"Missing {src} — build the site first (harvest run) before publishing."
                )
            shutil.copy2(src, staging / name)
        for name in _STAGE_DIRS:
            src = out_dir / name
            if src.is_dir():
                shutil.copytree(src, staging / name)

    log.info("Staged %s site in %s (video %s)", "single-file" if single_file else "multi-file",
             staging, video_id)
    return StagedSite(staging_dir=staging, video_id=video_id)


def zip_staging(staging_dir: Path) -> bytes:
    """ZIP of the staging dir with the site files at the ZIP root."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(staging_dir.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(staging_dir).as_posix())
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Netlify
# --------------------------------------------------------------------------- #
class NetlifyPublisher:
    """Netlify deploy via pure REST (httpx) — no CLI, no new deps.

    Idempotent: looks the site up by name first (``GET /sites?name=…``) and
    creates it only if absent (``POST /sites``). Deploys the staged files as
    a ZIP (``POST /sites/{id}/deploys``) — re-publishing deploys to the
    existing site, so the URL stays the same.
    """

    def __init__(self, token: str, base_url: str = _NETLIFY_BASE,
                 client: httpx.Client | None = None) -> None:
        if not token:
            raise PublishError("NetlifyPublisher requires a token (NETLIFY_AUTH_TOKEN).")
        self._base = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=_HTTP_TIMEOUT)
        self._headers = {"Authorization": f"Bearer {token}"}

    def close(self) -> None:
        self._client.close()

    def publish(self, site_name: str, staging_dir: Path) -> str:
        """Deploy the staged site; returns the public URL."""
        site_id = self._find_or_create_site(site_name)
        self._deploy(site_id, staging_dir)
        return f"https://{site_name}.netlify.app"

    # -- internals ---------------------------------------------------------- #
    def _find_or_create_site(self, name: str) -> str:
        r = self._client.get(f"{self._base}/sites", params={"name": name},
                             headers=self._headers)
        if r.status_code == 200:
            sites = r.json()
            if sites:
                log.info("Netlify site %r already exists (id %s) — reusing.",
                         name, sites[0].get("id"))
                # Some accounts default new sites to SSO-protected; a
                # protected site is useless as a share link, so force it open.
                if sites[0].get("sso_login"):
                    self._ensure_public(sites[0]["id"])
                return sites[0]["id"]
        elif r.status_code != 404:
            raise PublishError(f"Netlify GET /sites failed: HTTP {r.status_code}")

        r = self._client.post(f"{self._base}/sites", json={"name": name},
                              headers=self._headers)
        if r.status_code not in (200, 201):
            # 422 = the name is taken (by this or another account).
            raise PublishError(
                f"Netlify could not create site {name!r}: HTTP {r.status_code} "
                f"(422 = name already in use)."
            )
        site_id = r.json()["id"]
        log.info("Netlify site %r created (id %s).", name, site_id)
        # Account-level SSO defaults can lock fresh sites behind a login
        # wall — make the site public before the first deploy goes live.
        self._ensure_public(site_id)
        return site_id

    def _ensure_public(self, site_id: str) -> None:
        """Disable SSO login so the site URL is publicly accessible."""
        r = self._client.patch(f"{self._base}/sites/{site_id}",
                               json={"sso_login": False},
                               headers=self._headers)
        if r.status_code not in (200, 201):
            raise PublishError(
                f"Netlify could not make site {site_id} public: "
                f"HTTP {r.status_code}"
            )
        log.info("Netlify site %s set to public (SSO login disabled).", site_id)

    def _deploy(self, site_id: str, staging_dir: Path) -> None:
        payload = zip_staging(staging_dir)
        r = self._client.post(
            f"{self._base}/sites/{site_id}/deploys",
            content=payload,
            headers={**self._headers, "Content-Type": "application/zip"},
        )
        if r.status_code not in (200, 201):
            raise PublishError(f"Netlify deploy failed: HTTP {r.status_code}")
        log.info("Netlify deploy uploaded (%d bytes ZIP).", len(payload))


# --------------------------------------------------------------------------- #
# GitHub Pages
# --------------------------------------------------------------------------- #
def _run_git(args: list[str], cwd: Path, token: str | None = None) -> subprocess.CompletedProcess:
    """Run a git CLI command (bounded, non-interactive, token-redacted).

    ``token`` is redacted from any captured output before it is raised or
    logged — the remote URL embeds it.
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"  # never hang on a credential prompt
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), env=env,
            capture_output=True, text=True, timeout=_GIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired as e:
        raise PublishError(f"git {' '.join(args[:2])} timed out after {_GIT_TIMEOUT:.0f}s") from e
    if proc.returncode != 0:
        err = proc.stderr or proc.stdout
        if token:
            err = err.replace(token, "<redacted>")
        raise PublishError(
            f"git {' '.join(args[:2])} failed (exit {proc.returncode}): {err.strip()[:500]}"
        )
    return proc


class GitHubPublisher:
    """GitHub Pages publish: REST API + git CLI push.

    - owner resolved from the token (``GET /user``) — not hardcoded.
    - deterministic public repo (``POST /user/repos``; 422 = exists → continue).
    - staged files pushed to ``main`` via the git CLI (token-in-URL remote,
      force push — the repo is a pure artifact mirror).
    - Pages enabled (``POST /repos/{o}/{r}/pages``; 409 = already configured).
    """

    def __init__(self, token: str, api_base: str = _GITHUB_API,
                 web_base: str = _GITHUB_WEB,
                 client: httpx.Client | None = None) -> None:
        if not token:
            raise PublishError("GitHubPublisher requires a token (GITHUB_TOKEN, classic PAT w/ repo scope).")
        self._api = api_base.rstrip("/")
        self._web = web_base.rstrip("/")
        self._token = token
        self._client = client or httpx.Client(timeout=_HTTP_TIMEOUT)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
        }

    def close(self) -> None:
        self._client.close()

    def publish(self, repo_name: str, staging_dir: Path) -> str:
        """Publish the staged site; returns the Pages URL."""
        owner = self._owner()
        self._ensure_repo(owner, repo_name)
        self._push(owner, repo_name, staging_dir)
        self._enable_pages(owner, repo_name)
        return f"https://{owner}.github.io/{repo_name}/"

    # -- internals ---------------------------------------------------------- #
    def _owner(self) -> str:
        r = self._client.get(f"{self._api}/user", headers=self._headers)
        if r.status_code != 200:
            raise PublishError(f"GitHub GET /user failed: HTTP {r.status_code}")
        return r.json()["login"]

    def _ensure_repo(self, owner: str, name: str) -> None:
        r = self._client.post(f"{self._api}/user/repos",
                              json={"name": name, "private": False},
                              headers=self._headers)
        if r.status_code in (200, 201):
            log.info("GitHub repo %s/%s created.", owner, name)
        elif r.status_code == 422:
            log.info("GitHub repo %s/%s already exists — reusing.", owner, name)
        else:
            raise PublishError(f"GitHub POST /user/repos failed: HTTP {r.status_code}")

    def _push(self, owner: str, name: str, staging_dir: Path) -> None:
        staging = Path(staging_dir)
        _run_git(["init", "-b", "main"], staging, self._token)
        _run_git(["config", "user.email", "yt-commenter-stats@localhost"], staging, self._token)
        _run_git(["config", "user.name", "yt-commenter-stats"], staging, self._token)
        _run_git(["add", "-A"], staging, self._token)
        _run_git(["commit", "-m", f"Publish {name}"], staging, self._token)
        remote = f"https://x-access-token:{self._token}@{self._web.replace('https://', '')}/{owner}/{name}.git"
        _run_git(["remote", "add", "origin", remote], staging, self._token)
        # Force push: the repo is a pure artifact mirror of this staging dir.
        _run_git(["push", "--force", "origin", "main"], staging, self._token)
        log.info("Pushed staged files to %s/%s@main.", owner, name)

    def _enable_pages(self, owner: str, name: str) -> None:
        r = self._client.post(
            f"{self._api}/repos/{owner}/{name}/pages",
            json={"source": {"branch": "main", "path": "/"}},
            headers=self._headers,
        )
        if r.status_code in (200, 201):
            log.info("GitHub Pages enabled for %s/%s.", owner, name)
        elif r.status_code == 409:
            log.info("GitHub Pages already configured for %s/%s.", owner, name)
        else:
            raise PublishError(f"GitHub POST /pages failed: HTTP {r.status_code}")


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
@dataclass
class TargetResult:
    target: str
    url: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def publish_site(target: str, staged: StagedSite,
                 netlify_token: str = "", github_token: str = "") -> list[TargetResult]:
    """Run the selected target(s) **independently**.

    One failure must not prevent the other. Returns one result per target
    (in the order netlify, github).
    """
    name = deterministic_name(staged.video_id)
    targets = ["netlify", "github"] if target == "both" else [target]
    results: list[TargetResult] = []
    for t in targets:
        res = TargetResult(target=t)
        try:
            if t == "netlify":
                pub: NetlifyPublisher | GitHubPublisher = NetlifyPublisher(netlify_token)
            else:
                pub = GitHubPublisher(github_token)
            try:
                res.url = pub.publish(name, staged.staging_dir)
            finally:
                pub.close()
        except Exception as e:  # noqa: BLE001 — one target must not block the other
            res.error = f"{type(e).__name__}: {e}"
            log.error("Publish target %s failed: %s", t, res.error)
        results.append(res)
    return results
