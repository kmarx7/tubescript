"""후처리: 텍스트 정리, 효과음 태그 제거, 자막 조각 → 문단 병합."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

from app import config
from app.models import Paragraph, RawTranscript, Segment, Transcript, VideoMeta

_WS_RE = re.compile(r"\s+")
# [음악] [Music] [박수] [♪♪♪] (웃음) (applause) 같은 대괄호/소괄호 효과음 태그
_TAG_RE = re.compile(r"\[[^\[\]]{0,40}\]|\((?:웃음|박수|음악|music|applause|laughter|laughs)\)", re.I)
_ONLY_SYMBOLS_RE = re.compile(r"^[\s♪♫\-–—.,!?·…]*$")
_SENTENCE_END_RE = re.compile(r"[.?!。？！…]['\"”’)\]]?$")


def clean_text(text: str) -> str:
    """HTML 엔티티 해제, 줄바꿈·중복 공백 정리."""
    return _WS_RE.sub(" ", html.unescape(text or "")).strip()


def remove_sound_tags(text: str) -> str:
    stripped = _WS_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()
    return "" if _ONLY_SYMBOLS_RE.match(stripped) else stripped


def clean_segments(segments: list[Segment]) -> list[Segment]:
    """원본 세그먼트 보존용 정리: 엔티티·공백만 정리하고 빈 조각은 버린다."""
    cleaned = (Segment(s.start, s.duration, clean_text(s.text)) for s in segments)
    return [s for s in cleaned if s.text]


def merge_paragraphs(
    segments: list[Segment],
    *,
    remove_tags: bool,
    max_chars: int,
    gap_sec: float,
) -> list[Paragraph]:
    """자막 조각을 문단으로 병합한다.

    - 앞 조각과의 간격이 gap_sec 이상이면 새 문단
    - 문단 길이가 max_chars/2 이상이고 문장이 끝나면 문단 종료
    - 문장부호가 없어도 max_chars를 넘으면 강제로 문단 종료
    """
    paragraphs: list[Paragraph] = []
    buf: list[str] = []
    start = end = 0.0

    def flush() -> None:
        if buf:
            paragraphs.append(Paragraph(round(start, 3), round(end, 3), " ".join(buf)))
            buf.clear()

    for s in segments:
        text = clean_text(s.text)
        if remove_tags:
            text = remove_sound_tags(text)
        if not text:
            continue
        if buf and s.start - end >= gap_sec:
            flush()
        if not buf:
            start = s.start
        buf.append(text)
        end = s.start + s.duration
        length = sum(len(t) + 1 for t in buf)
        if (length >= max_chars // 2 and _SENTENCE_END_RE.search(text)) or length >= max_chars:
            flush()
    flush()
    return paragraphs


def build_transcript(
    raw: RawTranscript,
    meta: VideoMeta,
    *,
    fetched_at: str | None = None,
    remove_tags: bool = config.REMOVE_SOUND_TAGS,
) -> Transcript:
    segments = clean_segments(raw.segments)
    paragraphs = merge_paragraphs(
        segments,
        remove_tags=remove_tags,
        max_chars=config.PARAGRAPH_MAX_CHARS,
        gap_sec=config.PARAGRAPH_GAP_SEC,
    )
    duration = meta.duration_sec or (int(segments[-1].start + segments[-1].duration) if segments else 0)
    return Transcript(
        video_id=raw.video_id,
        url=f"https://www.youtube.com/watch?v={raw.video_id}",
        title=meta.title,
        channel=meta.channel,
        duration_sec=duration,
        language=raw.track.language,
        is_generated=raw.track.is_generated,
        extractor=raw.extractor,
        fetched_at=fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        segments=segments,
        paragraphs=paragraphs,
        full_text="\n\n".join(p.text for p in paragraphs),
    )
