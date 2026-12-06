"""추출기 인터페이스와 공통 도구."""
from __future__ import annotations

import threading
import time
from typing import Protocol, runtime_checkable

from app import config
from app.models import RawTranscript, TrackInfo, VideoMeta


@runtime_checkable
class Extractor(Protocol):
    name: str

    def is_available(self) -> tuple[bool, str]:
        """(사용 가능 여부, 버전 또는 사유)"""
        ...

    def list_tracks(self, video_id: str) -> list[TrackInfo]: ...

    def fetch(self, video_id: str, track: TrackInfo) -> RawTranscript: ...

    def meta(self, video_id: str) -> VideoMeta | None:
        """제공 가능한 메타데이터. 없으면 None."""
        ...


class Throttle:
    """YouTube로 나가는 요청 사이에 최소 간격을 둔다 (집 IP 보호)."""

    def __init__(self, interval_sec: float) -> None:
        self._interval = interval_sec
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self._interval:
                time.sleep(self._interval - elapsed)
            self._last = time.monotonic()


# 모든 추출기가 공유하는 전역 스로틀
throttle = Throttle(config.MIN_REQUEST_INTERVAL_SEC)
