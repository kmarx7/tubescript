"""재생목록 (v2): 목록 해석, 여러 편 가져오기(건너뛰기·멈춤·이어받기), 내보내기, API. 네트워크 없음."""
import threading
import time

import pytest

from app import config
from app.cache import Cache
from app.errors import AppError, BlockedError, NotCachedError, NoTranscriptError, PlaylistUnavailableError
from app.extractors.chain import ExtractorChain
from app.extractors.playlist import parse_playlist
from app.formatters import playlist_md, playlist_txt
from app.jobs import Job, JobManager, JobReporter
from app.models import Playlist, PlaylistItem, VideoMeta
from app.playlist import PlaylistService
from app.service import TranscriptService
from tests.test_chain import Fake

PID = "PLtest123456"
URL = f"https://www.youtube.com/playlist?list={PID}"
IDS = [f"video{n:06d}" for n in range(1, 6)]


class PerVideo(Fake):
    """영상마다 다른 오류를 낼 수 있는 가짜 추출기."""

    def __init__(self, errors=None):
        super().__init__("transcript_api")
        self.errors = errors or {}
        self.seen = []

    def list_tracks(self, video_id):
        self.seen.append(video_id)
        if video_id in self.errors:
            raise self.errors[video_id]
        return super().list_tracks(video_id)


@pytest.fixture(autouse=True)
def no_gap(monkeypatch):
    monkeypatch.setattr(config, "PLAYLIST_GAP_SEC", 0)


def make(tmp_path, errors=None):
    ext = PerVideo(errors)
    cache = Cache(tmp_path / "p.db")
    svc = TranscriptService(cache, ExtractorChain([ext]), lambda v: VideoMeta())
    listing = Playlist(PID, "영어 회화 30강", "영어 채널", 7, [PlaylistItem(v, f"{v} 강", 60) for v in IDS])
    calls = []
    pl = PlaylistService(cache, svc, lambda pid, limit: calls.append(pid) or listing)
    return pl, ext, calls


def run(pl, ids=IDS, job=None):
    job = job or Job("j", PID)
    return pl.fetch_batch(ids, JobReporter(job, threading.Lock())), job


def statuses(pl):
    return [i["status"] for i in pl.open(URL)["items"]]


def test_parse_skips_hidden_and_duplicates():
    entry = lambda vid, title, dur=10: {"id": vid, "title": title, "duration": dur}
    p = parse_playlist(PID, {"title": "T", "uploader": "C", "playlist_count": 9, "entries": [
        entry(IDS[0], "하나"), entry(IDS[1], "[Private video]", None), entry(IDS[0], "하나"), entry(IDS[2], "셋", None), None,
    ]})
    assert [i.video_id for i in p.items] == [IDS[0], IDS[2]] and p.total == 9 and p.items[1].duration_sec == 0
    with pytest.raises(PlaylistUnavailableError):
        parse_playlist(PID, {"entries": []})


def test_listing_is_cached_until_refresh(tmp_path):
    pl, _, calls = make(tmp_path)
    pl.open(URL); pl.open(URL)
    assert len(calls) == 1
    pl.open(URL, force_refresh=True)
    assert len(calls) == 2


def test_batch_fetches_all_and_skips_cached(tmp_path):
    pl, ext, _ = make(tmp_path)
    pl.service.transcript(IDS[1])
    ext.seen.clear()
    out, job = run(pl)
    assert out["fetched"] == 4 and out["stopped"] is None and IDS[1] not in ext.seen
    assert all(i["status"] == "done" for i in job.items.values()) and statuses(pl) == ["done"] * 5


def test_no_captions_is_remembered_and_does_not_stop(tmp_path):
    pl, _, _ = make(tmp_path, {IDS[1]: NoTranscriptError()})
    out, _ = run(pl)
    assert (out["fetched"], out["failed"], out["stopped"]) == (4, 1, None)
    item = pl.open(URL)["items"][1]
    assert item["status"] == "failed" and item["error"]["code"] == "no_transcript"


