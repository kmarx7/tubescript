"""유스케이스: URL → 트랙 목록 / 자막. 캐시·체인·후처리를 묶는다."""
from __future__ import annotations

import logging
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from app import config
from app.cache import Cache
from app.extractors.chain import ExtractorChain
from app.jobs import JobReporter
from app.models import RawTranscript, Segment, TrackInfo, Transcript, VideoMeta
from app.postprocess import build_transcript
from app.track_select import select_track
from app.url_parser import parse_video_id

log = logging.getLogger("yt_insight.service")


@dataclass(frozen=True)
class TrackListing:
    video_id: str
    meta: VideoMeta
    tracks: list[TrackInfo]
    default: TrackInfo
    cached: bool


@dataclass(frozen=True)
class TranscriptResult:
    transcript: Transcript
    tracks: list[TrackInfo]
    cached: bool


class Transcriber(Protocol):
    """음성 인식기 (extractors/whisper.py). 테스트에서는 가짜로 바꾼다."""

    name: str

    def ensure_available(self) -> None: ...

    def download_audio(
        self, video_id: str, dest_dir: Path, on_progress: Callable[[float], None]
    ) -> tuple[Path, VideoMeta]: ...

    def recognize(
        self, audio_path: Path, on_progress: Callable[[float], None], language: str | None = None
    ) -> tuple[TrackInfo, list[Segment]]: ...


ASR_EXTRACTOR = "whisper"


class TranscriptService:
    def __init__(
        self,
        cache: Cache,
        chain: ExtractorChain,
        meta_fallback: Callable[[str], VideoMeta],
        transcriber: Transcriber | None = None,
    ) -> None:
        self.cache = cache
        self.chain = chain
        self.meta_fallback = meta_fallback
        self.transcriber = transcriber
        # 동시 요청은 하나만 처리한다 (집 IP 보호)
        self._lock = threading.Lock()

    @property
    def youtube_lock(self) -> threading.Lock:
        """재생목록 조회처럼 이 서비스 밖에서 YouTube에 요청할 때도 같은 lock을 쓴다."""
        return self._lock

    def tracks(self, url: str, force_refresh: bool = False) -> TrackListing:
        video_id = parse_video_id(url)
        with self._lock:
            tracks, meta, cached = self._tracks(video_id, force_refresh)
        default = select_track(tracks, config.LANGUAGE_PRIORITY)
        return TrackListing(video_id, meta, tracks, default, cached)

    def transcript(
        self,
        url: str,
        language: str | None = None,
        is_generated: bool | None = None,
        force_refresh: bool = False,
    ) -> TranscriptResult:
        video_id = parse_video_id(url)
        started = time.monotonic()
        asr = self._cached_asr(video_id, language, force_refresh)
        if asr:
            return asr
        with self._lock:
            tracks, meta, _ = self._tracks(video_id, force_refresh)
            track = select_track(tracks, config.LANGUAGE_PRIORITY, language, is_generated)
            hit = None if force_refresh else self.cache.get(video_id, track.language, track.is_generated)
            if hit:
                log.info("transcript %s %s cache hit", video_id, track.language)
                return TranscriptResult(hit, tracks, cached=True)
            raw = self.chain.fetch(video_id, track)
            result = build_transcript(raw, meta)
            self.cache.put(result)
        log.info(
            "transcript %s lang=%s gen=%s extractor=%s ok %.2fs",
            video_id, track.language, track.is_generated, raw.extractor, time.monotonic() - started,
        )
        return TranscriptResult(result, tracks, cached=False)

    def _cached_asr(self, video_id: str, language: str | None, force_refresh: bool) -> TranscriptResult | None:
        """음성 인식 결과가 있는 영상은 자막이 없던 영상이다. YouTube에 다시 묻지 않는다."""
        if force_refresh:
            return None
        hit = self.cache.latest_by_extractor(video_id, ASR_EXTRACTOR)
        if hit is None or (language and hit.language != language):
            return None
        log.info("transcript %s asr cache hit", video_id)
        return TranscriptResult(hit, [asr_track(hit)], cached=True)

    # ── 음성 인식 (v2) ──────────────────────────────────────

    def check_transcribable(self, url: str) -> str:
        """작업을 만들기 전에 주소와 음성 인식 가능 여부를 바로 확인한다."""
        video_id = parse_video_id(url)
        if self.transcriber is None:
            from app.errors import WhisperUnavailableError

            raise WhisperUnavailableError(detail="음성 인식기가 설정되지 않았습니다.")
        self.transcriber.ensure_available()
        return video_id

    def transcribe(self, video_id: str, language: str | None, reporter: JobReporter) -> dict:
        """백그라운드 작업 본문: 음성 받기 → 받아 적기 → 후처리 → 캐시."""
        assert self.transcriber is not None
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="yti-audio-") as tmp:
            reporter.stage("downloading")
            # YouTube 요청 구간만 전역 lock을 잡는다. 받아 적는 동안에는 자막 요청을 막지 않는다.
            with self._lock:
                audio, meta = self.transcriber.download_audio(video_id, Path(tmp), reporter.progress)
            reporter.stage("transcribing")
            track, segments = self.transcriber.recognize(audio, reporter.progress, language)
        if not (meta.title and meta.channel):
            fallback = self.meta_fallback(video_id)
            meta = VideoMeta(meta.title or fallback.title, meta.channel or fallback.channel, meta.duration_sec)
        raw = RawTranscript(video_id, track, segments, self.transcriber.name, meta)
        result = build_transcript(raw, meta)
        self.cache.put(result)
        log.info(
            "transcribe %s lang=%s segments=%d ok %.1fs",
            video_id, track.language, len(segments), time.monotonic() - started,
        )
        return {"transcript": result.to_dict(), "tracks": [asr_track(result).to_dict()], "cached": False}

    def _tracks(self, video_id: str, force_refresh: bool) -> tuple[list[TrackInfo], VideoMeta, bool]:
        if not force_refresh:
            hit = self.cache.get_tracks(video_id)
            if hit:
                return hit[0], hit[1], True
        tracks, extractor = self.chain.list_tracks(video_id)
        meta = extractor.meta(video_id) or VideoMeta()
        if not (meta.title and meta.channel):
            fallback = self.meta_fallback(video_id)
            meta = VideoMeta(
                title=meta.title or fallback.title,
                channel=meta.channel or fallback.channel,
                duration_sec=meta.duration_sec,
            )
        self.cache.put_tracks(video_id, tracks, meta)
        return tracks, meta, False


def asr_track(t: Transcript) -> TrackInfo:
    """음성 인식 결과를 트랙 선택 상자에 보여 줄 형태로."""
    return TrackInfo(t.language, f"{t.language} (음성 인식)", True)
