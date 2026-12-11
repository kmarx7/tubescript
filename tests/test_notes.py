"""노트 만들기 (v3): 가짜 Claude로 프롬프트·스트리밍·오류·API 흐름을 확인한다 (네트워크 없음)."""
import json
import sqlite3
import time

import pytest

from app import config
from app.cache import Cache
from app.errors import NotesAuthError, NotesFailedError, NotesLimitError, NotesRefusedError
from app.models import Paragraph, Segment, Transcript
from app.notes import NOTE_KINDS, transcript_for_prompt, write_note
from app.writers import ChatGPTWriter, ClaudeWriter, GeminiWriter, Reply
from app.writers.gemini import parse_usage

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


class FakeWriter:
    """CliWriter 자리에 넣는 가짜."""

    label, login_command = "가짜", "fake login"

    def __init__(self, key="claude", truncated=False):
        self.key = key
        self.calls = []
        self.truncated = truncated
        self.limits = {"five_hour": {"used": 0.4, "resets_at": 1}}

    def is_available(self, fresh=False):
        return True, "Pro 구독"

    def run(self, system, prompt, on_text):
        self.calls.append((system, prompt))
        on_text("# 노트\n")
        on_text(TEXT)
        return Reply(TEXT, f"{self.key}-model", 12_000, 2_500, self.truncated)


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
    writer, partials = FakeWriter("gemini"), []
    note = write_note(writer, make_transcript(), "english", partials.append)
    assert partials[-1] == TEXT and note.markdown == TEXT and (note.kind, note.writer) == ("english", "gemini")
    assert writer.calls[0][0] == NOTE_KINDS["english"]["system"] and "<transcript>" in writer.calls[0][1]


def test_truncation_is_marked():
    note = write_note(FakeWriter(truncated=True), make_transcript(), "lecture", lambda s: None)
    assert "끊겼습니다" in note.markdown


# ── 도구별 출력 해석 ────────────────────────────────────


def test_claude_stream_text_usage_and_limits():
    w, seen = ClaudeWriter(), []
    limit = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": 0.33, "resetsAt": 100}, "seven_day": {"utilization": 0.32, "resetsAt": 200}}}}
    reply = w.read(["깨진 줄", *events(delta("# 노"), delta("트"), message("# 노트"), limit, result())], seen.append)
    assert seen == ["# 노", "# 노트"] and reply.text == "# 노트"
    assert (reply.input_tokens, reply.output_tokens) == (502, 50)
    assert w.limits["five_hour"] == {"used": 0.33, "resets_at": 100}


def test_chatgpt_stream_ignores_warnings_and_uses_last_message():
    seen = []
    reply = ChatGPTWriter().read(events(
        {"type": "item.completed", "item": {"type": "error", "message": "경고"}},
        {"type": "error", "message": "Reconnecting 1/5"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "# 노트"}},
        {"type": "turn.completed", "usage": {"input_tokens": 9, "output_tokens": 3}}), seen.append)
    assert reply.text == "# 노트" and seen == ["# 노트"] and reply.output_tokens == 3


def step(index, text):
    return {"event": "step_update", "step_update": {"step_index": index, "step_type": "agent_response", "text_delta": text}}


def test_gemini_stream_restarts_per_step_and_uses_final_response():
    seen = []
    reply = GeminiWriter().read(events(
        step(1, "생각 중"), step(3, "# 노"), step(3, "트"),
        {"event": "result", "result": {"status": "SUCCESS", "response": "# 노트\n", "usage": {"input_tokens": 9, "output_tokens": 3}}},
    ), seen.append)
    assert seen == ["생각 중", "# 노", "# 노트"] and reply.text == "# 노트"


def test_gemini_usage_table():
    table = ("Gemini Models\tWeekly Limit Remaining\t94%\t2026-12-13T16:19:37Z\n"
             "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-12-08T18:51:01Z\n"
             "Claude and GPT models\tWeekly Limit Remaining\t10%\t1970-01-01T00:00:00Z\n")
    limits = parse_usage(table)
    assert limits["seven_day"]["used"] == 0.06 and limits["five_hour"]["used"] == 0
    assert parse_usage("authentication required") is None