def test_blocked_stops_immediately_then_resumes(tmp_path):
    pl, ext, _ = make(tmp_path, {IDS[2]: BlockedError()})
    out, _ = run(pl)
    assert out["stopped"] == "blocked" and out["remaining"] == 3 and out["error"]["code"] == "blocked"
    assert ext.seen == IDS[:3]  # 막힌 뒤에는 더 요청하지 않는다
    assert statuses(pl) == ["done", "done", "none", "none", "none"]
    ext.errors.clear(); ext.seen.clear()
    out, _ = run(pl)
    assert out["fetched"] == 3 and ext.seen == IDS[2:]


def test_repeated_unknown_failures_stop(tmp_path):
    pl, ext, _ = make(tmp_path, {v: AppError() for v in IDS})
    out, _ = run(pl)
    assert out["stopped"] == "errors" and len(ext.seen) == 3
    assert statuses(pl) == ["none"] * 5  # 일시적 오류는 기억하지 않는다


def test_cancel_before_next_video(tmp_path):
    pl, ext, _ = make(tmp_path)
    job = Job("j", PID)
    job.cancel.set()
    out, _ = run(pl, job=job)
    assert out["stopped"] == "cancelled" and ext.seen == []


def test_export_keeps_playlist_order_and_numbers(tmp_path):
    pl, _, _ = make(tmp_path)
    pl.open(URL)
    with pytest.raises(NotCachedError):
        pl.transcripts(PID)
    pl.service.transcript(IDS[3]); pl.service.transcript(IDS[0])
    playlist, ts = pl.transcripts(PID)
    md = playlist_md(playlist, ts)
    assert md.startswith("# 영어 회화 30강") and "7편 중 2편" in md
    assert md.index("## 1. 제목") < md.index("## 4. 제목") and md.count("\n# ") == 0
    txt = playlist_txt(playlist, ts)
    assert txt.index("1. 제목") < txt.index("4. 제목") and txt.count("안녕하세요.") == 2


def test_api_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main

    pl, _, _ = make(tmp_path)
    monkeypatch.setattr(main, "cache", pl.cache)
    monkeypatch.setattr(main, "playlists", pl)
    monkeypatch.setattr(main, "batch_jobs", JobManager())
    http = TestClient(main.app)

    assert http.post(f"/api/playlists/{PID}/fetch", json={"video_ids": IDS}).json()["error"]["code"] == "not_cached"
    opened = http.post("/api/playlist", json={"url": URL}).json()
    assert len(opened["playlist"]["items"]) == 5 and opened["job"] is None

    too_many = [f"v{n:010d}" for n in range(config.PLAYLIST_BATCH_MAX + 1)]
    assert http.post(f"/api/playlists/{PID}/fetch", json={"video_ids": too_many}).status_code == 422
    assert http.post(f"/api/playlists/{PID}/fetch", json={"video_ids": ["notinthelis"]}).status_code == 400

    job = http.post(f"/api/playlists/{PID}/fetch", json={"video_ids": IDS[:2]}).json()["job"]
    for _ in range(300):
        job = http.get(f"/api/jobs/{job['id']}").json()["job"]
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.01)
    assert job["status"] == "done" and job["result"]["fetched"] == 2
    assert http.get("/api/playlists").json()["items"][0] == {
        "playlist_id": PID, "title": "영어 회화 30강", "total": 7, "done": 2}
    res = http.get(f"/api/playlists/{PID}/export?format=md")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    assert http.post("/api/jobs/missing/cancel").status_code == 404


def test_cancel_running_job_and_active_lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PLAYLIST_GAP_SEC", 30)  # 첫 편 뒤 긴 대기 중에 중지
    pl, ext, _ = make(tmp_path)
    jobs = JobManager()
    job = jobs.submit(PID, lambda r: pl.fetch_batch(IDS, r))
    end = time.time() + 3
    while time.time() < end and jobs.snapshot(job.id)["items"].get(IDS[0], {}).get("status") != "done":
        time.sleep(0.01)
    assert jobs.active(PID)["id"] == job.id
    jobs.cancel(job.id)
    while time.time() < end and jobs.active(PID):
        time.sleep(0.01)
    snap = jobs.snapshot(job.id)
    assert snap["status"] == "done" and snap["result"]["stopped"] == "cancelled" and len(ext.seen) == 1
