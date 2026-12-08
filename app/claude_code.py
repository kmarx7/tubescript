"""이 Mac에 로그인된 Claude Code로 글을 쓴다 (claude -p).

사용자 본인의 Claude 구독으로 처리하고 API 키는 쓰지 않는다.
- API 키 환경 변수를 빼고 실행하며, 구독 로그인이 아니면 실행하지 않는다 (뜻밖의 API 요금 방지).
- 스크립트는 남이 쓴 글이므로 도구·설정·플러그인을 모두 끄고 빈 폴더에서 실행한다.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from app import config
from app.errors import NotesAuthError, NotesFailedError, NotesLimitError, NotesRefusedError

log = logging.getLogger("yt_insight.claude")

_STATUS_TTL_SEC = 60


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    truncated: bool = False


def find_claude() -> str | None:
    """바탕화면 아이콘으로 켠 서버의 PATH에는 ~/.local/bin이 없어서 직접 찾는다."""
    path = os.pathsep.join([os.environ.get("PATH", ""), str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which("claude", path=path)


def clean_env() -> dict[str, str]:
    """구독 로그인보다 먼저 쓰이는 인증 변수(ANTHROPIC_*, CLAUDE_CODE_*)를 모두 뺀다."""
    return {
        k: v for k, v in os.environ.items()
        if k == "CLAUDE_CONFIG_DIR" or not k.startswith(("ANTHROPIC_", "CLAUDE"))
    }


class ClaudeCode:
    def __init__(self, model: str = config.NOTES_MODEL, effort: str = config.NOTES_EFFORT) -> None:
        self.model = model
        self.effort = effort
        self.limits: dict[str, Any] | None = None  # 마지막 실행 때 알려 준 구독 사용량
        self._status: tuple[float, tuple[bool, str]] | None = None

    def is_available(self) -> tuple[bool, str]:
        if self._status and time.monotonic() - self._status[0] < _STATUS_TTL_SEC:
            return self._status[1]
        result = self._check()
        self._status = (time.monotonic(), result)
        return result

    def _check(self) -> tuple[bool, str]:
        binary = find_claude()
        if not binary:
            return False, "Claude Code가 설치되어 있지 않습니다."
        try:
            out = subprocess.run(
                [binary, "auth", "status"], env=clean_env(), capture_output=True, text=True, timeout=20,
                cwd=tempfile.gettempdir(),
            )
            status = json.loads(out.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log.warning("claude auth status failed: %s", type(exc).__name__)
            return False, "Claude Code 로그인 상태를 확인하지 못했습니다."
        if not status.get("loggedIn"):
            return False, "Claude Code에 로그인되어 있지 않습니다."
        if status.get("authMethod") != "claude.ai":
            return False, "구독 계정이 아닌 방식으로 로그인되어 있습니다."
        return True, f"{str(status.get('subscriptionType') or '').title()} 구독".strip()

    def run(self, system: str, prompt: str, on_text: Callable[[str], None]) -> Reply:
        self._status = None  # 돈이 걸린 확인이라 저장된 상태를 믿지 않는다
        ok, reason = self.is_available()
        binary = find_claude()
        if not ok or not binary:
            raise NotesAuthError(detail=reason)
        cmd = [
            binary, "-p", "--safe-mode", "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
            "--no-session-persistence", "--model", self.model, "--effort", self.effort,
            "--system-prompt", system,
            "--output-format", "stream-json", "--include-partial-messages", "--verbose",
        ]
        with tempfile.TemporaryDirectory(prefix="yti-note-") as cwd, tempfile.TemporaryFile("w+") as stderr:
            proc = subprocess.Popen(
                cmd, cwd=cwd, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                text=True, encoding="utf-8",
            )
            timer = threading.Timer(config.NOTES_TIMEOUT_SEC, proc.kill)
            timer.start()
            try:
                assert proc.stdin and proc.stdout
                try:
                    proc.stdin.write(prompt)
                    proc.stdin.close()
                except BrokenPipeError:
                    pass  # 시작하자마자 끝난 경우: 아래에서 출력으로 원인을 본다
                return self._read(proc.stdout, on_text)
            except NotesFailedError as err:
                proc.wait()
                stderr.seek(0)
                err.detail = f"{err.detail} (종료 코드 {proc.returncode}) {stderr.read()[-500:]}".strip()
                raise
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                if proc.stdout:
                    proc.stdout.close()

    def _read(self, lines: Iterable[str], on_text: Callable[[str], None]) -> Reply:
        """stream-json을 읽는다. 쓰는 중인 글은 on_text로, 최종 글은 완성된 메시지에서 모은다."""
        partial, final = "", ""
        model = self.model
        rejected: dict[str, Any] | None = None
        result: dict[str, Any] | None = None
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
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
            raise NotesFailedError(detail="Claude Code가 결과 없이 끝났습니다.")
        if result.get("stop_reason") == "refusal":
            raise NotesRefusedError()
        if result.get("is_error"):
            raise _error(str(result.get("result") or result.get("subtype") or ""), rejected)
        if not final.strip():
            raise NotesFailedError(detail="빈 응답")
        usage = result.get("usage", {})
        tokens_in = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        return Reply(
            final.strip(), model, tokens_in, usage.get("output_tokens") or 0, result.get("stop_reason") == "max_tokens"
        )


def parse_limits(info: dict[str, Any]) -> dict[str, Any] | None:
    """구독 사용량: {"five_hour": {"used": 0.33, "resets_at": 1796751600}, "seven_day": {...}}"""
    windows = info.get("unifiedWindows") or {}
    limits = {
        name: {"used": w["utilization"], "resets_at": w.get("resetsAt")}
        for name, w in windows.items()
        if name in ("five_hour", "seven_day") and isinstance(w.get("utilization"), (int, float))
    }
    return limits or None


def _error(text: str, rejected: dict[str, Any] | None) -> Exception:
    low = text.lower()
    if rejected or "usage limit" in low or "hit your" in low or "limit reached" in low:
        resets = (rejected or {}).get("resetsAt")
        when = f" {datetime.fromtimestamp(resets):%-m월 %-d일 %H:%M} 이후에 다시 시도하세요." if resets else ""
        return NotesLimitError(f"Claude 구독 사용 한도에 닿았습니다.{when or ' 한도가 풀린 뒤 다시 시도하세요.'}", detail=text)
    if "/login" in low or "authenticat" in low or "oauth" in low or "401" in low:
        return NotesAuthError(detail=text)
    return NotesFailedError(detail=text)
