"""Gemini: Antigravity CLI(agy)를 구글 계정으로 실행한다.

개인 계정용 Gemini CLI는 2026년 6월에 끝났고 agy가 그 후속이다.
agy에는 도구를 끄는 옵션이 없어서 이번 실행에만 쓰는 설정으로 모든 동작을 거부한다.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from app import config
from app.errors import NotesFailedError
from app.writers.base import CliWriter, OnText, Reply, json_lines

_ACTIONS = ("command", "unsandboxed", "read_file", "write_file", "read_url", "execute_url", "download_url", "mcp")
_SETTINGS = {
    "permissions": {"allow": [], "ask": [], "deny": [f"{a}(*)" for a in _ACTIONS]},
    "allowNonWorkspaceAccess": False,
    "useG1Credits": False,  # 한도를 넘어도 유료 크레딧을 쓰지 않는다
}


class GeminiWriter(CliWriter):
    key, label, binary = "gemini", "Gemini", "agy"
    login_command = "agy"

    def check_login(self, binary: str) -> tuple[bool, str]:
        limits = parse_usage(self._ask(binary, "usage"))
        if not limits:
            return False, "로그인되어 있지 않습니다."
        self.limits = limits
        return True, "Google 계정"

    def command(self, binary: str, system: str, scratch: Path) -> list[str]:
        return [
            binary, "--input-format", "stream-json", "--output-format", "stream-json", "--sandbox",
            "--disable-slash-commands", "--print-timeout", f"{config.NOTES_TIMEOUT_SEC}s",
            "--settings", json.dumps(_SETTINGS), "--model", config.NOTES_GEMINI_MODEL, "-p=",
        ]

    def stdin(self, system: str, prompt: str) -> str:
        # 시스템 지시를 따로 줄 수 없어 앞에 붙인다
        content = f"{system}\n- 도구를 쓰지 말고, 파일을 만들지 말고, 노트 전문을 바로 답으로 쓴다.\n\n{prompt}"
        return json.dumps({"event": "user", "message": {"content": content}}, ensure_ascii=False) + "\n"

    def read(self, lines: Iterable[str], on_text: OnText) -> Reply:
        partial, step = "", None
        result: dict[str, Any] | None = None
        for event in json_lines(lines):
            if event.get("event") == "step_update":
                update = event.get("step_update") or {}
                if update.get("step_type") == "agent_response" and update.get("text_delta"):
                    if update.get("step_index") != step:
                        partial, step = "", update.get("step_index")
                    partial += update["text_delta"]
                    on_text(partial)
            elif event.get("event") == "result":
                result = event.get("result") or {}
        if result is None:
            raise NotesFailedError(detail="결과 없이 끝났습니다.")
        if result.get("status") != "SUCCESS":
            raise self.error(str(result.get("error") or result.get("status") or ""))
        text = (result.get("response") or "").strip()
        if not text:
            raise NotesFailedError(detail="빈 응답")
        usage = result.get("usage") or {}
        return Reply(
            text, config.NOTES_GEMINI_MODEL, usage.get("input_tokens") or 0, usage.get("output_tokens") or 0,
            cached_tokens=usage.get("cache_read_tokens") or 0,
        )


def parse_usage(text: str) -> dict[str, Any] | None:
    """'Gemini Models<TAB>Five Hour Limit Remaining<TAB>94%<TAB>2026-12-13T16:19:37Z' 형식의 표."""
    names = {"five hour": "five_hour", "weekly": "seven_day"}
    limits: dict[str, Any] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < 4 or cells[0] != "Gemini Models" or not cells[2].endswith("%"):
            continue
        name = next((v for k, v in names.items() if cells[1].lower().startswith(k)), None)
        if name:
            resets = datetime.fromisoformat(cells[3].replace("Z", "+00:00")).timestamp()
            limits[name] = {"used": round(1 - float(cells[2][:-1]) / 100, 2), "resets_at": resets}
    return limits or None
