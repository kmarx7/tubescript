"""FastAPI 앱: API 라우터와 정적 UI 서빙. 127.0.0.1 전용."""
from __future__ import annotations

import logging
import platform
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.cache import Cache
from app.chat import append_to_note, ask, message
from app.errors import AppError, BadRequestError, NotCachedError
from app.extractors.oembed import fetch_oembed
from app.extractors.playlist import fetch_playlist
from app.extractors.registry import build_chain
from app.extractors.whisper import WhisperTranscriber
from app.formatters import FORMATS, filename, playlist_md, playlist_txt, render
from app.jobs import JobManager, JobReporter
from app.notes import NOTE_KINDS, kind_label, write_note
from app.playlist import PlaylistService
from app.service import TranscriptService
from app.track_select import original_language
from app.writers import build_writers


def _setup_logging() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("yt_insight")
    if root.handlers:
        return
    handler = RotatingFileHandler(config.LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)


_setup_logging()
log = logging.getLogger("yt_insight.api")

app = FastAPI(title="yt-insight", docs_url=None, redoc_url=None)
chain = build_chain()
cache = Cache(config.DB_PATH)
transcriber = WhisperTranscriber(config.WHISPER_MODEL, config.WHISPER_MAX_DURATION_SEC)
service = TranscriptService(cache, chain, fetch_oembed, transcriber)
jobs = JobManager(keep=config.JOB_HISTORY_LIMIT)
writers = build_writers()
# 노트는 음성 인식과 다른 줄에서 돈다 (서로 기다리지 않게)
note_jobs = JobManager(keep=config.JOB_HISTORY_LIMIT)
playlists = PlaylistService(cache, service, fetch_playlist)
batch_jobs = JobManager(keep=config.JOB_HISTORY_LIMIT)
# 대화는 노트 만들기를 기다리지 않게 따로 돈다
chat_jobs = JobManager(keep=config.JOB_HISTORY_LIMIT)


class TracksRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    force_refresh: bool = False


class TranscriptRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    language: str | None = Field(default=None, max_length=20)
    is_generated: bool | None = None
    force_refresh: bool = False


class TranscribeRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    # None = 자동 감지. 한국어 설명과 영어 예문이 섞인 강의는 "ko" 권장
    language: str | None = Field(default=None, pattern="^(ko|en)$")


class PlaylistRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    force_refresh: bool = False


class BatchRequest(BaseModel):
    video_ids: list[str] = Field(min_length=1, max_length=config.PLAYLIST_BATCH_MAX)


class NoteKey(BaseModel):
    video_id: str = Field(min_length=11, max_length=11)
    language: str = Field(min_length=1, max_length=20)
    is_generated: bool
    kind: str = Field(pattern="^(lecture|english)$")
    writer: str = Field(pattern="^(claude|chatgpt|gemini)$")

    def key(self) -> tuple:
        return (self.video_id, self.language, self.is_generated, self.kind, self.writer)


class ChatRequest(NoteKey):
    question: str = Field(min_length=1, max_length=2000)


class AppendRequest(NoteKey):
    index: int = Field(ge=0)  # 덧붙일 답의 위치 (대화 목록 안)


class NoteRequest(BaseModel):
    video_id: str = Field(min_length=11, max_length=11)
    language: str = Field(min_length=1, max_length=20)
    is_generated: bool
    kind: str = Field(pattern="^(lecture|english)$")
    writer: str = Field(default="claude", pattern="^(claude|chatgpt|gemini)$")
    force_refresh: bool = False


@app.exception_handler(AppError)
async def app_error_handler(request: Request, err: AppError) -> JSONResponse:
    log.warning("%s %s -> %s %s", request.method, request.url.path, err.code, err.detail)
    return JSONResponse(status_code=err.http_status, content={"error": err.to_dict()})


@app.exception_handler(Exception)
async def unknown_error_handler(request: Request, exc: Exception) -> JSONResponse:
    log.exception("%s %s unexpected error", request.method, request.url.path)
    err = AppError(detail=f"{type(exc).__name__}: {exc}")
    return JSONResponse(status_code=500, content={"error": err.to_dict()})


