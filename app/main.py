"""FastAPI 앱: API 라우터와 정적 UI 서빙. 127.0.0.1 전용."""
from __future__ import annotations

import logging
import platform
from logging.handlers import RotatingFileHandler
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.cache import Cache
from app.errors import AppError
from app.extractors.oembed import fetch_oembed
from app.extractors.registry import build_chain
from app.extractors.whisper import WhisperTranscriber
from app.formatters import FORMATS, filename, render
from app.jobs import JobManager
from app.service import TranscriptService
from app.track_select import original_language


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
    return {"job": jobs.snapshot(job_id)}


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
