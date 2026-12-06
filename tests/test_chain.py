"""추출기 체인과 서비스 로직 (네트워크 없음, 가짜 추출기 사용)."""
from pathlib import Path

import pytest

from app.cache import Cache
from app.errors import AllExtractorsFailed, BlockedError, NoTranscriptError
from app.extractors.chain import ExtractorChain
from app.extractors.ytdlp import _tracks_with_urls, parse_json3
from app.models import RawTranscript, Segment, TrackInfo, VideoMeta
from app.service import TranscriptService

VID = "abcdefghijk"


class Fake:
    def __init__(self, name: str, error: Exception | None = None) -> None:
        self.name = name
        self.error = error
        self.calls = 0

    def is_available(self):
        return True, "test"

    def meta(self, video_id):
        return VideoMeta("제목", "채널", 30)

    def list_tracks(self, video_id):
        self.calls += 1
        if self.error:
            raise self.error
        return [TrackInfo("ko", "Korean", False)]

    def fetch(self, video_id, track):
        self.calls += 1
        if self.error:
            raise self.error
        return RawTranscript(video_id, track, [Segment(0, 1, "안녕하세요.")], self.name)


def test_falls_through_on_blocked() -> None:
    a, b = Fake("a", BlockedError()), Fake("b")
    tracks, used = ExtractorChain([a, b]).list_tracks(VID)
    assert used is b and tracks[0].language == "ko"


def test_falls_through_on_unknown_exception() -> None:
    a, b = Fake("a", RuntimeError("boom")), Fake("b")
    raw = ExtractorChain([a, b]).fetch(VID, TrackInfo("ko", "Korean", False))
    assert raw.extractor == "b"


def test_no_transcript_stops_immediately() -> None:
    a, b = Fake("a", NoTranscriptError()), Fake("b")
    with pytest.raises(NoTranscriptError):
        ExtractorChain([a, b]).list_tracks(VID)
    assert b.calls == 0


def test_all_failed_collects_attempts() -> None:
    chain = ExtractorChain([Fake("a", BlockedError(detail="x")), Fake("b", RuntimeError("y"))])
    with pytest.raises(AllExtractorsFailed) as exc:
        chain.list_tracks(VID)
    assert [a.extractor for a in exc.value.attempts] == ["a", "b"]
    assert exc.value.code == "blocked"  # 차단이 하나라도 있으면 차단 메시지


def test_force_fail_flag() -> None:
    a, b = Fake("a"), Fake("b")
    raw = ExtractorChain([a, b], force_fail={"a"}).fetch(VID, TrackInfo("ko", "Korean", False))
    assert raw.extractor == "b" and a.calls == 0


def test_service_second_request_from_cache(tmp_path: Path) -> None:
    ext = Fake("a")
    svc = TranscriptService(Cache(tmp_path / "c.db"), ExtractorChain([ext]), lambda vid: VideoMeta())
    first = svc.transcript(VID)
    calls_after_first = ext.calls
    second = svc.transcript(f"https://youtu.be/{VID}")
    assert not first.cached and second.cached
    assert ext.calls == calls_after_first  # 두 번째는 YouTube 요청 없음
    assert second.transcript == first.transcript
    third = svc.transcript(VID, force_refresh=True)
    assert not third.cached and ext.calls > calls_after_first


def test_parse_json3_skips_newline_events() -> None:
    data = {"events": [
        {"tStartMs": 0, "dDurationMs": 1500, "segs": [{"utf8": "hello"}, {"utf8": " world"}]},
        {"tStartMs": 1500, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 2000},
        {"tStartMs": 2500, "dDurationMs": 1000, "segs": [{"utf8": "again"}]},
    ]}
    assert parse_json3(data) == [Segment(0.0, 1.5, "hello world"), Segment(2.5, 1.0, "again")]


def test_ytdlp_tracks_exclude_translations_and_prefer_orig() -> None:
    info = {
        "subtitles": {"ko": [{"ext": "json3", "url": "u-ko", "name": "Korean"}], "live_chat": [{"ext": "json", "url": "x"}]},
        "automatic_captions": {
            "en": [{"ext": "json3", "url": "u-en", "name": "English"}],
            "en-orig": [{"ext": "json3", "url": "u-en-orig", "name": "English (Original)"}],
            "fr": [{"ext": "json3", "url": "u-fr&tlang=fr", "name": "French"}],
        },
    }
    pairs = _tracks_with_urls(info)
    assert [(t.language, t.is_generated, u) for t, u in pairs] == [("ko", False, "u-ko"), ("en", True, "u-en-orig")]


def test_ytdlp_no_tracks_is_no_transcript() -> None:
    with pytest.raises(NoTranscriptError):
        _tracks_with_urls({"subtitles": {}, "automatic_captions": {}})
