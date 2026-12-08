"""노트 만들기 (v3): 가짜 Claude로 프롬프트·스트리밍·오류·API 흐름을 확인한다 (네트워크 없음)."""
import json
import time

import pytest

from app import claude_code
from app.cache import Cache
from app.claude_code import ClaudeCode, Reply
from app.errors import NotesAuthError, NotesFailedError, NotesLimitError, NotesRefusedError
from app.models import Paragraph, Segment, Transcript
from app.notes import NOTE_KINDS, NoteWriter, transcript_for_prompt

VID = "abcdefghijk"
TEXT = "# 노트\n## 핵심 요약\n- 현재완료 [00:00]"


def make_transcript(extractor="transcript_api", is_generated=False) -> Transcript:
    return Transcript(
        video_id=VID, url=f"https://www.youtube.com/watch?v={VID}", title="현재완료 완전 정복", channel="영어 채널",
        duration_sec=3725, language="ko", is_generated=is_generated, extractor=extractor,
        fetched_at="2026-12-06T00:00:00+00:00",
        segments=[Segment(0, 3, "오늘은 현재완료를 배웁니다.")],
        paragraphs=[Paragraph(0, 3, "오늘은 현재완료를 배웁니다."), Paragraph(3721, 3725, "I have been to Seoul.")],
        full_text="오늘은 현재완료를 배웁니다.\n\nI have been to Seoul.",
    )


class FakeClaude:
    """ClaudeCode 자리에 넣는 가짜."""

    def __init__(self, truncated=False):
        self.calls = []
        self.truncated = truncated
        self.limits = {"five_hour": {"used": 0.4, "resets_at": 1}}

    def is_available(self):
        return True, "Pro 구독"

    def run(self, system, prompt, on_text):
        self.calls.append((system, prompt))
        on_text("# 노트\n")
        on_text(TEXT)
        return Reply(TEXT, "claude-opus-5-5", 12_000, 2_500, self.truncated)


def events(*items):
    return [json.dumps(i) for i in items]


def delta(text):
    return {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}}


def message(text):
    return {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}}


def result(**kw):
    return {"type": "result", "is_error": False, "stop_reason": "end_turn",
            "usage": {"input_tokens": 2, "cache_creation_input_tokens": 500, "output_tokens": 50}, **kw}


def test_prompt_has_timestamps_metadata_and_source():
    text = transcript_for_prompt(make_transcript(extractor="whisper", is_generated=True))
    assert "[00:00] 오늘은 현재완료를 배웁니다." in text
    assert "[1:02:01] I have been to Seoul." in text
    assert "제목: 현재완료 완전 정복" in text and "음성 인식" in text and "1:02:05" in text


def test_write_uses_kind_prompt_and_streams():
    claude, partials = FakeClaude(), []
    note = NoteWriter(claude).write(make_transcript(), "english", partials.append)
    assert partials[-1] == TEXT and note.markdown == TEXT and note.kind == "english"
    assert claude.calls[0][0] == NOTE_KINDS["english"]["system"] and "<transcript>" in claude.calls[0][1]


def test_truncation_is_marked():
    assert "끊겼습니다" in NoteWriter(FakeClaude(truncated=True)).write(make_transcript(), "lecture", lambda s: None).markdown


# ── Claude Code 실행기 ──────────────────────────────────


def test_read_stream_collects_text_usage_and_limits():
    cc, seen = ClaudeCode(), []
    limit = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": 0.33, "resetsAt": 100}, "seven_day": {"utilization": 0.32, "resetsAt": 200}}}}
    reply = cc._read(["깨진 줄", *events(delta("# 노"), delta("트"), message("# 노트"), limit, result())], seen.append)
    assert seen == ["# 노", "# 노트"] and reply.text == "# 노트"
    assert (reply.input_tokens, reply.output_tokens) == (502, 50)
    assert cc.limits["five_hour"] == {"used": 0.33, "resets_at": 100}


@pytest.mark.parametrize("lines, error", [
    ([], NotesFailedError),
    (events(result(stop_reason="refusal")), NotesRefusedError),
    (events(result()), NotesFailedError),
    (events(result(is_error=True, result="Invalid credentials · Please run /login")), NotesAuthError),
    (events(result(is_error=True, result="You've hit your session limit")), NotesLimitError),
    (events({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1796751600}},
            result(is_error=True, result="x")), NotesLimitError),
    (events(result(is_error=True, result="Overloaded")), NotesFailedError),
])
def test_read_maps_failures(lines, error):
    with pytest.raises(error):
        ClaudeCode()._read(lines, lambda s: None)


