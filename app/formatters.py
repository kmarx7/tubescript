"""Transcript → TXT / Markdown / SRT / JSON."""
from __future__ import annotations

import json
from typing import Callable

from app.models import Transcript

FORMATS: dict[str, tuple[str, str]] = {
    # format: (확장자, MIME)
    "txt": ("txt", "text/plain; charset=utf-8"),
    "md": ("md", "text/markdown; charset=utf-8"),
    "srt": ("srt", "application/x-subrip; charset=utf-8"),
    "json": ("json", "application/json; charset=utf-8"),
}


def clock(seconds: float) -> str:
    """[mm:ss] 또는 [h:mm:ss] 표시용."""
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def srt_time(seconds: float) -> str:
    ms_total = int(round(max(seconds, 0) * 1000))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_txt(t: Transcript) -> str:
    return t.full_text + "\n"


def to_md(t: Transcript) -> str:
    kind = "음성 인식" if t.extractor == "whisper" else "자동 생성" if t.is_generated else "수동"
    lines = [
        f"# {t.title or t.video_id}",
        "",
        f"- 채널: {t.channel or '알 수 없음'}",
        f"- URL: {t.url}",
        f"- 길이: {clock(t.duration_sec)}",
        f"- 자막: {t.language} ({kind})",
        f"- 가져온 시각: {t.fetched_at}",
        "",
    ]
    for p in t.paragraphs:
        lines += [f"**[{clock(p.start)}]** {p.text}", ""]
    return "\n".join(lines)


def to_srt(t: Transcript) -> str:
    blocks = []
    for i, s in enumerate(t.segments, start=1):
        blocks.append(f"{i}\n{srt_time(s.start)} --> {srt_time(s.start + s.duration)}\n{s.text}\n")
    return "\n".join(blocks)


def to_json(t: Transcript) -> str:
    return json.dumps(t.to_dict(), ensure_ascii=False, indent=2)


_RENDERERS: dict[str, Callable[[Transcript], str]] = {
    "txt": to_txt,
    "md": to_md,
    "srt": to_srt,
    "json": to_json,
}


def render(t: Transcript, fmt: str) -> str:
    if fmt not in _RENDERERS:
        raise ValueError(f"지원하지 않는 형식: {fmt}")
    return _RENDERERS[fmt](t)


def filename(t: Transcript, fmt: str) -> str:
    kind = "auto" if t.is_generated else "manual"
    return f"{t.video_id}_{t.language}_{kind}.{FORMATS[fmt][0]}"