@pytest.mark.parametrize("writer, lines, error", [
    (ClaudeWriter, [], NotesFailedError),
    (ClaudeWriter, events(result(stop_reason="refusal")), NotesRefusedError),
    (ClaudeWriter, events(result()), NotesFailedError),
    (ClaudeWriter, events(result(is_error=True, result="Invalid credentials · Please run /login")), NotesAuthError),
    (ClaudeWriter, events({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1796751600}},
                          result(is_error=True, result="x")), NotesLimitError),
    (ClaudeWriter, events(result(is_error=True, result="Overloaded")), NotesFailedError),
    (ChatGPTWriter, [], NotesFailedError),
    (ChatGPTWriter, events({"type": "turn.failed", "error": {"message": "You've hit your usage limit."}}), NotesLimitError),
    (ChatGPTWriter, events({"type": "turn.failed", "error": {"message": "model is not supported"}}), NotesFailedError),
    (ChatGPTWriter, events({"type": "turn.completed", "usage": {}}), NotesFailedError),
    (GeminiWriter, [], NotesFailedError),
    (GeminiWriter, events({"event": "result", "result": {"status": "ERROR", "error": "authentication required"}}), NotesAuthError),
    (GeminiWriter, events({"event": "result", "result": {"status": "ERROR", "error": "RESOURCE_EXHAUSTED: quota"}}), NotesLimitError),
    (GeminiWriter, events({"event": "result", "result": {"status": "SUCCESS", "response": ""}}), NotesFailedError),
])
def test_failures_become_user_facing_errors(writer, lines, error):
    with pytest.raises(error):
        writer().read(lines, lambda s: None)


# ── 실행: 인증 변수 제거, 구독 로그인 확인, 도구 차단 ───────────

