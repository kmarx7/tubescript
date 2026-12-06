"""2순위 추출기: yt-dlp. 메타데이터(제목·채널·길이)도 제공한다."""
from __future__ import annotations

import json
import shutil
from collections import OrderedDict
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from app.errors import (
    AppError,
    BlockedError,
    LanguageNotAvailableError,
    NoTranscriptError,
    ParseError,
    RestrictedVideoError,
    VideoUnavailableError,
)
from app.extractors.base import throttle
from app.models import RawTranscript, Segment, TrackInfo, VideoMeta

_INFO_CACHE_SIZE = 16


class _QuietLogger:
    """yt-dlp 출력이 콘솔을 어지럽히지 않게 하고, 경고는 모아 둔다."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...

    def warning(self, msg: str) -> None:
        self.warnings.append(msg)

    def error(self, msg: str) -> None:
        self.warnings.append(msg)


class YtDlpExtractor:
    name = "ytdlp"

    def __init__(self) -> None:
        # list_tracks → fetch 사이에 같은 영상을 두 번 조회하지 않도록 작은 메모리 캐시
        self._info: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def is_available(self) -> tuple[bool, str]:
        try:
            ver = version("yt-dlp")
        except PackageNotFoundError:
            return False, "yt-dlp가 설치되어 있지 않습니다."
        if not (shutil.which("deno") or shutil.which("node")):
            return True, f"{ver} (JS 런타임 없음: 일부 영상 실패 가능)"
        return True, ver

    def meta(self, video_id: str) -> VideoMeta | None:
        info = self._info.get(video_id)
        if not info:
            return None
        return VideoMeta(
            title=info.get("title") or "",
            channel=info.get("channel") or info.get("uploader") or "",
            duration_sec=int(info.get("duration") or 0),
        )

    def list_tracks(self, video_id: str) -> list[TrackInfo]:
        info = self._extract(video_id)
        return [track for track, _ in _tracks_with_urls(info)]

    def fetch(self, video_id: str, track: TrackInfo) -> RawTranscript:
        info = self._extract(video_id)
        pairs = _tracks_with_urls(info)
        url = next(
            (u for t, u in pairs if t.language == track.language and t.is_generated == track.is_generated),
            None,
        )
        if url is None:
            raise LanguageNotAvailableError(track.language, sorted({t.language for t, _ in pairs}))
        throttle.wait()
        try:
            with yt_dlp.YoutubeDL(_options(_QuietLogger())) as ydl:
                data = json.loads(ydl.urlopen(url).read().decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ParseError(detail=f"json3 파싱 실패: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc
        segments = parse_json3(data)
        if not segments:
            raise ParseError(detail="자막 파일에 텍스트가 없습니다.")
        return RawTranscript(video_id, track, segments, self.name, self.meta(video_id) or VideoMeta())

    def _extract(self, video_id: str) -> dict[str, Any]:
        if video_id in self._info:
            self._info.move_to_end(video_id)
            return self._info[video_id]
        throttle.wait()
        logger = _QuietLogger()
        try:
            with yt_dlp.YoutubeDL(_options(logger)) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc
        if not isinstance(info, dict):
            raise ParseError(detail="yt-dlp가 영상 정보를 돌려주지 않았습니다.")
        self._info[video_id] = info
        while len(self._info) > _INFO_CACHE_SIZE:
            self._info.popitem(last=False)
        return info


def _options(logger: _QuietLogger) -> dict[str, Any]:
    return {
        "skip_download": True,
        "quiet": True,
        "no_warnings": False,
        "logger": logger,
        "noplaylist": True,
        "socket_timeout": 20,
    }


def _json3_url(formats: list[dict[str, Any]]) -> str | None:
    return next((f["url"] for f in formats if f.get("ext") == "json3" and f.get("url")), None)


def _tracks_with_urls(info: dict[str, Any]) -> list[tuple[TrackInfo, str]]:
    """수동 자막 + 원어 자동 자막만. 자동 번역(tlang=) 트랙은 v1에서 제외한다."""
    result: list[tuple[TrackInfo, str]] = []
    for lang, formats in (info.get("subtitles") or {}).items():
        if lang == "live_chat":
            continue
        url = _json3_url(formats)
        if url:
            name = (formats[0].get("name") or lang) if formats else lang
            result.append((TrackInfo(lang, name, False), url))

    auto: dict[str, tuple[TrackInfo, str]] = {}
    for lang, formats in (info.get("automatic_captions") or {}).items():
        url = _json3_url(formats)
        if not url or "tlang=" in url:
            continue
        base = lang.removesuffix("-orig")
        name = (formats[0].get("name") or base).replace(" (Original)", "")
        # "en"과 "en-orig"가 둘 다 오면 원본(-orig)을 우선한다
        if base not in auto or lang.endswith("-orig"):
            auto[base] = (TrackInfo(base, f"{name} (auto-generated)", True), url)
    result.extend(auto.values())
    if not result:
        raise NoTranscriptError(detail="yt-dlp: subtitles/automatic_captions 모두 비어 있음")
    return result


def parse_json3(data: dict[str, Any]) -> list[Segment]:
    segments: list[Segment] = []
    for event in data.get("events") or []:
        segs = event.get("segs")
        if not segs:
            continue
        text = "".join(s.get("utf8", "") for s in segs).strip()
        if not text:
            continue  # 자동 자막의 줄바꿈 전용 append 이벤트
        start = event.get("tStartMs", 0) / 1000
        duration = event.get("dDurationMs", 0) / 1000
        segments.append(Segment(round(start, 3), round(duration, 3), text))
    return segments


def _translate(exc: Exception) -> AppError:
    msg = str(exc)
    low = msg.lower()
    detail = f"{type(exc).__name__}: {msg[:500]}"
    if "429" in low or "too many requests" in low or "not a bot" in low or "po token" in low:
        return BlockedError(detail=detail)
    if "confirm your age" in low or "age-restricted" in low or "members-only" in low or "join this channel" in low:
        return RestrictedVideoError(detail=detail)
    if "private video" in low or "video unavailable" in low or "removed" in low or "does not exist" in low:
        return VideoUnavailableError(detail=detail)
    if isinstance(exc, DownloadError):
        return AppError(detail=detail)
    return AppError(detail=detail)