def fake_binary(tmp_path, monkeypatch, auth: dict, body: str = "exit 9"):
    """auth status에는 auth를, -p에는 body를 실행하는 가짜 claude."""
    script = tmp_path / "claude"
    script.write_text(f"#!/bin/bash\nif [ \"$1\" = auth ]; then echo '{json.dumps(auth)}'; exit 0; fi\n{body}\n")
    script.chmod(0o755)
    monkeypatch.setattr(claude_code, "find_claude", lambda: str(script))


def test_api_key_variables_never_reach_claude(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    out = tmp_path / "env.txt"
    stream = "\n".join(events(message("ok"), result()))
    fake_binary(tmp_path, monkeypatch, {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"},
                f"env > {out}; printf '%s\\n' \"$@\" >> {out}; cat >/dev/null; cat <<'EOF'\n{stream}\nEOF")
    cc = ClaudeCode()
    assert cc.is_available() == (True, "Pro 구독")
    assert cc.run("지시", "본문" * 50_000, lambda s: None).text == "ok"
    text = out.read_text()
    assert "ANTHROPIC_" not in text and "BEDROCK" not in text
    assert "--safe-mode" in text and "--tools\n\n" in text  # 도구 없음


@pytest.mark.parametrize("auth", [{"loggedIn": False}, {"loggedIn": True, "authMethod": "api_key"}])
def test_refuses_without_subscription_login(tmp_path, monkeypatch, auth):
    marker = tmp_path / "ran"
    fake_binary(tmp_path, monkeypatch, auth, f"touch {marker}")
    with pytest.raises(NotesAuthError):
        ClaudeCode().run("s", "p", lambda s: None)
    assert not marker.exists()


def test_crash_is_reported_with_stderr(tmp_path, monkeypatch):
    fake_binary(tmp_path, monkeypatch, {"loggedIn": True, "authMethod": "claude.ai"}, "echo boom >&2; exit 3")
    with pytest.raises(NotesFailedError) as exc:
        ClaudeCode().run("s", "p", lambda s: None)
    assert "boom" in exc.value.detail and "3" in exc.value.detail


def test_missing_binary(monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: None)
    assert ClaudeCode().is_available()[0] is False


def test_unknown_kind_rejected():
    from app.errors import AppError

    with pytest.raises(AppError):
        NoteWriter(FakeClaude()).write(make_transcript(), "poem", lambda s: None)


def test_note_cache_roundtrip(tmp_path):
    cache = Cache(tmp_path / "n.db")
    note = NoteWriter(FakeClaude()).write(make_transcript(), "lecture", lambda s: None).to_dict()
    cache.put_note(note)
    assert cache.get_note(VID, "ko", False, "lecture") == note
    assert cache.get_note(VID, "ko", False, "english") is None
    assert [n["kind"] for n in cache.notes_for(VID, "ko", False)] == ["lecture"]


def test_api_notes_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    from app.jobs import JobManager

    cache = Cache(tmp_path / "api.db")
    claude = FakeClaude()
    monkeypatch.setattr(main, "cache", cache)
    monkeypatch.setattr(main, "note_writer", NoteWriter(claude))
    monkeypatch.setattr(main, "note_jobs", JobManager())
    http = TestClient(main.app)
    body = {"video_id": VID, "language": "ko", "is_generated": False, "kind": "lecture"}

    assert http.post("/api/notes", json=body).json()["error"]["code"] == "not_cached"
    cache.put(make_transcript())

    first = http.post("/api/notes", json=body)
    assert first.status_code == 202 and first.json()["note"] is None
    job_id = first.json()["job"]["id"]
    for _ in range(300):
        job = http.get(f"/api/jobs/{job_id}").json()["job"]
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.01)
    assert job["status"] == "done", job

    again = http.post("/api/notes", json=body).json()
    assert again["note"]["markdown"].startswith("# 노트") and again["job"] is None
    assert len(claude.calls) == 1  # 저장된 노트는 구독 사용량을 다시 쓰지 않는다

    listing = http.get(f"/api/notes/{VID}?language=ko&generated=false").json()
    assert [n["kind"] for n in listing["notes"]] == ["lecture"] and listing["limits"]["five_hour"]["used"] == 0.4

    md = http.get(f"/api/notes/{VID}/export?language=ko&generated=false&kind=lecture")
    assert md.status_code == 200 and "출처: https://www.youtube.com/watch?v=" in md.text
    assert "attachment" in md.headers["content-disposition"]

    redo = http.post("/api/notes", json={**body, "force_refresh": True}).json()
    assert redo["job"] is not None
    assert http.post("/api/notes", json={**body, "kind": "poem"}).status_code == 422