USAGE = "Gemini Models\tWeekly Limit Remaining\t94%\t2026-12-13T16:19:37Z"
LOGGED_IN = {
    ClaudeWriter: json.dumps({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"}),
    ChatGPTWriter: "Logged in using ChatGPT",
    GeminiWriter: USAGE,
}
OUTPUT = {
    ClaudeWriter: events(message("ok"), result()),
    ChatGPTWriter: events({"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}},
                          {"type": "turn.completed", "usage": {}}),
    GeminiWriter: events({"event": "result", "result": {"status": "SUCCESS", "response": "ok"}}),
}
MUST_HAVE = {
    ClaudeWriter: ["--safe-mode", "--tools\n\n", "--strict-mcp-config"],
    ChatGPTWriter: ["--ignore-user-config", "--ephemeral", "read-only", "--disable\nshell_tool", "--disable\nunified_exec"],
    GeminiWriter: ["--sandbox", "command(*)", "read_file(*)", "mcp(*)", '"useG1Credits": false'],
}


def fake_binary(tmp_path, monkeypatch, cls, status, body="exit 9"):
    monkeypatch.setattr(config, "AI_WORKDIR", tmp_path / "work")
    """로그인 확인에는 status를 내고, 글쓰기에는 body를 실행하는 가짜 명령."""
    script = tmp_path / "fake"
    script.write_text(
        "#!/bin/bash\ncase \"$1\" in auth|login|usage) cat <<'EOS'\n" + status + "\nEOS\nexit 0;; esac\n" + body + "\n")
    script.chmod(0o755)
    monkeypatch.setattr(cls, "find", lambda self: str(script))


@pytest.mark.parametrize("cls", [ClaudeWriter, ChatGPTWriter, GeminiWriter])
def test_run_strips_api_keys_and_blocks_tools(tmp_path, monkeypatch, cls):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.setenv(name, "dummy-value")
    out = tmp_path / "seen.txt"
    stream = "\n".join(OUTPUT[cls])
    fake_binary(tmp_path, monkeypatch, cls, LOGGED_IN[cls],
                f"env > {out}; printf '%s\\n' \"$@\" >> {out}; cat >/dev/null; cat <<'EOF'\n{stream}\nEOF")
    assert cls().run("지시", "본문" * 50_000, lambda s: None).text == "ok"
    text = out.read_text()
    assert "dummy-value" not in text
    assert all(flag in text for flag in MUST_HAVE[cls])


@pytest.mark.parametrize("cls, status", [
    (ClaudeWriter, '{"loggedIn": false}'),
    (ClaudeWriter, '{"loggedIn": true, "authMethod": "api_key"}'),
    (ClaudeWriter, "깨진 출력"),
    (ChatGPTWriter, "Not logged in"),
    (ChatGPTWriter, "Logged in using an API key - sk-***"),
    (GeminiWriter, "authentication required"),
])
def test_refuses_without_subscription_login(tmp_path, monkeypatch, cls, status):
    marker = tmp_path / "ran"
    fake_binary(tmp_path, monkeypatch, cls, status, f"touch {marker}")
    with pytest.raises(NotesAuthError) as exc:
        cls().run("s", "p", lambda s: None)
    assert cls.login_command in exc.value.message and not marker.exists()


def test_crash_is_reported_with_stderr(tmp_path, monkeypatch):
    fake_binary(tmp_path, monkeypatch, ChatGPTWriter, LOGGED_IN[ChatGPTWriter], "echo boom >&2; sleep 0.1; exit 3")
    with pytest.raises(NotesFailedError) as exc:
        ChatGPTWriter().run("s", "p", lambda s: None)
    assert "boom" in exc.value.detail


def test_missing_binary(monkeypatch):
    monkeypatch.setattr(GeminiWriter, "find", lambda self: None)
    assert GeminiWriter().is_available()[0] is False


def test_old_notes_move_to_claude(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE notes (video_id TEXT NOT NULL, language TEXT NOT NULL, is_generated INTEGER NOT NULL,
                    kind TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY (video_id, language, is_generated, kind))""")
    conn.execute("INSERT INTO notes VALUES (?, 'ko', 0, 'lecture', ?, '2026')", (VID, json.dumps({"markdown": "# 옛 노트"})))
    conn.commit(); conn.close()
    for _ in range(2):  # 두 번 열어도 그대로
        assert Cache(db).get_note(VID, "ko", False, "lecture", "claude") == {"markdown": "# 옛 노트", "writer": "claude"}


def test_unknown_kind_rejected():
    from app.errors import AppError

    with pytest.raises(AppError):
        write_note(FakeWriter(), make_transcript(), "poem", lambda s: None)


def test_note_cache_roundtrip(tmp_path):
    cache = Cache(tmp_path / "n.db")
    note = write_note(FakeWriter(), make_transcript(), "lecture", lambda s: None).to_dict()
    cache.put_note(note)
    assert cache.get_note(VID, "ko", False, "lecture", "claude") == note
    assert cache.get_note(VID, "ko", False, "english", "claude") is None
    assert cache.get_note(VID, "ko", False, "lecture", "gemini") is None
    assert [n["kind"] for n in cache.notes_for(VID, "ko", False)] == ["lecture"]


def test_api_notes_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    from app.jobs import JobManager

    cache = Cache(tmp_path / "api.db")
    claude, gemini = FakeWriter("claude"), FakeWriter("gemini")
    monkeypatch.setattr(main, "cache", cache)
    monkeypatch.setattr(main, "writers", {"claude": claude, "gemini": gemini})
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
    assert [n["kind"] for n in listing["notes"]] == ["lecture"]

    md = http.get(f"/api/notes/{VID}/export?language=ko&generated=false&kind=lecture")
    assert md.status_code == 200 and "출처: https://www.youtube.com/watch?v=" in md.text
    assert "attachment" in md.headers["content-disposition"]

    # 다른 AI로 만들면 따로 저장된다
    other = http.post("/api/notes", json={**body, "writer": "gemini"}).json()
    assert other["note"] is None and other["job"]
    for _ in range(300):
        if http.get(f"/api/jobs/{other['job']['id']}").json()["job"]["status"] == "done":
            break
        time.sleep(0.01)
    listing = http.get(f"/api/notes/{VID}?language=ko&generated=false").json()
    assert {n["writer"] for n in listing["notes"]} == {"claude", "gemini"} and len(gemini.calls) == 1
    assert http.post("/api/notes", json={**body, "writer": "other"}).status_code == 422
    assert http.get("/api/writers").json()["writers"][0]["limits"]["five_hour"]["used"] == 0.4

    redo = http.post("/api/notes", json={**body, "force_refresh": True}).json()
    assert redo["job"] is not None
    assert http.post("/api/notes", json={**body, "kind": "poem"}).status_code == 422
