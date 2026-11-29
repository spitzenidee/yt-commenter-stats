"""CrossVideoFetcher tests: author filter + snippet mapping (fixture-based)."""

from __future__ import annotations

import pytest

from yt_commenter_stats.crossvideo import (
    CrossVideoFetcher,
    _is_by,
    _snippet_comment,
)

CHANNEL = "UCtarget111111111111111111111"
OTHER = "UCother111111111111111111111111"


def _snippet(cid: str, author: str, video: str = "vidA") -> dict:
    # Faithful to the Data API v3 shape: the comment id lives on the item,
    # not in the snippet (cid is kept for the text/fixture readability).
    return {
        "authorChannelId": {"value": author},
        "videoId": video,
        "textDisplay": f"text {cid}",
        "publishedAt": "2020-05-05T05:05:05Z",
        "likeCount": 7,
    }


def test_is_by():
    assert _is_by(_snippet("c1", CHANNEL), CHANNEL)
    assert not _is_by(_snippet("c1", OTHER), CHANNEL)
    assert not _is_by({}, CHANNEL)


def test_snippet_comment():
    c = _snippet_comment({"id": "c1", "snippet": _snippet("c1", CHANNEL)}, None, False)
    assert c["id"] == "c1"
    assert c["commenter_channel_id"] == CHANNEL
    assert c["video_id"] == "vidA"
    assert c["published_at"] == "2020-05-05T05:05:05Z"
    assert c["like_count"] == 7
    assert c["source"] == "cross-video"
    assert c["is_reply"] is False
    assert c["length"] == len(c["text"])
    assert _snippet_comment({}, None, False) is None


def test_fetch_filters_by_author(monkeypatch):
    """The fetcher keeps only comments posted by the target channel."""
    fetcher = CrossVideoFetcher(api=None, captured_at="2026-10-12T12:00:00Z")

    items = [
        {
            "snippet": {
                "topLevelComment": {"id": "t1", "snippet": _snippet("t1", OTHER)},
                "replies": {
                    "comments": [
                        {"id": "r1", "snippet": _snippet("r1", CHANNEL)},
                        {"id": "r2", "snippet": _snippet("r2", OTHER)},
                    ]
                },
            }
        },
        {
            "snippet": {
                "topLevelComment": {"id": "t2", "snippet": _snippet("t2", CHANNEL, video="vidB")},
                "replies": {"comments": []},
            }
        },
    ]

    class FakeApi:
        def __init__(self):
            self.calls = 0

        def comment_threads_list(self, channel_id, page_token=None):
            self.calls += 1
            if page_token is None:
                return items, "TOK"
            return [], None

    fetcher._api = FakeApi()
    comments, videos, ok = fetcher.fetch_commenter(CHANNEL)
    assert ok
    ids = [c.id for c in comments]
    assert "t1" not in ids  # by another author
    assert "r2" not in ids  # reply by another author
    assert "r1" in ids  # reply by the channel
    assert "t2" in ids  # top-level by the channel
    r1 = next(c for c in comments if c.id == "r1")
    assert r1.is_reply and r1.parent_id == "t1"
    t2 = next(c for c in comments if c.id == "t2")
    assert t2.video_id == "vidB"
    assert {v.id for v in videos} == {"vidA", "vidB"}


def test_fetch_failure_not_ok(monkeypatch):
    fetcher = CrossVideoFetcher(api=None, captured_at="2026-10-12T12:00:00Z")

    from yt_commenter_stats.datapi import DataApiError

    class FailingApi:
        def comment_threads_list(self, channel_id, page_token=None):
            raise DataApiError("Data API 403 (commentsDisabled)", "commentsDisabled")

    fetcher._api = FailingApi()
    comments, videos, ok = fetcher.fetch_commenter(CHANNEL)
    assert not ok
    assert comments == []
    assert videos == []


def test_fetch_quota_exceeded_propagates():
    """QuotaExceeded stops the run: it propagates (not swallowed as a
    per-commenter failure), matching harvest mode and the datapi.py contract."""
    fetcher = CrossVideoFetcher(api=None, captured_at="2026-10-12T12:00:00Z")

    from yt_commenter_stats.datapi import QuotaExceeded

    class QuotaApi:
        def comment_threads_list(self, channel_id, page_token=None):
            raise QuotaExceeded(
                "Data API quota exceeded (10000 units used this run). "
                "Daily quota resets at midnight PDT."
            )

    fetcher._api = QuotaApi()
    with pytest.raises(QuotaExceeded):
        fetcher.fetch_commenter(CHANNEL)
