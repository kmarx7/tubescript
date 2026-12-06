"""추출기 체인: 순서대로 시도하고 실패 사유를 누적한다."""
from __future__ import annotations

import logging
from typing import Callable, TypeVar

from app.errors import AppError, AllExtractorsFailed, Attempt, ExtractorUnavailableError
from app.extractors.base import Extractor
from app.models import RawTranscript, TrackInfo

log = logging.getLogger("yt_insight.chain")
T = TypeVar("T")


class ExtractorChain:
    def __init__(self, extractors: list[Extractor], force_fail: set[str] | None = None) -> None:
        self.extractors = extractors
        self.force_fail = force_fail or set()

    def list_tracks(self, video_id: str) -> tuple[list[TrackInfo], Extractor]:
        return self._run(video_id, "list_tracks", lambda e: e.list_tracks(video_id))

    def fetch(self, video_id: str, track: TrackInfo) -> RawTranscript:
        raw, _ = self._run(video_id, "fetch", lambda e: e.fetch(video_id, track))
        return raw

    def _run(self, video_id: str, op: str, call: Callable[[Extractor], T]) -> tuple[T, Extractor]:
        attempts: list[Attempt] = []
        for extractor in self.extractors:
            try:
                if extractor.name in self.force_fail:
                    raise ExtractorUnavailableError(detail="설정(YTI_FORCE_FAIL)으로 강제 실패")
                result = call(extractor)
                log.info("%s %s ok via %s", op, video_id, extractor.name)
                return result, extractor
            except AppError as err:
                log.warning("%s %s failed via %s: %s %s", op, video_id, extractor.name, err.code, err.detail)
                if not err.pass_to_next:
                    raise  # 자막 꺼짐·영상 없음 등: 다른 추출기도 결과가 같다
                attempts.append(Attempt(extractor.name, err.code, err.detail))
            except Exception as exc:  # noqa: BLE001 - 알 수 없는 예외는 다음 추출기로
                log.exception("%s %s unexpected error via %s", op, video_id, extractor.name)
                attempts.append(Attempt(extractor.name, "unknown", f"{type(exc).__name__}: {exc}"))
        raise AllExtractorsFailed(attempts)
