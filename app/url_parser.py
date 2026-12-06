"""YouTube URL → video_id 변환."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from app.errors import InvalidUrlError, PlaylistNotSupportedError

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
_PATH_PREFIXES = ("shorts", "live", "embed", "v")


def is_video_id(value: str) -> bool:
    return bool(_ID_RE.match(value))


def parse_video_id(raw: str) -> str:
    """사용자 입력을 11자 video_id로 바꾼다. 실패하면 InvalidUrlError."""
    text = (raw or "").strip()
    if not text:
        raise InvalidUrlError("URL이 비어 있습니다.")
    if is_video_id(text):
        return text

    url = _normalize_scheme(text)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if host in _SHORT_HOSTS:
        return _validated(parsed.path.strip("/").split("/")[0], raw)
    if host in _YOUTUBE_HOSTS:
        return _from_youtube_url(parsed, raw)
    raise InvalidUrlError(f"YouTube 주소가 아닙니다: {raw}")


def _normalize_scheme(text: str) -> str:
    if text.startswith("//"):
        return "https:" + text
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        return "https://" + text
    return text


def _from_youtube_url(parsed, raw: str) -> str:
    query = parse_qs(parsed.query)
    segments = [s for s in parsed.path.split("/") if s]

    if segments and segments[0] == "watch":
        ids = query.get("v")
        if ids:
            return _validated(ids[0], raw)
        raise InvalidUrlError(f"URL에 영상 ID(v=)가 없습니다: {raw}")

    if len(segments) >= 2 and segments[0] in _PATH_PREFIXES:
        return _validated(segments[1], raw)

    if segments and segments[0] == "playlist":
        raise PlaylistNotSupportedError()

    raise InvalidUrlError(f"지원하지 않는 YouTube 주소 형식입니다: {raw}")


def _validated(candidate: str, raw: str) -> str:
    if is_video_id(candidate):
        return candidate
    raise InvalidUrlError(f"영상 ID 형식이 올바르지 않습니다: {raw}")
