"""YouTube URL → video_id 변환."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from app.errors import InvalidUrlError, IsPlaylistError, PlaylistUnavailableError

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_LIST_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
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


def parse_playlist_id(raw: str) -> str:
    """재생목록 주소(또는 list=가 붙은 영상 주소)에서 목록 ID를 꺼낸다."""
    parsed = urlparse(_normalize_scheme((raw or "").strip()))
    host = (parsed.hostname or "").lower()
    ids = parse_qs(parsed.query).get("list") if host in _YOUTUBE_HOSTS | _SHORT_HOSTS else None
    if not ids:
        raise InvalidUrlError(f"재생목록 주소가 아닙니다: {raw}")
    if ids[0] in ("WL", "LL"):
        raise PlaylistUnavailableError("'나중에 볼 동영상'과 '좋아요 표시한 동영상'은 로그인이 필요해서 열 수 없습니다.")
    if ids[0].startswith("RD"):
        raise PlaylistUnavailableError("YouTube가 자동으로 만드는 믹스는 목록이 계속 바뀌어서 지원하지 않습니다.")
    if not _LIST_RE.match(ids[0]):
        raise InvalidUrlError(f"재생목록 ID 형식이 올바르지 않습니다: {raw}")
    return ids[0]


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
        raise IsPlaylistError()

    raise InvalidUrlError(f"지원하지 않는 YouTube 주소 형식입니다: {raw}")


def _validated(candidate: str, raw: str) -> str:
    if is_video_id(candidate):
        return candidate
    raise InvalidUrlError(f"영상 ID 형식이 올바르지 않습니다: {raw}")
