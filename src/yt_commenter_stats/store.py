"""Store — sqlite persistence + run-config.json (secrets redacted).

The sqlite DB is written *fresh* into the output dir on a harvest run (a
result artifact, not an accumulator). A cross-video run *appends* to the
existing DB and never re-fetches what is already present
(``cross_video_done`` guard).

``run-config.json`` documents every run's full CLI config — the API key and
any secret-bearing argv values are always stored as ``"<redacted>"``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .config import REDACTED, Config
from .models import Comment, Commenter, Video

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS video (
    id TEXT PRIMARY KEY,
    url TEXT,
    title TEXT,
    comment_count INT,
    is_input INT,
    captured_at TEXT,
    published_at TEXT
);
CREATE TABLE IF NOT EXISTS commenter (
    channel_id TEXT PRIMARY KEY,
    name TEXT,
    country TEXT,
    created_at TEXT,
    subscriber_count INT,
    view_count INT,
    video_count INT,
    enriched INT,
    cross_video_done INT,
    cross_video_count INT
);
CREATE TABLE IF NOT EXISTS comment (
    id TEXT PRIMARY KEY,
    commenter_channel_id TEXT REFERENCES commenter(channel_id),
    video_id TEXT REFERENCES video(id),
    text TEXT,
    length INT,
    published_at TEXT,
    like_count INT,
    is_reply INT,
    parent_id TEXT,
    source TEXT
);
CREATE TABLE IF NOT EXISTS run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT,
    config_json TEXT,
    started_at TEXT,
    finished_at TEXT,
    api_calls INT,
    comments_added INT
);
CREATE INDEX IF NOT EXISTS idx_comment_published_at ON comment(published_at);
CREATE INDEX IF NOT EXISTS idx_comment_commenter ON comment(commenter_channel_id);
CREATE INDEX IF NOT EXISTS idx_comment_video ON comment(video_id);
"""


def utcnow_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Secret-bearing argv elements. The CLI itself only exposes ``--api-key``;
# the env-assignment forms are defensive (cover full-command-line style argv).
_SECRET_FLAGS = ("--api-key",)
_SECRET_ENV_NAMES = ("NETLIFY_AUTH_TOKEN", "GITHUB_TOKEN")


def redact_argv(argv: list[str]) -> list[str]:
    """Return a copy of ``argv`` with secret-bearing values replaced by
    :data:`REDACTED` (safe to persist in run-config.json).

    Redacts the value of ``--api-key`` (both ``--api-key <value>`` and
    ``--api-key=<value>``) and, defensively, any ``NETLIFY_AUTH_TOKEN=…`` /
    ``GITHUB_TOKEN=…`` env-assignment elements. All other elements pass
    through unchanged; the input list is not mutated.
    """
    out: list[str] = []
    i, n = 0, len(argv)
    while i < n:
        tok = argv[i]
        if tok in _SECRET_FLAGS and i + 1 < n:
            out.append(tok)
            out.append(REDACTED)
            i += 2
            continue
        redacted = None
        if tok.startswith("--api-key="):
            redacted = "--api-key=" + REDACTED
        else:
            for name in _SECRET_ENV_NAMES:
                if tok.startswith(name + "="):
                    redacted = name + "=" + REDACTED
                    break
        out.append(redacted if redacted is not None else tok)
        i += 1
    return out


