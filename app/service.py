"""유스케이스: URL → 트랙 목록 / 자막. 캐시·체인·후처리를 묶는다."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from app import config
from app.cache import Cache
from app.extractors.chain import ExtractorChain
from app.models import TrackInfo, Transcript, VideoMeta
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


class TranscriptService:
    def __init__(self, cache: Cache, chain: ExtractorChain, meta_fallback: Callable[[str], VideoMeta]) -> None:
        self.cache = cache
        self.chain = chain
        self.meta_fallback = meta_fallback
        # 동시 요청은 하나만 처리한다 (집 IP 보호)
        self._lock = threading.Lock()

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
