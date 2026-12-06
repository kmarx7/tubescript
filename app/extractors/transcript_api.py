"""1순위 추출기: youtube-transcript-api (v1.2+ 인스턴스 API)."""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from app.errors import (
    AppError,
    BlockedError,
    ExtractorUnavailableError,
    LanguageNotAvailableError,
    NoTranscriptError,
    ParseError,
    RestrictedVideoError,
    VideoUnavailableError,
)
from app.extractors.base import throttle
from app.models import RawTranscript, Segment, TrackInfo, VideoMeta

try:
    import youtube_transcript_api as yta
    from youtube_transcript_api import YouTubeTranscriptApi
except ImportError:  # pragma: no cover - 설치 안 된 환경
    yta = None  # type: ignore[assignment]


class TranscriptApiExtractor:
    name = "transcript_api"

    def __init__(self) -> None:
        self._client = YouTubeTranscriptApi() if yta else None

    def is_available(self) -> tuple[bool, str]:
        try:
            return True, version("youtube-transcript-api")
        except PackageNotFoundError:
            return False, "youtube-transcript-api가 설치되어 있지 않습니다."

    def meta(self, video_id: str) -> VideoMeta | None:
        return None  # 이 라이브러리는 메타데이터를 제공하지 않는다

    def list_tracks(self, video_id: str) -> list[TrackInfo]:
        transcript_list = self._list(video_id)
        return [
            TrackInfo(t.language_code, t.language, t.is_generated) for t in transcript_list
        ]

    def fetch(self, video_id: str, track: TrackInfo) -> RawTranscript:
        transcript_list = self._list(video_id)
        target = next(
            (
                t
                for t in transcript_list
                if t.language_code == track.language and t.is_generated == track.is_generated
            ),
            None,
        )
        if target is None:
            available = sorted({t.language_code for t in transcript_list})
            raise LanguageNotAvailableError(track.language, available)
        throttle.wait()
        try:
            fetched = target.fetch()
        except Exception as exc:  # noqa: BLE001 - 라이브러리 예외를 내부 예외로 변환
            raise _translate(exc) from exc
        segments = [Segment(float(s.start), float(s.duration), s.text) for s in fetched]
        return RawTranscript(video_id, track, segments, self.name)

    def _list(self, video_id: str):
        if self._client is None:
            raise ExtractorUnavailableError(detail="youtube-transcript-api 미설치")
        throttle.wait()
        try:
            return self._client.list(video_id)
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc


def _translate(exc: Exception) -> AppError:
    """라이브러리 예외 → 내부 예외. 순서 중요: 하위 클래스를 먼저 검사한다."""
    detail = f"{type(exc).__name__}: {str(exc)[:500]}"
    if yta is None:
        return AppError(detail=detail)
    if isinstance(exc, (yta.TranscriptsDisabled, yta.NoTranscriptFound)):
        return NoTranscriptError(detail=detail)
    if isinstance(exc, (yta.VideoUnavailable, yta.InvalidVideoId)):
        return VideoUnavailableError(detail=detail)
    if isinstance(exc, yta.AgeRestricted):
        return RestrictedVideoError(detail=detail)
    if isinstance(exc, yta.VideoUnplayable):
        return _from_unplayable(exc, detail)
    if isinstance(exc, (yta.RequestBlocked, yta.IpBlocked, yta.PoTokenRequired)):
        return BlockedError(detail=detail)
    if isinstance(exc, yta.YouTubeRequestFailed):
        if "429" in str(exc):
            return BlockedError(detail=detail)
        return AppError(detail=detail)
    if isinstance(exc, yta.YouTubeDataUnparsable):
        return ParseError(detail=detail)
    return AppError(detail=detail)


def _from_unplayable(exc: Exception, detail: str) -> AppError:
    reason = (getattr(exc, "reason", "") or "").lower()
    if any(k in reason for k in ("member", "sign in", "age", "로그인", "회원")):
        return RestrictedVideoError(detail=detail)
    if any(k in reason for k in ("private", "unavailable", "removed", "비공개", "삭제")):
        return VideoUnavailableError(detail=detail)
    return AppError(detail=detail)