class Store:
    """sqlite + run-config.json in the output directory."""

    def __init__(self, output_dir: Path, fresh: bool = True) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.output_dir / "comments.db"
        if fresh and self.db_path.exists():
            self.db_path.unlink()
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        # One-off migration for pre-existing DBs (CREATE TABLE IF NOT EXISTS
        # never adds columns to an existing table): add published_at if absent.
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(video)")}
        if "published_at" not in cols:
            self._conn.execute("ALTER TABLE video ADD COLUMN published_at TEXT")
        self._conn.commit()

    # -- upserts ------------------------------------------------------------ #
    # The public upsert_* methods commit (safe standalone use); upsert_many
    # calls the _upsert_* primitives directly and commits once for the whole
    # batch (one transaction, not O(n) commits).
    def upsert_video(self, v: Video) -> None:
        self._upsert_video(v)
        self._conn.commit()

    def _upsert_video(self, v: Video) -> None:
        self._conn.execute(
            """INSERT INTO video (id, url, title, comment_count, is_input, captured_at,
                                  published_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 url=excluded.url,
                 title=CASE WHEN excluded.title != '' THEN excluded.title ELSE video.title END,
                 comment_count=COALESCE(excluded.comment_count, video.comment_count),
                 is_input=MAX(video.is_input, excluded.is_input),
                 published_at=CASE WHEN excluded.published_at != ''
                                  THEN excluded.published_at ELSE video.published_at END""",
            (v.id, v.url, v.title, v.comment_count, int(v.is_input), v.captured_at,
             v.published_at),
        )

    def upsert_commenter(self, c: Commenter) -> None:
        self._upsert_commenter(c)
        self._conn.commit()

    def _upsert_commenter(self, c: Commenter) -> None:
        self._conn.execute(
            """INSERT INTO commenter (channel_id, name, country, created_at,
                                      subscriber_count, view_count, video_count,
                                      enriched, cross_video_done, cross_video_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(channel_id) DO UPDATE SET
                 name=CASE WHEN excluded.name != '' THEN excluded.name ELSE commenter.name END,
                 country=CASE WHEN excluded.country != '' THEN excluded.country ELSE commenter.country END,
                 created_at=CASE WHEN excluded.created_at != '' THEN excluded.created_at ELSE commenter.created_at END,
                 subscriber_count=COALESCE(excluded.subscriber_count, commenter.subscriber_count),
                 view_count=COALESCE(excluded.view_count, commenter.view_count),
                 video_count=COALESCE(excluded.video_count, commenter.video_count),
                 enriched=MAX(commenter.enriched, excluded.enriched),
                 cross_video_done=MAX(commenter.cross_video_done, excluded.cross_video_done),
                 cross_video_count=MAX(commenter.cross_video_count, excluded.cross_video_count)""",
            (
                c.channel_id, c.name, c.country, c.created_at,
                c.subscriber_count, c.view_count, c.video_count,
                int(c.enriched), int(c.cross_video_done), c.cross_video_count,
            ),
        )

    def upsert_comment(self, c: Comment) -> None:
        self._upsert_comment(c)
        self._conn.commit()

    def _upsert_comment(self, c: Comment) -> None:
        self._conn.execute(
            """INSERT INTO comment (id, commenter_channel_id, video_id, text, length,
                                    published_at, like_count, is_reply, parent_id, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 published_at=CASE WHEN excluded.published_at != ''
                                  THEN excluded.published_at ELSE comment.published_at END,
                 like_count=COALESCE(excluded.like_count, comment.like_count),
                 text=CASE WHEN excluded.text != '' THEN excluded.text ELSE comment.text END""",
            (
                c.id, c.commenter_channel_id, c.video_id, c.text, c.length,
                c.published_at, c.like_count, int(c.is_reply), c.parent_id, c.source,
            ),
        )

    def upsert_many(self, videos: list[Video], commenters: list[Commenter], comments: list[Comment]) -> None:
        """Bulk upsert — a single commit for the whole batch."""
        for v in videos:
            self._upsert_video(v)
        for c in commenters:
            self._upsert_commenter(c)
        for cm in comments:
            self._upsert_comment(cm)
        self._conn.commit()

    # -- loads -------------------------------------------------------------- #
    def load_videos(self) -> list[Video]:
        rows = self._conn.execute("SELECT * FROM video ORDER BY is_input DESC, title").fetchall()
        return [
            Video(
                id=r["id"], url=r["url"], title=r["title"], comment_count=r["comment_count"],
                is_input=bool(r["is_input"]), captured_at=r["captured_at"],
                published_at=r["published_at"] or "",
            )
            for r in rows
        ]

    def load_commenters(self) -> list[Commenter]:
        rows = self._conn.execute("SELECT * FROM commenter ORDER BY channel_id").fetchall()
        return [
            Commenter(
                channel_id=r["channel_id"], name=r["name"], country=r["country"],
                created_at=r["created_at"], subscriber_count=r["subscriber_count"],
                view_count=r["view_count"], video_count=r["video_count"],
                enriched=bool(r["enriched"]), cross_video_done=bool(r["cross_video_done"]),
                cross_video_count=r["cross_video_count"] or 0,
            )
            for r in rows
        ]

    def load_comments(self) -> list[Comment]:
        rows = self._conn.execute(
            "SELECT * FROM comment ORDER BY rowid"
        ).fetchall()
        return [
            Comment(
                id=r["id"], commenter_channel_id=r["commenter_channel_id"],
                video_id=r["video_id"], text=r["text"], length=r["length"],
                published_at=r["published_at"], like_count=r["like_count"],
                is_reply=bool(r["is_reply"]), parent_id=r["parent_id"],
                source=r["source"],
            )
            for r in rows
        ]

    def comment_counts_by_commenter(self) -> dict[str, int]:
        rows = self._conn.execute(
            """SELECT commenter_channel_id, COUNT(*) AS n FROM comment
               GROUP BY commenter_channel_id"""
        ).fetchall()
        return {r["commenter_channel_id"]: r["n"] for r in rows}

    def count_comments(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM comment").fetchone()[0]

    # -- run config --------------------------------------------------------- #
    def save_run_config(self, cfg: Config, argv: list[str], mode: str, started_at: str,
                        finished_at: str, api_calls: int, comments_added: int) -> None:
        """Append a run record to run-config.json (key + argv secrets
        redacted) and the ``run`` table."""
        record = {
            "mode": mode,
            "argv": redact_argv(argv),
            "config": cfg.resolved_redacted(),
            "started_at": started_at,
            "finished_at": finished_at,
            "api_calls": api_calls,
            "comments_added": comments_added,
        }
        path = self.output_dir / "run-config.json"
        data: dict | None = None
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except json.JSONDecodeError:
                pass
            if data is None:
                # A corrupt file must not silently wipe the runs history:
                # back it up first, then start fresh.
                backup = path.with_name(f"{path.name}.corrupt-{started_at}")
                path.rename(backup)
                log.warning(
                    "run-config.json was corrupt — backed up to %s and starting fresh",
                    backup,
                )
        if data is None:
            data = {}
        runs = data.get("runs", [])
        runs.append(record)
        data["runs"] = runs
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        self._conn.execute(
            "INSERT INTO run (mode, config_json, started_at, finished_at, api_calls, comments_added) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (mode, json.dumps(record["config"], ensure_ascii=False), started_at,
             finished_at, api_calls, comments_added),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
