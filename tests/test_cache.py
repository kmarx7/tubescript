from datetime import timedelta
from pathlib import Path

import pytest

from app.cache import Cache
from app.models import Paragraph, Segment, TrackInfo, Transcript, VideoMeta


def make(video_id: str = "abcdefghijk", language: str = "ko", gen: bool = False, at: str = "2026-01-01T00:00:00+00:00", text: str = "안녕") -> Transcript:
    return Transcript(
        video_id=video_id, url=f"https://www.youtube.com/watch?v={video_id}", title="제목", channel="채널",
        duration_sec=10, language=language, is_generated=gen, extractor="transcript_api", fetched_at=at,
        segments=[Segment(0.0, 1.0, text)], paragraphs=[Paragraph(0.0, 1.0, text)], full_text=text,
    )


@pytest.fixture
def cache(tmp_path: Path) -> Cache:
    return Cache(tmp_path / "test.db")


def test_put_then_get(cache: Cache) -> None:
    t = make()
    cache.put(t)
    assert cache.get("abcdefghijk", "ko", False) == t
    assert cache.get("abcdefghijk", "ko", True) is None
    assert cache.get("abcdefghijk", "en", False) is None


def test_force_refresh_overwrites(cache: Cache) -> None:
    cache.put(make(text="옛날"))
    cache.put(make(text="새것", at="2026-02-01T00:00:00+00:00"))
    got = cache.get("abcdefghijk", "ko", False)
    assert got is not None and got.full_text == "새것"
    assert got.fetched_at == "2026-02-01T00:00:00+00:00"


def test_latest_and_history(cache: Cache) -> None:
    cache.put(make(language="ko", at="2026-01-01T00:00:00+00:00"))
    cache.put(make(language="en", gen=True, at="2026-01-02T00:00:00+00:00"))
    cache.put(make(video_id="zzzzzzzzzzz", at="2026-01-03T00:00:00+00:00"))
    assert cache.latest("abcdefghijk").language == "en"
    assert cache.latest("abcdefghijk", "ko").language == "ko"
    assert cache.latest("nonexistent") is None
    hist = cache.history(10)
    assert [h["video_id"] for h in hist] == ["zzzzzzzzzzz", "abcdefghijk", "abcdefghijk"]
    assert hist[0]["title"] == "제목" and hist[1]["is_generated"] is True


def test_tracks_cache_and_ttl(tmp_path: Path) -> None:
    tracks = [TrackInfo("ko", "Korean", False), TrackInfo("en", "English", True)]
    meta = VideoMeta("제목", "채널", 100)
    c = Cache(tmp_path / "a.db")
    c.put_tracks("abcdefghijk", tracks, meta)
    assert c.get_tracks("abcdefghijk") == (tracks, meta)
    expired = Cache(tmp_path / "a.db", tracks_ttl=timedelta(seconds=-1))
    assert expired.get_tracks("abcdefghijk") is None


def test_persists_across_instances(tmp_path: Path) -> None:
    Cache(tmp_path / "p.db").put(make())
    assert Cache(tmp_path / "p.db").get("abcdefghijk", "ko", False) is not None
