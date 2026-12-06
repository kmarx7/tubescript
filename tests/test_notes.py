"""노트 만들기 (v3): 가짜 Claude 클라이언트로 프롬프트·스트리밍·오류·API 흐름을 확인한다 (네트워크 없음)."""
import time
from types import SimpleNamespace as NS

import pytest

from app.cache import Cache
from app.errors import NotesRefusedError
from app.models import Paragraph, Segment, Transcript
from app.notes import NOTE_KINDS, NoteWriter, estimate_cost, transcript_for_prompt

VID = "abcdefghijk"


def make_transcript(extractor="transcript_api", is_generated=False) -> Transcript:
    return Transcript(
        video_id=VID, url=f"https://www.youtube.com/watch?v={VID}", title="현재완료 완전 정복", channel="영어 채널",
        duration_sec=3725, language="ko", is_generated=is_generated, extractor=extractor,
        fetched_at="2026-12-06T00:00:00+00:00",
        segments=[Segment(0, 3, "오늘은 현재완료를 배웁니다.")],
        paragraphs=[Paragraph(0, 3, "오늘은 현재완료를 배웁니다."), Paragraph(3721, 3725, "I have been to Seoul.")],
        full_text="오늘은 현재완료를 배웁니다.\n\nI have been to Seoul.",
    )


class FakeStream:
    def __init__(self, chunks, stop_reason="end_turn"):
        self.text_stream = iter(chunks)
        self._text = "".join(chunks)
        self._stop = stop_reason

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return NS(
            stop_reason=self._stop, stop_details=NS(category="cyber") if self._stop == "refusal" else None,
            content=[NS(type="thinking", thinking=""), NS(type="text", text=self._text)],
            usage=NS(input_tokens=12_000, output_tokens=2_500), model="claude-opus-5-5",
        )


class FakeClient:
    def __init__(self, chunks=("# 노트\n", "## 핵심 요약\n- 현재완료 [00:00]"), stop_reason="end_turn"):
        self.calls = []
        self.chunks, self.stop_reason = list(chunks), stop_reason
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.chunks, self.stop_reason)


def test_prompt_has_timestamps_metadata_and_source():
    text = transcript_for_prompt(make_transcript(extractor="whisper", is_generated=True))
    assert "[00:00] 오늘은 현재완료를 배웁니다." in text
    assert "[1:02:01] I have been to Seoul." in text
    assert "제목: 현재완료 완전 정복" in text and "음성 인식" in text and "1:02:05" in text


def test_estimate_cost_is_small_and_positive():
    assert 0 < estimate_cost(make_transcript()) < 0.5


def test_write_streams_and_builds_note():
    client = FakeClient()
    partials = []
    note = NoteWriter(client_factory=lambda: client).write(make_transcript(), "english", partials.append)
    assert partials[-1] == "# 노트\n## 핵심 요약\n- 현재완료 [00:00]" and len(partials) == 2
    assert note.markdown.startswith("# 노트") and note.kind == "english"
    assert note.cost_usd == pytest.approx(12_000 * 4 / 1e6 + 2_500 * 20 / 1e6)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["system"] == NOTE_KINDS["english"]["system"]
    assert call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    assert call["output_config"]["effort"] in ("low", "medium", "high")
    assert "thinking" not in call  # Opus 5.5는 항상 adaptive. 끄는 설정을 보내면 400


def test_refusal_raises_user_facing_error():
    writer = NoteWriter(client_factory=lambda: FakeClient(stop_reason="refusal"))
    with pytest.raises(NotesRefusedError):
        writer.write(make_transcript(), "lecture", lambda s: None)


def test_max_tokens_marks_truncation():
    writer = NoteWriter(client_factory=lambda: FakeClient(stop_reason="max_tokens"))
    note = writer.write(make_transcript(), "lecture", lambda s: None)
    assert "끊겼습니다" in note.markdown


def test_unknown_kind_rejected():
    from app.errors import AppError

    with pytest.raises(AppError):
        NoteWriter(client_factory=FakeClient).write(make_transcript(), "poem", lambda s: None)


def test_note_cache_roundtrip(tmp_path):
    cache = Cache(tmp_path / "n.db")
    note = NoteWriter(client_factory=FakeClient).write(make_transcript(), "lecture", lambda s: None).to_dict()
    cache.put_note(note)
    assert cache.get_note(VID, "ko", False, "lecture") == note
    assert cache.get_note(VID, "ko", False, "english") is None
    assert [n["kind"] for n in cache.notes_for(VID, "ko", False)] == ["lecture"]


def test_api_notes_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    from app.jobs import JobManager

    cache = Cache(tmp_path / "api.db")
    client = FakeClient()
    monkeypatch.setattr(main, "cache", cache)
    monkeypatch.setattr(main, "note_writer", NoteWriter(client_factory=lambda: client))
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
    assert len(client.calls) == 1  # 저장된 노트는 다시 돈을 쓰지 않는다

    listing = http.get(f"/api/notes/{VID}?language=ko&generated=false").json()
    assert [n["kind"] for n in listing["notes"]] == ["lecture"] and listing["estimated_cost_usd"] > 0

    md = http.get(f"/api/notes/{VID}/export?language=ko&generated=false&kind=lecture")
    assert md.status_code == 200 and "출처: https://www.youtube.com/watch?v=" in md.text
    assert "attachment" in md.headers["content-disposition"]

    redo = http.post("/api/notes", json={**body, "force_refresh": True}).json()
    assert redo["job"] is not None
    assert http.post("/api/notes", json={**body, "kind": "poem"}).status_code == 422