@app.post("/api/tracks")
def api_tracks(body: TracksRequest) -> dict:
    log.info("POST /api/tracks url=%s", body.url)
    listing = service.tracks(body.url, body.force_refresh)
    return {
        "video_id": listing.video_id,
        "url": f"https://www.youtube.com/watch?v={listing.video_id}",
        "title": listing.meta.title,
        "channel": listing.meta.channel,
        "duration_sec": listing.meta.duration_sec,
        "thumbnail": f"https://i.ytimg.com/vi/{listing.video_id}/hqdefault.jpg",
        "tracks": [t.to_dict() for t in listing.tracks],
        "default_track": listing.default.to_dict(),
        "original_language": original_language(listing.tracks),
        "cached": listing.cached,
    }


@app.post("/api/transcript")
def api_transcript(body: TranscriptRequest) -> dict:
    log.info("POST /api/transcript url=%s lang=%s gen=%s force=%s", body.url, body.language, body.is_generated, body.force_refresh)
    result = service.transcript(body.url, body.language, body.is_generated, body.force_refresh)
    return {
        "transcript": result.transcript.to_dict(),
        "tracks": [t.to_dict() for t in result.tracks],
        "cached": result.cached,
    }


@app.post("/api/transcribe", status_code=202)
def api_transcribe(body: TranscribeRequest) -> dict:
    """음성 인식 작업을 시작한다. 진행 상황은 /api/jobs/{id}로 확인한다."""
    log.info("POST /api/transcribe url=%s lang=%s", body.url, body.language)
    video_id = service.check_transcribable(body.url)
    job = jobs.submit(video_id, lambda reporter: service.transcribe(video_id, body.language, reporter))
    return {"job": jobs.snapshot(job.id)}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str) -> dict:
    manager = next((m for m in (note_jobs, batch_jobs, chat_jobs) if m.has(job_id)), jobs)
    return {"job": manager.snapshot(job_id)}


# ── 재생목록 (v2) ───────────────────────────────────────


@app.post("/api/playlist")
def api_playlist(body: PlaylistRequest) -> dict:
    """재생목록의 영상 목록과 영상별 상태."""
    log.info("POST /api/playlist url=%s force=%s", body.url, body.force_refresh)
    data = playlists.open(body.url, body.force_refresh)
    return {
        "playlist": data,
        "batch_max": config.PLAYLIST_BATCH_MAX,
        "job": batch_jobs.active(data["playlist_id"]),
    }


@app.get("/api/playlists")
def api_playlists() -> dict:
    """최근에 연 재생목록."""
    items = []
    for p in cache.playlists(config.HISTORY_LIMIT):
        done = cache.cached_video_ids([i.video_id for i in p.items])
        items.append({"playlist_id": p.playlist_id, "title": p.title, "total": p.total, "done": len(done)})
    return {"items": items}


@app.post("/api/playlists/{playlist_id}/fetch", status_code=202)
def api_fetch_batch(playlist_id: str, body: BatchRequest) -> dict:
    """고른 영상들의 자막을 차례로 가져오는 작업을 시작한다."""
    log.info("POST /api/playlists/%s/fetch count=%d", playlist_id, len(body.video_ids))
    video_ids = playlists.check_batch(playlist_id, body.video_ids)
    job = batch_jobs.submit(playlist_id, lambda reporter: playlists.fetch_batch(video_ids, reporter))
    return {"job": batch_jobs.snapshot(job.id)}


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_batch(job_id: str) -> dict:
    """재생목록 작업만 중지할 수 있다."""
    batch_jobs.cancel(job_id)
    return {"job": batch_jobs.snapshot(job_id)}


@app.get("/api/playlists/{playlist_id}/export")
def api_export_playlist(playlist_id: str, format: str = Query("md", pattern="^(md|txt)$")) -> Response:
    playlist, transcripts = playlists.transcripts(playlist_id)
    content = (playlist_md if format == "md" else playlist_txt)(playlist, transcripts)
    name = f"{_safe_name(playlist.title, playlist_id)}.{format}"
    return Response(
        content=content,
        media_type=FORMATS[format][1],
        headers={"Content-Disposition": f"attachment; filename=\"playlist.{format}\"; filename*=UTF-8''{quote(name)}"},
    )


