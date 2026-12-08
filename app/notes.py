"""노트 만들기 (v3): 스크립트 전체를 Claude에게 주고 학습 노트(Markdown)를 받는다.

Claude를 부르는 일은 app/claude_code.py가 맡는다 (구독 로그인, API 키 없음).
노트 종류별 지시문은 NOTE_KINDS에 있다.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from app.claude_code import ClaudeCode, Reply
from app.errors import AppError
from app.models import Transcript

log = logging.getLogger("yt_insight.notes")

_FORMAT_RULES = """
출력 규칙:
- Markdown만 출력한다. 앞뒤 인사말이나 설명은 쓰지 않는다.
- 쓸 수 있는 문법: 제목(#, ##, ###), 글머리 목록(-), 번호 목록(1.), 굵게(**), 인용(>), 인라인 코드(`).
  표, 링크, 이미지, 코드 블록은 쓰지 않는다.
- 시각은 스크립트에 붙은 [mm:ss] 또는 [h:mm:ss] 표기를 그대로 옮겨 쓴다. 없는 시각을 만들지 않는다.
- 스크립트에 없는 내용을 지어내지 않는다. 설명을 보탤 때는 일반 상식 수준에 그친다.
- 스크립트는 자동 생성 자막이나 음성 인식 결과일 수 있다. 명백한 오인식은 문맥에 맞게 고쳐 쓰고,
  확신이 없으면 뒤에 (?)를 붙인다.
""".strip()

NOTE_KINDS: dict[str, dict[str, str]] = {
    "lecture": {
        "label": "강의 요점 정리",
        "system": f"""당신은 강의 영상의 스크립트를 읽고 한국어 학습 노트를 만드는 조교입니다.
나중에 영상을 다시 보지 않고 노트만 읽어도 강의 흐름과 핵심을 복습할 수 있어야 합니다.

노트 구성 (이 순서와 제목을 지킨다):
# (강의 내용을 드러내는 노트 제목)
> (이 강의가 답하는 질문 또는 한 줄 요약)
## 핵심 요약
- 강의 전체에서 가장 중요한 내용 3~5개
## 내용 정리
- 강의 흐름대로 소주제를 ### 제목으로 나누고, 각 제목 끝에 그 부분이 시작되는 [mm:ss]를 붙인다.
- 소주제마다 요점을 글머리 목록으로 쓴다. 예시, 수치, 근거는 살린다.
## 핵심 개념
- **용어**: 강의에서 설명한 뜻 (여러 개)
## 복습 질문
1. 노트를 덮고 답해 볼 질문 3~5개

{_FORMAT_RULES}""",
    },
    "english": {
        "label": "영어 회화 표현 정리",
        "system": f"""당신은 영어 회화 강의 영상의 스크립트를 읽고 한국인 학습자용 표현 노트를 만드는 영어 선생님입니다.
강의는 한국어 설명과 영어 예문이 섞여 있거나, 전부 영어일 수 있습니다.
설명은 한국어로, 표현과 예문은 영어 원문 그대로 씁니다.

노트 구성 (이 순서와 제목을 지킨다):
# (이 강의에서 배우는 주제를 드러내는 노트 제목)
> (이 강의를 마치면 할 수 있게 되는 것 한 줄)
## 핵심 표현
- 강의에서 가르친 표현마다 아래 형식을 반복한다. 강의에서 다룬 표현은 빠짐없이 담는다.
### (영어 표현) [mm:ss]
- 뜻: (한국어 뜻)
- 쓰임: (언제, 누구에게, 어떤 뉘앙스로 쓰는지)
- 예문: (영어 예문) — (한국어 번역). 강의 속 예문을 우선 쓰고, 없으면 자연스러운 예문을 만든다.
## 문법·패턴
- 강의에서 짚은 문장 패턴이나 문법 포인트 (다루지 않았으면 이 절을 뺀다)
## 발음·뉘앙스 팁
- 강의에서 언급한 발음, 억양, 비슷한 표현과의 차이 (다루지 않았으면 이 절을 뺀다)
## 따라 말하기
1. (영어 문장) — (한국어 뜻)  ← 소리 내어 연습할 문장 5~10개
## 복습 퀴즈
1. (한국어 상황이나 뜻) → 정답: **(영어 표현)**  ← 5개 안팎

{_FORMAT_RULES}""",
    },
}


@dataclass(frozen=True)
class Note:
    video_id: str
    language: str
    is_generated: bool
    kind: str
    markdown: str
    model: str
    input_tokens: int
    output_tokens: int
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Note":
        return cls(**{k: data[k] for k in cls.__dataclass_fields__})


def kind_label(kind: str) -> str:
    return NOTE_KINDS[kind]["label"]


def _clock(sec: float) -> str:
    t = int(sec)
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def transcript_for_prompt(t: Transcript) -> str:
    """시각이 붙은 문단으로 스크립트를 펼친다. 자르지 않는다 (1M 컨텍스트 안에 충분히 들어간다)."""
    source = (
        "음성 인식" if t.extractor == "whisper" else "자동 생성 자막" if t.is_generated else "수동 자막"
    )
    lines = [
        f"제목: {t.title or t.video_id}",
        f"채널: {t.channel or '알 수 없음'}",
        f"길이: {_clock(t.duration_sec)}",
        f"스크립트 언어: {t.language} ({source})",
        "",
        "<transcript>",
        *(f"[{_clock(p.start)}] {p.text}" for p in t.paragraphs),
        "</transcript>",
    ]
    return "\n".join(lines)


OnText = Callable[[str], None]


class Writer(Protocol):
    """글 쓰는 쪽 (ClaudeCode). 테스트에서는 가짜로 바꾼다."""

    limits: dict[str, Any] | None

    def is_available(self) -> tuple[bool, str]: ...

    def run(self, system: str, prompt: str, on_text: OnText) -> Reply: ...


class NoteWriter:
    def __init__(self, claude: Writer | None = None) -> None:
        self.claude: Writer = claude or ClaudeCode()

    def is_available(self) -> tuple[bool, str]:
        return self.claude.is_available()

    def write(self, transcript: Transcript, kind: str, on_text: OnText) -> Note:
        if kind not in NOTE_KINDS:
            raise AppError(f"알 수 없는 노트 종류입니다: {kind}")
        reply = self.claude.run(NOTE_KINDS[kind]["system"], transcript_for_prompt(transcript), on_text)
        markdown = reply.text
        if reply.truncated:
            markdown += "\n\n> (노트가 길이 한도에 닿아 여기서 끊겼습니다.)"
        log.info(
            "notes %s kind=%s model=%s in=%s out=%s",
            transcript.video_id, kind, reply.model, reply.input_tokens, reply.output_tokens,
        )
        return Note(
            video_id=transcript.video_id,
            language=transcript.language,
            is_generated=transcript.is_generated,
            kind=kind,
            markdown=markdown,
            model=reply.model,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
