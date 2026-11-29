"""CLI tests: key fail-fast, URL parsing, arg validation."""

from __future__ import annotations

from pathlib import Path

from yt_commenter_stats.cli import main
from yt_commenter_stats.pipeline import extract_video_id


def test_version_matches_pyproject():
    """__version__ is sourced from pyproject (installed metadata) — this
    test fails if the two ever drift."""
    import tomllib

    from yt_commenter_stats import __version__

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with pyproject.open("rb") as f:
        spec = tomllib.load(f)
    assert __version__ == spec["project"]["version"]


def test_extract_video_id():
    assert extract_video_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    try:
        extract_video_id("not a url")
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_missing_key_fails_fast(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env in the CWD
    rc = main(["dQw4w9WgXcQ", "-o", str(tmp_path / "out")])
    assert rc == 2  # fail-fast, before any scraping


def test_missing_video_url_fails(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "AIzaTestKey1234567890abcdefghij")
    monkeypatch.chdir(tmp_path)
    rc = main(["-o", str(tmp_path / "out")])
    assert rc == 2


def test_cross_video_only_rejects_video_url(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "AIzaTestKey1234567890abcdefghij")
    monkeypatch.chdir(tmp_path)
    rc = main(["dQw4w9WgXcQ", "-o", str(tmp_path / "out"), "--cross-video-only"])
    assert rc == 2


def test_enrich_only_rejects_video_url(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "AIzaTestKey1234567890abcdefghij")
    monkeypatch.chdir(tmp_path)
    rc = main(["dQw4w9WgXcQ", "-o", str(tmp_path / "out"), "--enrich-only"])
    assert rc == 2


# --- mode D (publish) ------------------------------------------------------- #

def _clear_publish_env(monkeypatch):
    for var in ("YOUTUBE_API_KEY", "NETLIFY_AUTH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)


def test_publish_requires_target(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    rc = main(["--publish", "-o", str(tmp_path / "out")])
    assert rc == 2


def test_publish_rejects_video_url(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NETLIFY_AUTH_TOKEN", "nfp_test")
    rc = main(["dQw4w9WgXcQ", "-o", str(tmp_path / "out"),
               "--publish", "--target", "netlify"])
    assert rc == 2


def test_target_without_publish_rejected(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("YOUTUBE_API_KEY", "AIzaTestKey1234567890abcdefghij")
    rc = main(["dQw4w9WgXcQ", "-o", str(tmp_path / "out"), "--target", "netlify"])
    assert rc == 2


def test_publish_missing_netlify_token_fails_fast(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    rc = main(["--publish", "-o", str(tmp_path / "out"), "--target", "netlify"])
    assert rc == 2  # token fail-fast, no YouTube key needed at all


def test_publish_missing_github_token_fails_fast(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    rc = main(["--publish", "-o", str(tmp_path / "out"), "--target", "github"])
    assert rc == 2


def test_publish_both_requires_both_tokens(tmp_path: Path, monkeypatch):
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NETLIFY_AUTH_TOKEN", "nfp_test")
    rc = main(["--publish", "-o", str(tmp_path / "out"), "--target", "both"])
    assert rc == 2  # GITHUB_TOKEN still missing


def test_publish_works_without_youtube_key(tmp_path: Path, monkeypatch):
    """Publish mode must get PAST the YouTube key fail-fast (exit 2).

    With tokens present but an empty output dir, the run proceeds to
    staging and fails there (exit 1) — proving the key check was skipped.
    """
    _clear_publish_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NETLIFY_AUTH_TOKEN", "nfp_test")
    rc = main(["--publish", "-o", str(tmp_path / "out"), "--target", "netlify"])
    assert rc == 1  # staging failure (no comments.db), NOT the key fail-fast (2)
