"""음성 인식 (v2): 구간 정리, 작업 관리자, 서비스·API 흐름. 네트워크와 실제 모델 없이."""
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from app.cache import Cache
from app.errors import NoSpeechError, NoTranscriptError, WhisperUnavailableError
from app.extractors.chain import ExtractorChain
from app.extractors.whisper import _report_progress, clean_whisper_segments
from app.jobs import Job, JobManager, JobReporter
from app.models import Segment, TrackInfo, VideoMeta
from app.service import TranscriptService
from tests.test_chain import Fake

VID = "abcdefghijk"


# ── 구간 정리 ───────────────────────────────────────────


def seg(text, start=0.0, end=1.0, **kw):
    return {"text": text, "start": start, "end": end, "no_speech_prob": 0.1, "avg_logprob": -0.3,
            "compression_ratio": 1.2, **kw}


def test_clean_keeps_normal_segments_and_timing():
    out = clean_whisper_segments([seg(" 안녕하세요. ", 0, 2.5), seg("Nice to meet you.", 2.5, 4)])
    assert out == [Segment(0, 2.5, "안녕하세요."), Segment(2.5, 1.5, "Nice to meet you.")]


def test_clean_drops_silence_hallucination_loops_and_repeats():
    out = clean_whisper_segments([
        seg("", 0, 1),
        seg("Thank you.", 1, 2, no_speech_prob=0.9, avg_logprob=-1.5),   # 말소리 없음
        seg("la la la la la la", 2, 3, compression_ratio=3.1),           # 반복 환각
        seg("오늘은 과거형을 배워요.", 3, 5),
        seg("오늘은 과거형을 배워요.", 5, 7),                               # 연속 중복
    ])
    assert [s.text for s in out] == ["오늘은 과거형을 배워요."]


def test_clean_keeps_confident_speech_even_if_no_speech_prob_high():
    # whisper 규칙과 같다: logprob가 높으면 no_speech_prob가 높아도 말소리로 본다
    out = clean_whisper_segments([seg("Hello.", no_speech_prob=0.8, avg_logprob=-0.2)])
    assert len(out) == 1


def test_report_progress_patches_and_restores_tqdm(monkeypatch):
    fake_tqdm = types.SimpleNamespace(tqdm=object())
    module = types.SimpleNamespace(tqdm=fake_tqdm)
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", module)
    seen = []
    with _report_progress(seen.append):
        with module.tqdm.tqdm(total=200, unit="frames") as bar:
            bar.update(50)
            bar.update(150)
    assert seen == [0.25, 1.0]
    assert module.tqdm is fake_tqdm


# ── 작업 관리자 ─────────────────────────────────────────


