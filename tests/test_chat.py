"""노트에 질문하기: 프롬프트 구성, 덧붙이기, 저장, API 흐름. 가짜 AI 사용 (네트워크 없음)."""
import time

import pytest

from app.cache import Cache
from app.chat import MAX_TURNS, append_to_note, chat_prompt, chat_system, message
from app.jobs import JobManager
from tests.test_notes import VID, FakeWriter, make_transcript

KEY = (VID, "ko", False, "english", "claude")


def history(turns):
    return [message(r, f"{r}-{n}") for n in range(turns) for r in ("user", "assistant")]


def test_system_is_fixed_and_prompt_trims_old_turns():
    t = make_transcript()
    system = chat_system(t, "# 노트")
    assert "<transcript>" in system and system.endswith("<note>\n# 노트\n</note>") and "조교" in system
    assert chat_system(t, "# 노트") == system  # 대화가 늘어도 그대로라야 캐시가 맞는다
    first = chat_prompt([], "질문 하나")
    later = chat_prompt(history(MAX_TURNS + 3), "질문 둘")
    assert first == "학습자의 새 질문:\n질문 하나" and "<transcript>" not in later
    assert "user-2\n" not in later and f"user-{MAX_TURNS + 2}" in later and later.endswith("질문 둘")


def test_append_lowers_answer_headings():
    out = append_to_note("# 노트\n## 핵심\n", " 다른 예문? ", "### 예문\n- **I insist.**")
    assert out.endswith("## 추가 질문: 다른 예문?\n\n#### 예문\n- **I insist.**\n")


def test_chat_storage_is_per_note_and_ai(tmp_path):
    cache = Cache(tmp_path / "c.db")
    cache.put_chat(KEY, history(1))
    assert len(cache.get_chat(KEY)) == 2
    assert cache.get_chat((*KEY[:4], "gemini")) == [] and cache.get_chat((VID, "ko", False, "lecture", "claude")) == []
    cache.delete_chat(KEY)
    assert cache.get_chat(KEY) == []


@pytest.fixture
def http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main

    cache = Cache(tmp_path / "api.db")
    writer = FakeWriter("claude")
    monkeypatch.setattr(main, "cache", cache)
    monkeypatch.setattr(main, "writers", {"claude": writer})
    monkeypatch.setattr(main, "chat_jobs", JobManager())
    return TestClient(main.app), cache, writer


def body(**kw):
    return {"video_id": VID, "language": "ko", "is_generated": False, "kind": "english", "writer": "claude", **kw}


def wait(client, job):
    for _ in range(300):
        job = client.get(f"/api/jobs/{job['id']}").json()["job"]
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.01)
    raise AssertionError("작업이 끝나지 않았습니다")


def test_api_chat_flow(http):
    client, cache, writer = http
    assert client.post("/api/chats", json=body(question="안녕?")).json()["error"]["code"] == "not_cached"
    cache.put(make_transcript())
    cache.put_note({"video_id": VID, "language": "ko", "is_generated": False, "kind": "english", "writer": "claude",
                    "markdown": "# 원래 노트", "created_at": "2026"})

    job = wait(client, client.post("/api/chats", json=body(question=" 첫 질문 ")).json()["job"])
    assert job["status"] == "done" and [m["role"] for m in job["result"]["messages"]] == ["user", "assistant"]
    assert job["result"]["messages"][0]["text"] == "첫 질문"
    wait(client, client.post("/api/chats", json=body(question="둘째 질문")).json()["job"])
    system, prompt = writer.calls[-1]
    assert "<transcript>" in system and "[학습자]\n첫 질문" in prompt and prompt.endswith("둘째 질문")

    q = "&".join(f"{k}={v}" for k, v in {"language": "ko", "generated": "false", "kind": "english", "writer": "claude"}.items())
    assert len(client.get(f"/api/chats/{VID}?{q}").json()["messages"]) == 4

    appended = client.post("/api/chats/append", json=body(index=1)).json()
    assert "## 추가 질문: 첫 질문" in appended["note"]["markdown"] and appended["messages"][1]["appended"]
    again = client.post("/api/chats/append", json=body(index=1)).json()  # 두 번 눌러도 한 번만
    assert again["note"]["markdown"].count("추가 질문") == 1
    assert client.post("/api/chats/append", json=body(index=0)).status_code == 400
    assert client.post("/api/chats", json=body(question="x" * 2001)).status_code == 422

    assert client.delete(f"/api/chats/{VID}?{q}").json() == {"messages": []}
    assert client.get(f"/api/chats/{VID}?{q}").json()["messages"] == []