def _safe_name(title: str, fallback: str) -> str:
    return "".join(c for c in title if c not in '\\/:*?"<>|').strip()[:60] or fallback


# ── 노트 (v3) ───────────────────────────────────────────


def _transcript_or_404(video_id: str, language: str, is_generated: bool):
    transcript = cache.get(video_id, language, is_generated)
    if transcript is None:
        raise NotCachedError()
    return transcript


@app.get("/api/writers")
def api_writers() -> dict:
    """노트를 쓸 수 있는 AI와 로그인 상태. 명령줄 도구를 실행하므로 몇 초 걸릴 수 있다."""
    with ThreadPoolExecutor(len(writers)) as pool:
        states = list(pool.map(lambda w: w.is_available(), writers.values()))
    return {
        "writers": [
            {"key": w.key, "label": w.label, "available": ok, "info": info,
             "login_command": w.login_command, "limits": w.limits}
            for w, (ok, info) in zip(writers.values(), states)
        ]
    }


@app.get("/api/notes/{video_id}")
def api_notes(video_id: str, language: str = Query(max_length=20), generated: bool = Query()) -> dict:
    """이 자막으로 만든 노트 목록."""
    return {
        "kinds": [{"kind": k, "label": kind_label(k)} for k in NOTE_KINDS],
        "notes": cache.notes_for(video_id, language, generated),
    }


@app.post("/api/notes", status_code=202)
def api_make_note(body: NoteRequest) -> dict:
    """노트를 만든다. 이미 있으면 바로 돌려주고, 없으면 작업을 시작한다."""
    log.info("POST /api/notes %s lang=%s gen=%s kind=%s writer=%s force=%s",
             body.video_id, body.language, body.is_generated, body.kind, body.writer, body.force_refresh)
    if not body.force_refresh:
        hit = cache.get_note(body.video_id, body.language, body.is_generated, body.kind, body.writer)
        if hit:
            return {"note": hit, "job": None}
    transcript = _transcript_or_404(body.video_id, body.language, body.is_generated)

    def work(reporter: JobReporter) -> dict:
        reporter.stage("writing")
        note = write_note(writers[body.writer], transcript, body.kind, reporter.text).to_dict()
        cache.put_note(note)
        return {"note": note}

    key = f"{body.video_id}|{body.language}|{int(body.is_generated)}|{body.kind}|{body.writer}"
    job = note_jobs.submit(key, work)
    return {"note": None, "job": note_jobs.snapshot(job.id)}


# ── 노트에 질문하기 ──────────────────────────────────────


def _note_or_404(key: tuple) -> dict:
    note = cache.get_note(*key)
    if note is None:
        raise NotCachedError("먼저 노트를 만든 뒤 질문하세요.")
    return note


@app.get("/api/chats/{video_id}")
def api_chat(
    video_id: str,
    language: str = Query(max_length=20),
    generated: bool = Query(),
    kind: str = Query(pattern="^(lecture|english)$"),
    writer: str = Query(pattern="^(claude|chatgpt|gemini)$"),
) -> dict:
    key = (video_id, language, generated, kind, writer)
    return {"messages": cache.get_chat(key), "job": chat_jobs.active("|".join(map(str, key)))}


@app.post("/api/chats", status_code=202)
def api_ask(body: ChatRequest) -> dict:
    """질문을 보낸다. 답은 작업으로 만들어지고, 끝나면 질문과 함께 저장된다."""
    key = body.key()
    log.info("POST /api/chats %s kind=%s writer=%s len=%d", body.video_id, body.kind, body.writer, len(body.question))
    note = _note_or_404(key)
    transcript = _transcript_or_404(body.video_id, body.language, body.is_generated)
    question = body.question.strip()

    def work(reporter: JobReporter) -> dict:
        reporter.stage("writing")
        history = cache.get_chat(key)
        answer = ask(writers[body.writer], transcript, note["markdown"], history, question, reporter.text)
        messages = [*cache.get_chat(key), message("user", question), message("assistant", answer)]
        cache.put_chat(key, messages)
        return {"messages": messages}

    job = chat_jobs.submit("|".join(map(str, key)), work)
    return {"job": chat_jobs.snapshot(job.id)}


