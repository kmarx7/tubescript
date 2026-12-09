"""명령줄 AI 도구를 부르는 공통 틀.

- API 키 환경 변수를 모두 빼고 실행하며, 구독 로그인이 아니면 실행하지 않는다 (뜻밖의 API 요금 방지).
- 스크립트는 남이 쓴 글이므로 도구를 끄거나 모두 거부하고, 빈 임시 폴더에서 실행한다.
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
from typing import Any, Callable, Iterable, Iterator

from app import config
from app.errors import AppError, NotesAuthError, NotesFailedError, NotesLimitError

log = logging.getLogger("yt_insight.writers")

OnText = Callable[[str], None]

# 바탕화면 아이콘으로 켠 서버의 PATH에는 없는 설치 위치
_BIN_DIRS = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
# 구독 로그인보다 먼저 쓰일 수 있는 인증·공급자 설정
_STRIP_PREFIXES = ("ANTHROPIC_", "CLAUDE", "OPENAI_", "CODEX_", "GEMINI_", "GOOGLE_", "AGY_")
_KEEP = {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
# 로그인 확인 결과를 기억하는 시간. 실패는 짧게 (로그인하고 돌아오면 바로 보이게)
_OK_TTL_SEC, _FAIL_TTL_SEC = 300, 10


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    truncated: bool = False
    cached_tokens: int = 0  # 입력 중 AI 회사의 프롬프트 캐시에서 다시 읽은 양


def clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _KEEP or not k.startswith(_STRIP_PREFIXES)}
    env["PATH"] = os.pathsep.join([env.get("PATH", ""), *_BIN_DIRS])
    return env


def json_lines(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


class CliWriter:
    key = ""      # 저장·API에서 쓰는 이름
    label = ""    # 화면에 보이는 이름
    binary = ""
    login_command = ""

    def __init__(self) -> None:
        self.limits: dict[str, Any] | None = None  # 마지막으로 알게 된 구독 사용량
        self._status: tuple[float, tuple[bool, str]] | None = None
        self._status_lock = threading.Lock()

    # ── 도구마다 다른 부분 ────────────────────────────────

    def check_login(self, binary: str) -> tuple[bool, str]:
        raise NotImplementedError

    def command(self, binary: str, system: str, scratch: Path) -> list[str]:
        """scratch: 이번 실행에만 쓰는 임시 폴더 (지시문 파일 등). 작업 폴더와는 다르다."""
        raise NotImplementedError

    def stdin(self, system: str, prompt: str) -> str:
        return prompt

    def read(self, lines: Iterable[str], on_text: OnText) -> Reply:
        raise NotImplementedError

    # ── 공통 ────────────────────────────────────────────

    def find(self) -> str | None:
        return shutil.which(self.binary, path=clean_env()["PATH"])

    def is_available(self, fresh: bool = False) -> tuple[bool, str]:
        with self._status_lock:
            if self._status and not fresh:
                at, result = self._status
                if time.monotonic() - at < (_OK_TTL_SEC if result[0] else _FAIL_TTL_SEC):
                    return result
            result = self._check()
            self._status = (time.monotonic(), result)
            return result

    def _check(self) -> tuple[bool, str]:
        binary = self.find()
        if not binary:
            return False, f"{self.binary} 명령이 설치되어 있지 않습니다."
        try:
            return self.check_login(binary)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log.warning("%s login check failed: %s", self.key, type(exc).__name__)
            return False, "로그인 상태를 확인하지 못했습니다."

    def _ask(self, *args: str) -> str:
        """로그인 확인용 짧은 명령. 상태를 stderr로 내는 도구도 있어 합쳐서 돌려준다."""
        out = subprocess.run(
            args, env=clean_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
            cwd=tempfile.gettempdir(),
        )
        return out.stdout if out.stdout.strip() else out.stderr

    def run(self, system: str, prompt: str, on_text: OnText) -> Reply:
        ok, reason = self.is_available(fresh=True)  # 요금이 걸린 확인이라 기억해 둔 상태를 믿지 않는다
        binary = self.find()
        if not ok or not binary:
            raise self.auth_error(reason)
        workdir = config.AI_WORKDIR
        workdir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="yti-note-") as tmp, tempfile.TemporaryFile("w+") as stderr:
            proc = subprocess.Popen(
                self.command(binary, system, Path(tmp)), cwd=workdir, env=clean_env(),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True, encoding="utf-8",
            )
            timer = threading.Timer(config.NOTES_TIMEOUT_SEC, proc.kill)
            timer.start()
            try:
                assert proc.stdin and proc.stdout
                try:
                    proc.stdin.write(self.stdin(system, prompt))
                    proc.stdin.close()
                except BrokenPipeError:
                    pass  # 시작하자마자 끝난 경우: 아래에서 출력으로 원인을 본다
                return self.read(proc.stdout, on_text)
            except NotesFailedError as err:
                proc.kill()
                proc.wait()
                stderr.seek(0)
                err.detail = f"[{self.label}] {err.detail} (종료 코드 {proc.returncode}) {stderr.read()[-500:]}".strip()
                raise
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                if proc.stdout:
                    proc.stdout.close()

    def auth_error(self, detail: str) -> NotesAuthError:
        return NotesAuthError(
            f"{self.label} 구독 계정에 연결되어 있지 않습니다. 터미널에서 '{self.login_command}'로 로그인한 뒤 다시 시도하세요.",
            detail=detail,
        )

    def error(self, text: str, resets_at: float | None = None, limited: bool = False) -> AppError:
        """도구가 알려 준 실패 문구를 사용자용 오류로."""
        low = text.lower()
        if limited or any(s in low for s in ("usage limit", "hit your", "limit reached", "quota", "rate limit", "resource_exhausted")):
            when = f"{datetime.fromtimestamp(resets_at):%-m월 %-d일 %H:%M} 이후에" if resets_at else "한도가 풀린 뒤"
            return NotesLimitError(f"{self.label} 구독 사용 한도에 닿았습니다. {when} 다시 시도하거나 다른 AI를 고르세요.", detail=text)
        if any(s in low for s in ("/login", "authenticat", "oauth", "401", "not logged in", "unauthorized")):
            return self.auth_error(text)
        return NotesFailedError(detail=text)
