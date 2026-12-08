"""재생목록 읽기 (v2): yt-dlp로 영상 목록만 가져온다. 영상마다 따로 요청하지 않는다."""
from __future__ import annotations

from typing import Any

import yt_dlp

from app.errors import BlockedError, ParseError, PlaylistUnavailableError
from app.extractors.base import throttle
from app.extractors.ytdlp import _options, _QuietLogger, _translate
from app.models import Playlist, PlaylistItem

_HIDDEN_TITLES = {"[Private video]", "[Deleted video]"}


def fetch_playlist(playlist_id: str, limit: int) -> Playlist:
    """앞에서부터 limit편까지의 목록."""
    opts = {
        **_options(_QuietLogger()),
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "playlistend": limit,
    }
    throttle.wait()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    except Exception as exc:  # noqa: BLE001
        err = _translate(exc)
        if isinstance(err, BlockedError):
            raise err from exc
        if "does not exist" in str(exc).lower() or "private" in str(exc).lower():
            raise PlaylistUnavailableError(detail=err.detail) from exc
        raise err from exc
    if not isinstance(info, dict):
        raise ParseError(detail="yt-dlp가 재생목록 정보를 돌려주지 않았습니다.")
    return parse_playlist(playlist_id, info)


def parse_playlist(playlist_id: str, info: dict[str, Any]) -> Playlist:
    items: dict[str, PlaylistItem] = {}  # 같은 영상이 두 번 든 목록은 한 번만
    for entry in info.get("entries") or []:
        video_id = (entry or {}).get("id") or ""
        title = (entry or {}).get("title") or ""
        if len(video_id) != 11 or title in _HIDDEN_TITLES or video_id in items:
            continue
        items[video_id] = PlaylistItem(video_id, title, int(entry.get("duration") or 0))
    if not items:
        raise PlaylistUnavailableError(detail="목록에 볼 수 있는 영상이 없습니다.")
    return Playlist(
        playlist_id=playlist_id,
        title=info.get("title") or playlist_id,
        channel=info.get("channel") or info.get("uploader") or "",
        total=max(int(info.get("playlist_count") or 0), len(items)),
        items=list(items.values()),
    )
