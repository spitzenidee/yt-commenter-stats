"""Store tests: sqlite round-trip, append semantics, run-config redaction."""

from __future__ import annotations

import json
from pathlib import Path

from yt_commenter_stats.config import Config
from yt_commenter_stats.models import Comment, Commenter, Video
from yt_commenter_stats.store import Store, redact_argv


def _video() -> Video:
    return Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                 title="Test", comment_count=10, is_input=True,
                 captured_at="2026-10-12T12:00:00Z")


def _commenter() -> Commenter:
    return Commenter(channel_id="UC1", name="Alice", country="DE",
                     created_at="2015-03-12", subscriber_count=100,
                     view_count=1000, video_count=5, enriched=True)


def _comment(cid: str = "c1") -> Comment:
    return Comment(id=cid, commenter_channel_id="UC1", video_id="vid1",
                   text="hello world", published_at="2019-11-21T07:44:28Z",
                   like_count=10, is_reply=False, source="harvest")


def test_preexisting_db_migration_adds_published_at(tmp_path: Path):
    """A DB created before the published_at column exists must be migrated
    in place (CREATE TABLE IF NOT EXISTS never adds columns): the column
    appears, old rows load with an empty published_at, and new upserts
    persist the value."""
    import sqlite3

    db = tmp_path / "comments.db"  # Store's fixed DB filename
    conn = sqlite3.connect(db)
    conn.executescript(
        """CREATE TABLE video (
               id TEXT PRIMARY KEY,
               url TEXT,
               title TEXT,
               comment_count INT,
               is_input INT,
               captured_at TEXT
           );
           INSERT INTO video (id, url, title, comment_count, is_input, captured_at)
           VALUES ('vid1', 'https://www.youtube.com/watch?v=vid1', 'Old', 5, 1,
                   '2026-01-01T00:00:00Z');"""
    )
    conn.commit()
    conn.close()

    store = Store(tmp_path, fresh=False)  # opens the legacy DB
    legacy = store.load_videos()
    assert len(legacy) == 1
    assert legacy[0].published_at == ""  # old row → empty, no crash

    # New upserts persist published_at; legacy rows are untouched.
    store.upsert_video(Video(id="vid2", url="https://www.youtube.com/watch?v=vid2",
                             title="New", is_input=True, captured_at="2026-10-12T12:00:00Z",
                             published_at="2009-10-24T09:00:00Z"))
    by_id = {v.id: v for v in store.load_videos()}
    assert by_id["vid2"].published_at == "2009-10-24T09:00:00Z"
    assert by_id["vid1"].published_at == ""

    # Re-upserting a legacy video with a known date fills it in once.
    store.upsert_video(Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                             title="Old", is_input=True, captured_at="2026-10-12T12:00:00Z",
                             published_at="2009-10-24T09:00:00Z"))
    by_id = {v.id: v for v in store.load_videos()}
    assert by_id["vid1"].published_at == "2009-10-24T09:00:00Z"
    store.close()


def test_roundtrip(tmp_path: Path):
    store = Store(tmp_path, fresh=True)
    store.upsert_many([_video()], [_commenter()], [_comment()])
    store.close()

    store = Store(tmp_path, fresh=False)
    videos = store.load_videos()
    commenters = store.load_commenters()
    comments = store.load_comments()
    assert len(videos) == 1 and videos[0].is_input
    assert len(commenters) == 1 and commenters[0].created_at == "2015-03-12"
    assert len(comments) == 1 and comments[0].published_at == "2019-11-21T07:44:28Z"
    assert store.comment_counts_by_commenter() == {"UC1": 1}
    store.close()


def test_fresh_wipes_db(tmp_path: Path):
    store = Store(tmp_path, fresh=True)
    store.upsert_many([_video()], [_commenter()], [_comment()])
    store.close()

    store = Store(tmp_path, fresh=True)  # harvest run → fresh DB
    assert store.load_comments() == []
    assert store.load_commenters() == []
    store.close()


class _CommitCountingProxy:
    """Wraps the sqlite connection and counts commit() calls.

    (sqlite3.Connection is a C type — its attributes can't be monkeypatched.)
    """

    def __init__(self, conn) -> None:
        self._conn = conn
        self.commits = 0

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def commit(self) -> None:
        self.commits += 1
        self._conn.commit()

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


def test_upsert_many_single_commit(tmp_path: Path):
    """upsert_many must commit once for the whole batch (one transaction),
    not per row (O(n) commits)."""
    store = Store(tmp_path, fresh=True)
    proxy = _CommitCountingProxy(store._conn)
    store._conn = proxy  # type: ignore[assignment]
    store.upsert_many([_video()], [_commenter()], [_comment("a"), _comment("b")])
    assert proxy.commits == 1
    # The batch is fully visible after the single commit.
    assert store.count_comments() == 2
    store.close()


