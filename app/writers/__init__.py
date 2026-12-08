"""노트를 쓰는 AI 세 가지. 각 회사의 공식 명령줄 도구를 사용자 본인의 구독 로그인으로 실행한다."""
from __future__ import annotations

from app.writers.base import CliWriter, Reply
from app.writers.chatgpt import ChatGPTWriter
from app.writers.claude import ClaudeWriter
from app.writers.gemini import GeminiWriter


def build_writers() -> dict[str, CliWriter]:
    return {w.key: w for w in (ClaudeWriter(), ChatGPTWriter(), GeminiWriter())}


__all__ = ["CliWriter", "Reply", "build_writers", "ClaudeWriter", "ChatGPTWriter", "GeminiWriter"]
