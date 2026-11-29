"""Harvest replies: a harvested reply must carry its thread's top-level
comment id as ``parent_id`` (the thread link; cross-video replies already
set it)."""

from __future__ import annotations

from pathlib import Path

from yt_commenter_stats.config import Config
from yt_commenter_stats.innertube import InnertubeClient
from yt_commenter_stats.models import Video
from yt_commenter_stats.pipeline import CommentHarvester

API_KEY = "AIzaTestKey1234567890abcdefghij"


class FakeInnertube(InnertubeClient):
    """Stands in for InnertubeClient: one top-level page + one reply page."""

    def __init__(self) -> None:
        super().__init__(delay=0.0)
        self._continuation = "TOP"
        self.pages: list[str] = []

    def comments_page(self, continuation: str):
        self.pages.append(continuation)
        if continuation == "TOP":
            return (
                [
                    {
                        "id": "top1", "channel_id": "UC1", "name": "@a",
                        "text": "top level", "relative_time": "1h ago",
                        "like_count": 1, "reply_count": 1,
                    },
                ],
                None,
                [("top1", "REPLIES")],
            )
        # "REPLIES" — the thread's reply continuation.
        return (
            [
                {
                    "id": "rep1", "channel_id": "UC2", "name": "@b",
                    "text": "a reply", "relative_time": "30m ago",
                    "like_count": 0, "reply_count": None,
                },
            ],
            None,
            [],
        )

    def close(self) -> None:
        pass


def test_harvest_replies_carry_parent_id(tmp_path: Path):
    cfg = Config(
        output_dir=tmp_path,
        mode="harvest",
        api_key=API_KEY,
        delay=0.0,
        include_replies=True,
    )
    fake = FakeInnertube()
    harvester = CommentHarvester(fake, cfg)
    # resolve_video() normally sets the continuation from the watch page.
    harvester._continuation = "TOP"
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", is_input=True, captured_at="2026-11-11T12:00:00Z")
    comments = harvester.harvest(video)

    by_id = {c.id: c for c in comments}
    assert set(by_id) == {"top1", "rep1"}
    # Top-level: not a reply, no parent.
    assert by_id["top1"].is_reply is False
    assert by_id["top1"].parent_id is None
    # Reply: linked to its thread's top-level comment.
    assert by_id["rep1"].is_reply is True
    assert by_id["rep1"].parent_id == "top1"
    # The reply continuation was actually fetched.
    assert fake.pages == ["TOP", "REPLIES"]


def test_harvest_without_replies(tmp_path: Path):
    cfg = Config(
        output_dir=tmp_path,
        mode="harvest",
        api_key=API_KEY,
        delay=0.0,
        include_replies=False,
    )
    fake = FakeInnertube()
    harvester = CommentHarvester(fake, cfg)
    harvester._continuation = "TOP"
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", is_input=True, captured_at="2026-11-11T12:00:00Z")
    comments = harvester.harvest(video)

    assert [c.id for c in comments] == ["top1"]
    assert fake.pages == ["TOP"]  # no reply fetch