def test_upsert_preserves_existing_timestamp(tmp_path: Path):
    store = Store(tmp_path, fresh=True)
    store.upsert_many([_video()], [_commenter()], [_comment()])
    # Re-upsert the same comment without a timestamp (e.g. cross-video merge).
    store.upsert_comment(Comment(id="c1", commenter_channel_id="UC1",
                                 video_id="vid1", text="hello world",
                                 published_at="", source="cross-video"))
    c = store.load_comments()[0]
    assert c.published_at == "2019-11-21T07:44:28Z"  # not clobbered
    store.close()


def test_run_config_redacts_key(tmp_path: Path):
    """The key must not leak via *either* persistence path: config.api_key
    (redacted by resolved_redacted) AND the raw argv (redacted by
    redact_argv) — the S1 leak was the argv path."""
    store = Store(tmp_path, fresh=True)
    cfg = Config(video_url="https://www.youtube.com/watch?v=vid1",
                 output_dir=tmp_path, api_key="AIzaSECRETKEY1234567890abcdefghij")
    store.save_run_config(
        cfg,
        ["vid1", "-o", str(tmp_path), "--api-key", "AIzaSECRETKEY1234567890abcdefghij"],
        "harvest", "2026-10-12T12:00:00Z", "2026-10-12T12:05:00Z", 10, 5,
    )
    store.close()

    raw = (tmp_path / "run-config.json").read_text(encoding="utf-8")
    assert "AIzaSECRETKEY1234567890abcdefghij" not in raw
    data = json.loads(raw)
    assert data["runs"][0]["config"]["api_key"] == "<redacted>"
    assert data["runs"][0]["argv"] == [
        "vid1", "-o", str(tmp_path), "--api-key", "<redacted>"
    ]
    assert data["runs"][0]["mode"] == "harvest"
    assert data["runs"][0]["api_calls"] == 10


def test_redact_argv():
    """redact_argv: --api-key (both forms) and the env-assignment tokens are
    redacted; everything else passes through; the input list is not mutated."""
    argv = [
        "vid1",
        "-o", "/tmp/out",
        "--api-key", "AIzaSECRETKEY1234567890abcdefghij",
        "--max-comments", "100",
    ]
    out = redact_argv(argv)
    assert out == [
        "vid1", "-o", "/tmp/out", "--api-key", "<redacted>", "--max-comments", "100",
    ]
    assert argv[4] == "AIzaSECRETKEY1234567890abcdefghij"  # input untouched

    # equals form + env-assignment tokens (defensive)
    out2 = redact_argv([
        "--api-key=AIzaSECRETKEY1234567890abcdefghij",
        "NETLIFY_AUTH_TOKEN=nfp_secret",
        "GITHUB_TOKEN=ghp_secret",
        "--delay", "1.5",
    ])
    assert out2 == [
        "--api-key=<redacted>",
        "NETLIFY_AUTH_TOKEN=<redacted>",
        "GITHUB_TOKEN=<redacted>",
        "--delay", "1.5",
    ]

    # trailing --api-key without a value: nothing to redact, passes through
    assert redact_argv(["--api-key"]) == ["--api-key"]
    assert redact_argv([]) == []


def test_run_config_corrupt_backed_up(tmp_path: Path):
    """A corrupt run-config.json is backed up before being replaced — the
    runs history is not silently lost."""
    (tmp_path / "run-config.json").write_text("{not valid json", encoding="utf-8")
    store = Store(tmp_path, fresh=True)
    cfg = Config(output_dir=tmp_path, api_key="AIzaX")
    store.save_run_config(
        cfg, [], "harvest", "2026-11-11T12:00:00Z", "2026-11-11T12:05:00Z", 1, 1,
    )
    store.close()

    # The corrupt file is preserved under a backup name…
    backups = sorted(p.name for p in tmp_path.glob("run-config.json.corrupt-*"))
    assert len(backups) == 1
    assert (tmp_path / backups[0]).read_text(encoding="utf-8") == "{not valid json"
    # …and the new file carries exactly the new run.
    data = json.loads((tmp_path / "run-config.json").read_text(encoding="utf-8"))
    assert len(data["runs"]) == 1
    assert data["runs"][0]["mode"] == "harvest"


def test_run_config_appends(tmp_path: Path):
    store = Store(tmp_path, fresh=True)
    cfg = Config(output_dir=tmp_path, api_key="AIzaX")
    store.save_run_config(cfg, [], "harvest", "t1", "t2", 1, 1)
    store.save_run_config(cfg, [], "cross-video-only", "t3", "t4", 2, 2)
    store.close()
    data = json.loads((tmp_path / "run-config.json").read_text(encoding="utf-8"))
    assert len(data["runs"]) == 2
    assert data["runs"][1]["mode"] == "cross-video-only"
