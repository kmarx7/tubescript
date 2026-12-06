"""YouTube oEmbed로 제목·채널만 보충한다. 실패해도 조용히 빈 값을 돌려준다."""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

from app.extractors.base import throttle
from app.models import VideoMeta

log = logging.getLogger("yt_insight.oembed")


def fetch_oembed(video_id: str, timeout: float = 5.0) -> VideoMeta:
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode({"url": watch_url, "format": "json"})
    throttle.wait()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - 고정 https URL
            data = json.loads(resp.read().decode("utf-8"))
        return VideoMeta(title=data.get("title", ""), channel=data.get("author_name", ""))
    except Exception as exc:  # noqa: BLE001 - 메타데이터 실패는 자막 추출을 막지 않는다
        log.warning("oembed %s failed: %s", video_id, exc)
        return VideoMeta()