@app.delete("/api/chats/{video_id}")
def api_clear_chat(
    video_id: str,
    language: str = Query(max_length=20),
    generated: bool = Query(),
    kind: str = Query(pattern="^(lecture|english)$"),
    writer: str = Query(pattern="^(claude|chatgpt|gemini)$"),
) -> dict:
    cache.delete_chat((video_id, language, generated, kind, writer))
    return {"messages": []}


@app.post("/api/chats/append")
def api_append_answer(body: AppendRequest) -> dict:
    """대화의 답 하나를 노트 끝에 덧붙인다."""
    key = body.key()
    note = _note_or_404(key)
    messages = cache.get_chat(key)
    if body.index >= len(messages) or messages[body.index]["role"] != "assistant" or body.index == 0:
        raise BadRequestError("덧붙일 답을 찾지 못했습니다.", detail=str(body.index))
    if messages[body.index].get("appended"):
        return {"note": note, "messages": messages}
    question, answer = messages[body.index - 1]["text"], messages[body.index]["text"]
    note = {**note, "markdown": append_to_note(note["markdown"], question, answer)}
    cache.put_note(note)
    messages[body.index] = {**messages[body.index], "appended": True}
    cache.put_chat(key, messages)
    return {"note": note, "messages": messages}


@app.get("/api/notes/{video_id}/export")
def api_export_note(
    video_id: str,
    language: str = Query(max_length=20),
    generated: bool = Query(),
    kind: str = Query(pattern="^(lecture|english)$"),
    writer: str = Query("claude", pattern="^(claude|chatgpt|gemini)$"),
) -> Response:
    note = cache.get_note(video_id, language, generated, kind, writer)
    if note is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "not_found", "message": "아직 만든 노트가 없습니다.", "detail": ""}},
        )
    transcript = cache.get(video_id, language, generated)
    title = (transcript.title if transcript else "") or video_id
    name = f"{_safe_name(title, video_id)} - {kind_label(kind)} ({writers[writer].label}).md"
    body = f"{note['markdown']}\n\n---\n출처: https://www.youtube.com/watch?v={video_id}\n"
    return Response(
        content=body,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"note.md\"; filename*=UTF-8''{quote(name)}"},
    )


@app.get("/api/export/{video_id}")
def api_export(
    video_id: str,
    format: str = Query("txt", pattern="^(txt|md|srt|json)$"),
    language: str | None = Query(None, max_length=20),
    generated: bool | None = Query(None),
) -> Response:
    transcript = (
        cache.get(video_id, language, generated)
        if language and generated is not None
        else cache.latest(video_id, language)
    )
    if transcript is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "not_cached", "message": "먼저 자막을 가져온 뒤 다운로드하세요.", "detail": ""}},
        )
    name = filename(transcript, format)
    return Response(
        content=render(transcript, format),
        media_type=FORMATS[format][1],
        headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"},
    )


@app.get("/api/history")
def api_history() -> dict:
    return {"items": cache.history(config.HISTORY_LIMIT)}


@app.get("/api/health")
def api_health() -> dict:
    extractors = []
    for e in chain.extractors:
        ok, info = e.is_available()
        extractors.append(
            {
                "name": e.name,
                "available": ok and e.name not in chain.force_fail,
                "version": info if ok else None,
                "note": "강제 실패 설정됨" if e.name in chain.force_fail else (None if ok else info),
            }
        )
    asr_ok, asr_info = transcriber.is_available()
    return {
        "status": "ok",
        "python": platform.python_version(),
        "extractors": extractors,
        "transcriber": {
            "name": transcriber.name,
            "available": asr_ok,
            "version": asr_info if asr_ok else None,
            "note": None if asr_ok else asr_info,
            "model": transcriber.model,
            "max_duration_min": config.WHISPER_MAX_DURATION_SEC // 60,
        },
        "language_priority": config.LANGUAGE_PRIORITY,
        "min_request_interval_sec": config.MIN_REQUEST_INTERVAL_SEC,
        "log_path": str(config.LOG_PATH),
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