def wait_done(jobs: JobManager, job_id: str, timeout: float = 3.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        snap = jobs.snapshot(job_id)
        if snap["status"] in ("done", "error"):
            return snap
        time.sleep(0.01)
    raise AssertionError("작업이 끝나지 않았습니다")


def test_job_runs_and_reports_stages():
    jobs = JobManager()

    def work(r: JobReporter):
        r.stage("downloading"); r.progress(0.5)
        r.stage("transcribing"); r.progress(2.0)  # 1.0으로 잘림
        return {"ok": True}

    snap = wait_done(jobs, jobs.submit(VID, work).id)
    assert snap["status"] == "done" and snap["result"] == {"ok": True} and snap["progress"] == 1.0


def test_job_error_is_user_facing_dict():
    jobs = JobManager()

    def work(r):
        raise NoSpeechError()

    snap = wait_done(jobs, jobs.submit(VID, work).id)
    assert snap["status"] == "error" and snap["error"]["code"] == "no_speech"


def test_same_video_while_running_reuses_job():
    jobs = JobManager()
    gate = threading.Event()
    first = jobs.submit(VID, lambda r: (gate.wait(2), {})[1])
    again = jobs.submit(VID, lambda r: {})
    assert again.id == first.id
    gate.set()
    wait_done(jobs, first.id)


def test_unknown_job_raises():
    from app.errors import JobNotFoundError

    with pytest.raises(JobNotFoundError):
        JobManager().get("nope")


def test_finished_jobs_are_trimmed():
    jobs = JobManager(keep=2)
    ids = [jobs.submit(f"vid{i:08d}", lambda r: {}).id for i in range(4)]
    wait_done(jobs, ids[-1])
    jobs.submit("another0001", lambda r: {})
    assert len(jobs._jobs) <= 3


# ── 서비스 흐름 ─────────────────────────────────────────


class FakeTranscriber:
    name = "whisper"

    def __init__(self, available: bool = True):
        self.available = available
        self.language_seen = "unset"

    def ensure_available(self):
        if not self.available:
            raise WhisperUnavailableError()

    def download_audio(self, video_id, dest_dir, on_progress):
        path = Path(dest_dir) / f"{video_id}.m4a"
        path.write_bytes(b"audio")
        on_progress(1.0)
        return path, VideoMeta("강의 제목", "", 120)

    def recognize(self, audio_path, on_progress, language=None):
        assert audio_path.exists()  # 임시 폴더가 아직 살아 있어야 한다
        self.language_seen = language
        on_progress(1.0)
        return TrackInfo("ko", "Korean (음성 인식)", True), [
            Segment(0, 2, "오늘은 현재완료를 배워 봅시다."),
            Segment(2, 3, "I have been to Seoul."),
        ]


@pytest.fixture
def no_caption_service(tmp_path):
    chain_ext = Fake("transcript_api", NoTranscriptError())
    svc = TranscriptService(
        Cache(tmp_path / "c.db"), ExtractorChain([chain_ext]),
        lambda vid: VideoMeta("oEmbed 제목", "oEmbed 채널"), FakeTranscriber(),
    )
    return svc, chain_ext


def run_job(svc, language=None):
    return svc.transcribe(VID, language, JobReporter(Job("j", VID), threading.Lock()))


def test_transcribe_builds_and_caches_with_meta_fallback(no_caption_service):
    svc, _ = no_caption_service
    out = run_job(svc, "ko")
    t = out["transcript"]
    assert t["extractor"] == "whisper" and t["language"] == "ko" and t["is_generated"] is True
    assert t["title"] == "강의 제목" and t["channel"] == "oEmbed 채널"
    assert "I have been to Seoul." in t["full_text"]
    assert out["tracks"][0]["language_name"].endswith("(음성 인식)")
    assert svc.transcriber.language_seen == "ko"


def test_reopening_asr_video_skips_youtube(no_caption_service):
    svc, chain_ext = no_caption_service
    run_job(svc)
    before = chain_ext.calls
    result = svc.transcript(f"https://youtu.be/{VID}")
    assert result.cached and result.transcript.extractor == "whisper"
    assert chain_ext.calls == before


def test_force_refresh_still_reports_no_captions(no_caption_service):
    svc, _ = no_caption_service
    run_job(svc)
    with pytest.raises(NoTranscriptError):
        svc.transcript(VID, force_refresh=True)


def test_check_transcribable_without_whisper(tmp_path):
    svc = TranscriptService(Cache(tmp_path / "c.db"), ExtractorChain([]), lambda v: VideoMeta(),
                            FakeTranscriber(available=False))
    with pytest.raises(WhisperUnavailableError):
        svc.check_transcribable(VID)


def test_api_transcribe_job_end_to_end(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main

    svc = TranscriptService(Cache(tmp_path / "api.db"), ExtractorChain([Fake("t", NoTranscriptError())]),
                            lambda v: VideoMeta(), FakeTranscriber())
    monkeypatch.setattr(main, "service", svc)
    monkeypatch.setattr(main, "cache", svc.cache)
    monkeypatch.setattr(main, "jobs", JobManager())
    client = TestClient(main.app)

    r = client.post("/api/transcribe", json={"url": f"https://www.youtube.com/watch?v={VID}", "language": "ko"})
    assert r.status_code == 202
    job_id = r.json()["job"]["id"]
    for _ in range(300):
        job = client.get(f"/api/jobs/{job_id}").json()["job"]
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.01)
    assert job["status"] == "done", job
    md = client.get(f"/api/export/{VID}?format=md&language=ko&generated=true")
    assert md.status_code == 200 and "현재완료" in md.text
    history = client.get("/api/history").json()["items"]
    assert history[0]["extractor"] == "whisper"

    assert client.post("/api/transcribe", json={"url": VID, "language": "fr"}).status_code == 422
    assert client.get("/api/jobs/missing").json()["error"]["code"] == "job_not_found"


def test_markdown_header_says_speech_recognition(no_caption_service):
    from app.formatters import render
    from app.models import Transcript

    svc, _ = no_caption_service
    t = Transcript.from_dict(run_job(svc, "ko")["transcript"])
    assert "(음성 인식)" in render(t, "md")
