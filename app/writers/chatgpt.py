"""ChatGPT: Codex CLI(codex exec)를 ChatGPT 구독으로 실행한다.

Codex는 글을 조금씩 내보내지 않고 다 쓴 뒤 한 번에 준다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from app import config
from app.errors import NotesFailedError
from app.writers.base import CliWriter, OnText, Reply, json_lines

# 글쓰기에 필요 없는 기능을 끈다 (파일·명령·브라우저·앱 접근, 불필요한 입력 토큰)
_DISABLED = (
    "shell_tool", "unified_exec", "code_mode_host", "apps", "browser_use", "browser_use_external", "computer_use",
    "plugins", "hooks", "multi_agent", "image_generation", "view_image", "goals", "sleep_tool", "tool_suggest",
)


class ChatGPTWriter(CliWriter):
    key, label, binary = "chatgpt", "ChatGPT", "codex"
    login_command = "codex login"

    def check_login(self, binary: str) -> tuple[bool, str]:
        status = self._ask(binary, "login", "status")
        if "using chatgpt" in status.lower():
            return True, "ChatGPT 계정"
        if "logged in" in status.lower() and "not logged in" not in status.lower():
            return False, "구독 계정이 아닌 방식으로 로그인되어 있습니다."
        return False, "로그인되어 있지 않습니다."

    def command(self, binary: str, system: str, scratch: Path) -> list[str]:
        instructions = scratch / "instructions.md"
        instructions.write_text(system, encoding="utf-8")
        settings = {
            "approval_policy": "never",
            "web_search": "disabled",
            "model_reasoning_effort": config.NOTES_EFFORT,
            "model_instructions_file": str(instructions),
        }
        return [
            binary, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--sandbox", "read-only", "--model", config.NOTES_CHATGPT_MODEL,
            *(arg for k, v in settings.items() for arg in ("-c", f"{k}={json.dumps(v)}")),
            *(arg for name in _DISABLED for arg in ("--disable", name)),
            "-",
        ]

    def read(self, lines: Iterable[str], on_text: OnText) -> Reply:
        text, failure = "", ""
        usage: dict[str, Any] | None = None
        for event in json_lines(lines):
            kind, item = event.get("type"), event.get("item") or {}
            if kind == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text") or ""  # 마지막 메시지가 최종 글이다
                on_text(text)
            elif kind == "turn.completed":
                usage = event.get("usage") or {}
            elif kind == "turn.failed":
                failure = str((event.get("error") or {}).get("message") or "실패")
            elif kind == "error":
                failure = failure or str(event.get("message") or "")
        if usage is None:  # 재시도 끝에 성공하면 중간 error는 무시한다
            raise self.error(failure) if failure else NotesFailedError(detail="결과 없이 끝났습니다.")
        if not text.strip():
            raise NotesFailedError(detail="빈 응답")
        return Reply(
            text.strip(), config.NOTES_CHATGPT_MODEL, usage.get("input_tokens") or 0, usage.get("output_tokens") or 0,
            cached_tokens=usage.get("cached_input_tokens") or 0,
        )
