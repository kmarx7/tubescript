"""재생목록 유스케이스 (v2): 목록 보기, 여러 편 천천히 가져오기, 하나로 묶어 내보내기.

진행 상태는 따로 저장하지 않는다. 자막 캐시에 있으면 '가져옴'이므로,
중간에 멈추거나 서버를 다시 켜도 남은 영상만 이어서 가져온다.
"""
from __future__ import annotations

import logging
import random
from typing import Callable

from app import config
from app.cache import Cache
from app.errors import AppError, BlockedError, InvalidUrlError, NotCachedError
from app.jobs import JobReporter
from app.models import Playlist, TrackInfo, Transcript
from app.service import TranscriptService
from app.track_select import select_track
from app.url_parser import parse_playlist_id

log = logging.getLogger("yt_insight.playlist")

# 다시 요청해도 결과가 같은 오류: 기억해 두고 기본 선택에서 뺀다
PERMANENT_CODES = {"no_transcript", "video_unavailable", "restricted_video"}
# 원인 모를 실패가 이만큼 이어지면 멈춘다 (인터넷 끊김, YouTube 구조 변경 등)
MAX_CONSECUTIVE_FAILURES = 3


class PlaylistService:
    def __init__(
        self, cache: Cache, service: TranscriptService, fetch: Callable[[str, int], Playlist]
    ) -> None:
        self.cache = cache
        self.service = service
        self._fetch = fetch

    def open(self, url: str, force_refresh: bool = False) -> dict:
        playlist_id = parse_playlist_id(url)
        playlist = None if force_refresh else self.cache.get_playlist(playlist_id)
        if playlist is None:
            with self.service.youtube_lock:
                playlist = self._fetch(playlist_id, config.PLAYLIST_MAX_ITEMS)
            self.cache.put_playlist(playlist)
            log.info("playlist %s items=%d total=%d", playlist_id, len(playlist.items), playlist.total)
        return self.view(playlist)

    def view(self, playlist: Playlist) -> dict:
        """목록 + 영상별 상태 (done | failed | none)."""
        ids = [i.video_id for i in playlist.items]
        done, errors = self.cache.cached_video_ids(ids), self.cache.fetch_errors(ids)
        data = playlist.to_dict()
        for item in data["items"]:
            vid = item["video_id"]
            error = None if vid in done else errors.get(vid)
            item["status"] = "done" if vid in done else "failed" if error else "none"
            item["error"] = error
        data["url"] = f"https://www.youtube.com/playlist?list={playlist.playlist_id}"
        return data

    def check_batch(self, playlist_id: str, video_ids: list[str]) -> list[str]:
        """요청한 영상이 이 목록에 있는지 확인하고 목록 순서대로 정렬한다."""
        wanted = set(video_ids)
        ordered = [i.video_id for i in self._saved(playlist_id).items if i.video_id in wanted]
        if not ordered:
            raise InvalidUrlError("재생목록에 없는 영상입니다.")
        return ordered

    def fetch_batch(self, video_ids: list[str], reporter: JobReporter) -> dict:
        """백그라운드 작업 본문. 한 편씩 간격을 두고 가져오고, 막히면 바로 멈춘다."""
        reporter.stage("fetching")
        cached = self.cache.cached_video_ids(video_ids)
        for vid in video_ids:
            reporter.item(vid, "done" if vid in cached else "queued")
        todo = [v for v in video_ids if v not in cached]
        fetched = failed = streak = 0
        stopped: str | None = None
        error: dict | None = None
        for n, vid in enumerate(todo):
            # 첫 편은 바로, 다음부터는 쉬었다가 (사람이 보는 속도에 가깝게 조금씩 다르게)
            gap = config.PLAYLIST_GAP_SEC * random.uniform(1.0, 1.6) if n else 0
            if reporter.wait(gap):
                stopped = "cancelled"
                break
            reporter.item(vid, "fetching")
            try:
                self.service.transcript(vid)
            except Exception as exc:  # noqa: BLE001 - 한 편의 실패로 전체를 버리지 않는다
                err = exc if isinstance(exc, AppError) else AppError(detail=f"{type(exc).__name__}: {exc}")
                log.warning("batch %s failed: %s %s", vid, err.code, err.detail)
                if err.code == BlockedError.code:
                    reporter.item(vid, "none")
                    stopped, error = "blocked", err.to_dict()
                    break
                failed += 1
                reporter.item(vid, "failed", {"code": err.code, "message": err.message})
                if err.code in PERMANENT_CODES:
                    self.cache.put_fetch_error(vid, err.code, err.message)
                    streak = 0
                else:
                    streak += 1
                    if streak >= MAX_CONSECUTIVE_FAILURES:
                        stopped, error = "errors", err.to_dict()
                        break
            else:
                fetched += 1
                streak = 0
                reporter.item(vid, "done")
            reporter.progress((n + 1) / len(todo))
        remaining = len(todo) - fetched - failed
        log.info("batch end fetched=%d failed=%d remaining=%d stopped=%s", fetched, failed, remaining, stopped)
        return {"fetched": fetched, "failed": failed, "remaining": remaining, "stopped": stopped, "error": error}

    def transcripts(self, playlist_id: str) -> tuple[Playlist, list[Transcript]]:
        """내보내기용: 가져온 자막을 목록 순서대로."""
        playlist = self._saved(playlist_id)
        found = [t for t in (self._best(i.video_id) for i in playlist.items) if t]
        if not found:
            raise NotCachedError("아직 가져온 영상이 없습니다. 먼저 영상을 가져온 뒤 내려받으세요.")
        return playlist, found

    def _best(self, video_id: str) -> Transcript | None:
        """한 영상에 자막이 여러 개 저장돼 있으면 평소 자동 선택과 같은 규칙으로 고른다."""
        saved = [TrackInfo(lang, lang, gen) for lang, gen in self.cache.saved_tracks(video_id)]
        if not saved:
            return None
        track = select_track(saved, config.LANGUAGE_PRIORITY)
        return self.cache.get(video_id, track.language, track.is_generated)

    def _saved(self, playlist_id: str) -> Playlist:
        playlist = self.cache.get_playlist(playlist_id)
        if playlist is None:
            raise NotCachedError("먼저 재생목록을 여세요.")
        return playlist
