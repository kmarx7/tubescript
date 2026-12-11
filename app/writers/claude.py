"""Claude: Claude Code(claude -p)를 Claude 구독으로 실행한다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from app import config
from app.errors import NotesFailedError, NotesRefusedError
from app.writers.base import CliWriter, OnText, Reply, json_lines


class ClaudeWriter(CliWriter):
    key, label, binary = "claude", "Claude", "claude"
    login_command = "claude auth login"

    def check_login(self, binary: str) -> tuple[bool, str]:
        status = json.loads(self._ask(binary, "auth", "status"))
        if not status.get("loggedIn"):
            return False, "로그인되어 있지 않습니다."
        if status.get("authMethod") != "claude.ai":
            return False, "구독 계정이 아닌 방식으로 로그인되어 있습니다."
        return True, f"{str(status.get('subscriptionType') or '').title()} 구독".strip()

    def command(self, binary: str, system: str, scratch: Path) -> list[str]:
        return [
            binary, "-p", "--safe-mode", "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
            "--no-session-persistence", "--model", config.NOTES_CLAUDE_MODEL, "--effort", config.NOTES_EFFORT,
            "--system-prompt", system,
            "--output-format", "stream-json", "--include-partial-messages", "--verbose",
        ]

    def read(self, lines: Iterable[str], on_text: OnText) -> Reply:
        """쓰는 중인 글은 on_text로, 최종 글은 완성된 메시지에서 모은다."""
        partial, final, model = "", "", config.NOTES_CLAUDE_MODEL
        rejected: dict[str, Any] | None = None
        result: dict[str, Any] | None = None
        for event in json_lines(lines):
            kind = event.get("type")
            if kind == "stream_event":
                delta = event.get("event", {}).get("delta", {})
                if delta.get("type") == "text_delta":
                    partial += delta.get("text", "")
                    on_text(partial)
            elif kind == "assistant":
                message = event.get("message", {})
                final += "".join(b.get("text", "") for b in message.get("content", []) if b.get("type") == "text")
                model = message.get("model") or model
            elif kind == "rate_limit_event":
                info = event.get("rate_limit_info", {})
                self.limits = parse_limits(info) or self.limits
                if info.get("status") == "rejected":
                    rejected = info
            elif kind == "result":
                result = event
        if result is None:
            raise NotesFailedError(detail="결과 없이 끝났습니다.")
        if result.get("stop_reason") == "refusal":
            raise NotesRefusedError()
        if result.get("is_error"):
            text = str(result.get("result") or result.get("subtype") or "")
            raise self.error(text, (rejected or {}).get("resetsAt"), limited=rejected is not None)
        if not final.strip():
            raise NotesFailedError(detail="빈 응답")
        usage = result.get("usage", {})
        tokens_in = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        return Reply(
            final.strip(), model, tokens_in, usage.get("output_tokens") or 0,
            result.get("stop_reason") == "max_tokens", usage.get("cache_read_input_tokens") or 0,
        )


def parse_limits(info: dict[str, Any]) -> dict[str, Any] | None:
    """구독 사용량: {"five_hour": {"used": 0.33, "resets_at": 1796751600}, "seven_day": {...}}"""
    limits = {
        name: {"used": w["utilization"], "resets_at": w.get("resetsAt")}
        for name, w in (info.get("unifiedWindows") or {}).items()
        if name in ("five_hour", "seven_day") and isinstance(w.get("utilization"), (int, float))
    }
    return limits or None
