"""자막 트랙 선택 규칙 (CLAUDE.md 5.3)."""
from __future__ import annotations

from app.errors import LanguageNotAvailableError, NoTranscriptError
from app.models import TrackInfo


def _base(lang: str) -> str:
    return lang.split("-")[0].lower()


def _matches(track: TrackInfo, lang: str) -> bool:
    return track.language.lower() == lang.lower() or _base(track.language) == _base(lang)


def original_language(tracks: list[TrackInfo]) -> str | None:
    """영상 원어 추정: 자동 생성 트랙은 원어로만 만들어진다. 없으면 첫 트랙."""
    generated = [t for t in tracks if t.is_generated]
    if generated:
        return generated[0].language
    return tracks[0].language if tracks else None


def select_track(
    tracks: list[TrackInfo],
    priority: list[str],
    language: str | None = None,
    is_generated: bool | None = None,
) -> TrackInfo:
    if not tracks:
        raise NoTranscriptError()
    if language:
        return _select_requested(tracks, language, is_generated)

    original = original_language(tracks)
    order = [*priority, *([original] if original else [])]
    for want_generated in (False, True):
        pool = [t for t in tracks if t.is_generated == want_generated]
        for lang in order:
            exact = [t for t in pool if t.language.lower() == lang.lower()]
            loose = [t for t in pool if _matches(t, lang)]
            if exact or loose:
                return (exact or loose)[0]
    return tracks[0]


def _select_requested(tracks: list[TrackInfo], language: str, is_generated: bool | None) -> TrackInfo:
    candidates = [t for t in tracks if t.language.lower() == language.lower()] or [
        t for t in tracks if _matches(t, language)
    ]
    if is_generated is not None:
        candidates = [t for t in candidates if t.is_generated == is_generated]
    if not candidates:
        available = sorted({t.language for t in tracks})
        raise LanguageNotAvailableError(language, available)
    candidates.sort(key=lambda t: t.is_generated)  # 수동 우선
    return candidates[0]
