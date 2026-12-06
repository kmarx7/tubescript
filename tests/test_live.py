"""실제 YouTube 호출 테스트. 실행: pytest -m live

집 IP 보호를 위해 요청 사이 2초 간격이 적용되므로 1~2분 걸린다.
"""
import re
from pathlib import Path

import pytest

from app.cache import Cache
from app.errors import NoTranscriptError
from app.extractors.chain import ExtractorChain
from app.extractors.oembed import fetch_oembed
from app.extractors.transcript_api import TranscriptApiExtractor
from app.extractors.ytdlp import YtDlpExtractor
from app.service import TranscriptService
from tests.live_videos import LIVE_VIDEOS as V

pytestmark = pytest.mark.live
HANGUL = re.compile(r"[가-힣]")


class Spy:
    """감싼 추출기의 호출 횟수를 센다."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.name = inner.name
        self.calls = 0

    def is_available(self):
        return self.inner.is_available()

    def meta(self, video_id):
        return self.inner.meta(video_id)

    def list_tracks(self, video_id):
        self.calls += 1
        return self.inner.list_tracks(video_id)

    def fetch(self, video_id, track):
        self.calls += 1
        return self.inner.fetch(video_id, track)


@pytest.fixture(scope="module")
def spies():
    return Spy(TranscriptApiExtractor()), Spy(YtDlpExtractor())


@pytest.fixture(scope="module")
def service(tmp_path_factory, spies) -> TranscriptService:
    db = tmp_path_factory.mktemp("live") / "live.db"
    return TranscriptService(Cache(db), ExtractorChain(list(spies)), fetch_oembed)


def test_1_manual_korean_selected(service: TranscriptService) -> None:
    listing = service.tracks(V["manual_ko"]["id"])
    assert listing.default.language == "ko" and listing.default.is_generated is False
    t = service.transcript(V["manual_ko"]["id"]).transcript
    assert t.language == "ko" and t.is_generated is False
    assert t.extractor == "transcript_api"
    assert len(HANGUL.findall(t.full_text)) > 200
    assert t.title  # oEmbed 보충
    assert t.paragraphs and t.segments


def test_2_auto_english_merged(service: TranscriptService) -> None:
    listing = service.tracks(V["auto_en_only"]["id"])
    assert [(x.language, x.is_generated) for x in listing.tracks] == [("en", True)]
    t = service.transcript(V["auto_en_only"]["id"]).transcript
    assert t.language == "en" and t.is_generated is True
    assert len(t.paragraphs) < len(t.segments)  # 문장 병합 동작
    assert all(len(p.text) <= 800 for p in t.paragraphs)
    assert "[Music]" not in t.full_text


def test_3_multi_language_list_and_switch(service: TranscriptService) -> None:
    vid = V["multi_language"]["id"]
    listing = service.tracks(vid)
    langs = {x.language for x in listing.tracks}
    assert len(listing.tracks) >= 20
    assert {"en", "ko", "ja", "fr"} <= langs
    first = service.transcript(vid).transcript
    assert first.language == "ko"
    switched = service.transcript(vid, language="ja").transcript
    assert switched.language == "ja"
    assert switched.full_text != first.full_text
    english = service.transcript(vid, language="en", is_generated=False).transcript
    assert english.language == "en" and "depression" in english.full_text.lower()


def test_4_shorts_url(service: TranscriptService) -> None:
    result = service.transcript(V["shorts"]["url"])
    t = result.transcript
    assert t.video_id == V["shorts"]["id"]
    assert len(t.full_text) > 50
    assert t.duration_sec <= 180


def test_5_no_captions_stops_without_fallback(service: TranscriptService, spies) -> None:
    _, ytdlp = spies
    before = ytdlp.calls
    with pytest.raises(NoTranscriptError) as exc:
        service.transcript(V["no_captions"]["id"])
    assert "자막을 제공하지 않습니다" in exc.value.message
    assert ytdlp.calls == before  # 2순위로 넘어가지 않음


def test_6_second_request_from_cache(service: TranscriptService, spies) -> None:
    before = sum(s.calls for s in spies)
    result = service.transcript(f"https://youtu.be/{V['manual_ko']['id']}?si=test")
    assert result.cached is True
    assert sum(s.calls for s in spies) == before  # YouTube 요청 없음


def test_7_fallback_to_ytdlp_when_first_fails(tmp_path: Path) -> None:
    chain = ExtractorChain([TranscriptApiExtractor(), YtDlpExtractor()], force_fail={"transcript_api"})
    svc = TranscriptService(Cache(tmp_path / "fb.db"), chain, fetch_oembed)
    t = svc.transcript(V["manual_ko"]["id"]).transcript
    assert t.extractor == "ytdlp"
    assert t.language == "ko" and t.is_generated is False
    assert t.duration_sec > 0 and t.title
    assert len(HANGUL.findall(t.full_text)) > 200


def test_8_api_end_to_end(tmp_path: Path, monkeypatch) -> None:
    """HTTP 경로: 가져오기 → 캐시 → MD 내보내기."""
    from fastapi.testclient import TestClient

    import app.main as main

    svc = TranscriptService(Cache(tmp_path / "api.db"), main.chain, fetch_oembed)
    monkeypatch.setattr(main, "service", svc)
    monkeypatch.setattr(main, "cache", svc.cache)
    client = TestClient(main.app)
    shorts = V["shorts"]
    r1 = client.post("/api/transcript", json={"url": shorts["url"]})
    assert r1.status_code == 200 and r1.json()["cached"] is False
    r2 = client.post("/api/transcript", json={"url": shorts["url"]})
    assert r2.json()["cached"] is True
    md = client.get(f"/api/export/{shorts['id']}?format=md&language=en&generated=true")
    assert md.status_code == 200 and md.text.startswith("# ")
    assert "attachment" in md.headers["content-disposition"]
    r3 = client.post("/api/transcript", json={"url": V["no_captions"]["id"]})
    assert r3.status_code == 404 and r3.json()["error"]["code"] == "no_transcript"
