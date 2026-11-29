"""Mode C (``--enrich-only``) pipeline tests, with a fake InnerTube client.

Covers: enriching the remaining (unenriched) commenters of an existing
output dir, the cap, the all-already-enriched no-op, the run record, and
the re-rendered site (``enriched`` flag in data.js).
"""

from __future__ import annotations

import json
from pathlib import Path

from yt_commenter_stats.config import Config
from yt_commenter_stats.innertube import InnertubeClient
from yt_commenter_stats.models import Comment, Commenter, Video
from yt_commenter_stats.pipeline import Pipeline
from yt_commenter_stats.store import Store

API_KEY = "AIzaTestKey1234567890abcdefghij"


class FakeInnertube(InnertubeClient):
    """Stands in for InnertubeClient: deterministic browse/about fixtures.

    Subclasses the real client (no network calls — browse/about_page are
    overridden) so it can be assigned to ``Pipeline._innertube`` cleanly.
    """

    def __init__(self) -> None:
        super().__init__(delay=0.0)
        self.calls: list[tuple[str, str]] = []

    def browse(self, channel_id: str) -> dict:
        self.requests_made += 1
        self.calls.append(("browse", channel_id))
        return {
            "pageHeaderRenderer": {"pageTitle": f"Name {channel_id}"},
            "contentMetadataViewModel": {
                "metadataRows": [
                    {
                        "metadataParts": [
                            {"text": {"content": "42 subscribers"}},
                            {"text": {"content": "7 videos"}},
                        ]
                    }
                ]
            },
            "availableCountries": ["DE"],
        }

    def about_page(self, channel_id: str) -> dict:
        self.requests_made += 1
        self.calls.append(("about", channel_id))
        return {
            "aboutChannelViewModel": {
                "joinedDateText": {"content": "Joined Mar 12, 2015"},
                "country": "Germany",
                "viewCountText": {"content": "1,000 views"},
                "description": "a test channel",
            }
        }

    def close(self) -> None:
        pass


def _seed(out_dir: Path) -> None:
    """One input video + 3 commenters (1 enriched, 2 bare) + comments."""
    store = Store(out_dir, fresh=True)
    video = Video(id="vid1", url="https://www.youtube.com/watch?v=vid1",
                  title="Test", comment_count=3, is_input=True,
                  captured_at="2026-10-12T12:00:00Z")
    commenters = [
        Commenter(channel_id="UCdone", name="Already There", enriched=True,
                  created_at="2010-01-01"),
        Commenter(channel_id="UCbare1", name="", enriched=False),
        Commenter(channel_id="UCbare2", name="", enriched=False),
    ]
    comments = [
        Comment(id="c1", commenter_channel_id="UCdone", video_id="vid1",
                text="a", published_at="2019-11-21T07:44:28Z"),
        Comment(id="c2", commenter_channel_id="UCbare1", video_id="vid1",
                text="bb", published_at="2019-11-21T07:44:28Z"),
        Comment(id="c3", commenter_channel_id="UCbare1", video_id="vid1",
                text="ccc", published_at="2019-11-21T07:44:28Z"),
        Comment(id="c4", commenter_channel_id="UCbare2", video_id="vid1",
                text="dddd", published_at="2019-11-21T07:44:28Z"),
    ]
    store.upsert_many([video], commenters, comments)
    store.close()


def _run_enrich_only(out_dir: Path, max_commenters: int = 500) -> FakeInnertube:
    cfg = Config(
        output_dir=out_dir,
        mode="enrich-only",
        api_key=API_KEY,
        max_commenters=max_commenters,
        delay=0.0,
        enrich_only=True,
    )
    pipe = Pipeline(cfg, argv=[])
    fake = FakeInnertube()
    pipe._innertube = fake
    pipe.run()
    return fake


def _commenters(out_dir: Path) -> dict[str, Commenter]:
    store = Store(out_dir, fresh=False)
    out = {c.channel_id: c for c in store.load_commenters()}
    store.close()
    return out


def test_enrich_only_fills_bare_commenters(tmp_path: Path):
    out_dir = tmp_path / "out"
    _seed(out_dir)
    fake = _run_enrich_only(out_dir)

    cs = _commenters(out_dir)
    assert cs["UCdone"].enriched and cs["UCdone"].name == "Already There"
    for cid in ("UCbare1", "UCbare2"):
        assert cs[cid].enriched, f"{cid} should be enriched"
        assert cs[cid].name == f"Name {cid}"
        assert cs[cid].created_at == "2015-03-12"
        assert cs[cid].country == "Germany"
        assert cs[cid].subscriber_count == 42
    # Both bare commenters were fetched (browse + about each).
    channels = {ch for _, ch in fake.calls}
    assert channels == {"UCbare1", "UCbare2"}
    assert "UCdone" not in channels  # already enriched — not re-fetched

    # Site re-rendered with the enriched flag.
    data_js = out_dir / "data.js"
    assert data_js.is_file()
    payload = json.loads(
        data_js.read_text(encoding="utf-8")[len("window.YTCS_DATA = "):].rstrip(";\n")
    )
    by_id = {c["id"]: c for c in payload["commenters"]}
    assert by_id["UCbare1"]["enriched"] is True
    assert by_id["UCbare1"]["name"] == "Name UCbare1"

    # Run record: mode enrich-only, no comments added.
    runs = json.loads((out_dir / "run-config.json").read_text(encoding="utf-8"))["runs"]
    assert runs[-1]["mode"] == "enrich-only"
    assert runs[-1]["comments_added"] == 0


def test_enrich_only_respects_cap(tmp_path: Path):
    out_dir = tmp_path / "out"
    _seed(out_dir)
    # Cap 1 → only the higher-comment-count bare commenter (UCbare1, 2
    # comments vs UCbare2's 1) is enriched this run.
    _run_enrich_only(out_dir, max_commenters=1)

    cs = _commenters(out_dir)
    assert cs["UCbare1"].enriched
    assert not cs["UCbare2"].enriched
    assert cs["UCbare2"].name == ""  # left bare for a later run

    # A second run fills the remainder.
    _run_enrich_only(out_dir, max_commenters=1)
    cs = _commenters(out_dir)
    assert cs["UCbare2"].enriched


def test_enrich_only_noop_when_all_enriched(tmp_path: Path):
    out_dir = tmp_path / "out"
    _seed(out_dir)
    _run_enrich_only(out_dir)  # first run fills everything
    fake = _run_enrich_only(out_dir)  # second run: nothing left

    assert fake.calls == []  # no fetches at all
    runs = json.loads((out_dir / "run-config.json").read_text(encoding="utf-8"))["runs"]
    assert len(runs) == 2
    assert runs[-1]["mode"] == "enrich-only"
    assert runs[-1]["comments_added"] == 0


def test_enrich_only_requires_existing_db(tmp_path: Path):
    cfg = Config(
        output_dir=tmp_path / "nope",
        mode="enrich-only",
        api_key=API_KEY,
        delay=0.0,
        enrich_only=True,
    )
    pipe = Pipeline(cfg, argv=[])
    try:
        pipe.run()
        raise AssertionError("expected FileNotFoundError")
    except FileNotFoundError:
        pass
