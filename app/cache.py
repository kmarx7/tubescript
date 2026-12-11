"""SQLite 캐시: 자막 결과와 트랙 목록."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.models import Playlist, Transcript, TrackInfo, VideoMeta

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transcripts (
    video_id     TEXT NOT NULL,
    language     TEXT NOT NULL,
    is_generated INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (video_id, language, is_generated)
);
CREATE INDEX IF NOT EXISTS idx_transcripts_fetched ON transcripts(fetched_at DESC);
CREATE TABLE IF NOT EXISTS notes (
    video_id     TEXT NOT NULL,
    language     TEXT NOT NULL,
    is_generated INTEGER NOT NULL,
    kind         TEXT NOT NULL,
    writer       TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (video_id, language, is_generated, kind, writer)
);
CREATE TABLE IF NOT EXISTS chats (
    video_id     TEXT NOT NULL,
    language     TEXT NOT NULL,
    is_generated INTEGER NOT NULL,
    kind         TEXT NOT NULL,
    writer       TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (video_id, language, is_generated, kind, writer)
);
CREATE TABLE IF NOT EXISTS tracks (
    video_id     TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    fetched_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlists (
    playlist_id  TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    fetched_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fetch_errors (
    video_id TEXT PRIMARY KEY,
    code     TEXT NOT NULL,
    message  TEXT NOT NULL
);
"""


class Cache:
    def __init__(self, db_path: Path, tracks_ttl: timedelta = timedelta(hours=24)) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._tracks_ttl = tracks_ttl
        with self._lock:
            if self._has_old_notes():
                self._conn.execute("ALTER TABLE notes RENAME TO notes_old")
            self._conn.executescript(_SCHEMA)
            self._move_old_notes()

    def _has_old_notes(self) -> bool:
        columns = [r["name"] for r in self._conn.execute("PRAGMA table_info(notes)")]
        return bool(columns) and "writer" not in columns

    def _move_old_notes(self) -> None:
        """AI를 고를 수 있기 전에 만든 노트는 모두 Claude가 썼다. 중간에 꺼져도 다음 실행 때 이어서 옮긴다."""
        if not self._conn.execute("SELECT 1 FROM sqlite_master WHERE name='notes_old'").fetchone():
            return
        with self._conn:
            self._conn.execute(
                """INSERT OR IGNORE INTO notes
                   SELECT video_id, language, is_generated, kind, 'claude',
                          json_set(payload_json, '$.writer', 'claude'), created_at FROM notes_old"""
            )
            self._conn.execute("DROP TABLE notes_old")

    # ── 자막 ──────────────────────────────────────────────

    def get(self, video_id: str, language: str, is_generated: bool) -> Transcript | None:
        row = self._one(
            "SELECT payload_json FROM transcripts WHERE video_id=? AND language=? AND is_generated=?",
            (video_id, language, int(is_generated)),
        )
        return Transcript.from_dict(json.loads(row["payload_json"])) if row else None

    def latest(self, video_id: str, language: str | None = None) -> Transcript | None:
        """내보내기용: 해당 영상(·언어)의 가장 최근 결과."""
        sql = "SELECT payload_json FROM transcripts WHERE video_id=?"
        args: tuple = (video_id,)
        if language:
            sql += " AND language=?"
            args += (language,)
        row = self._one(sql + " ORDER BY fetched_at DESC LIMIT 1", args)
        return Transcript.from_dict(json.loads(row["payload_json"])) if row else None

    def latest_by_extractor(self, video_id: str, extractor: str) -> Transcript | None:
        """특정 추출기(예: 음성 인식)로 만든 가장 최근 결과."""
        row = self._one(
            """SELECT payload_json FROM transcripts
               WHERE video_id=? AND json_extract(payload_json, '$.extractor')=?
               ORDER BY fetched_at DESC LIMIT 1""",
            (video_id, extractor),
        )
        return Transcript.from_dict(json.loads(row["payload_json"])) if row else None

    def put(self, t: Transcript) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO transcripts VALUES (?, ?, ?, ?, ?)",
                (t.video_id, t.language, int(t.is_generated), json.dumps(t.to_dict(), ensure_ascii=False), t.fetched_at),
            )
            self._conn.commit()

    def history(self, limit: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT video_id, language, is_generated, fetched_at,
                          json_extract(payload_json, '$.title') AS title,
                          json_extract(payload_json, '$.channel') AS channel,
                          json_extract(payload_json, '$.extractor') AS extractor
                   FROM transcripts ORDER BY fetched_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [{**dict(r), "is_generated": bool(r["is_generated"])} for r in rows]

    # ── 노트 (v3) ─────────────────────────────────────────

    def get_note(self, video_id: str, language: str, is_generated: bool, kind: str, writer: str) -> dict | None:
        row = self._one(
            "SELECT payload_json FROM notes WHERE video_id=? AND language=? AND is_generated=? AND kind=? AND writer=?",
            (video_id, language, int(is_generated), kind, writer),
        )
        return json.loads(row["payload_json"]) if row else None

    def notes_for(self, video_id: str, language: str, is_generated: bool) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM notes WHERE video_id=? AND language=? AND is_generated=? ORDER BY created_at",
                (video_id, language, int(is_generated)),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def put_note(self, note: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO notes VALUES (?, ?, ?, ?, ?, ?, ?)",
                (note["video_id"], note["language"], int(note["is_generated"]), note["kind"], note["writer"],
                 json.dumps(note, ensure_ascii=False), note["created_at"]),
            )
            self._conn.commit()

    # ── 노트 대화 (v3) ──────────────────────────────────────
    # 키는 노트와 같다: (영상, 언어, 자동 여부, 노트 종류, AI)

    def get_chat(self, key: tuple) -> list[dict]:
        row = self._one(
            "SELECT payload_json FROM chats WHERE video_id=? AND language=? AND is_generated=? AND kind=? AND writer=?",
            _note_key(key),
        )
        return json.loads(row["payload_json"]) if row else []

    def put_chat(self, key: tuple, messages: list[dict]) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._write(
            "INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?, ?, ?, ?)",
            (*_note_key(key), json.dumps(messages, ensure_ascii=False), now),
        )

    def delete_chat(self, key: tuple) -> None:
        self._write(
            "DELETE FROM chats WHERE video_id=? AND language=? AND is_generated=? AND kind=? AND writer=?",
            _note_key(key),
        )

    # ── 트랙 목록 (YouTube 재요청을 줄이기 위해) ─────────────────

    def get_tracks(self, video_id: str) -> tuple[list[TrackInfo], VideoMeta] | None:
        row = self._one("SELECT payload_json, fetched_at FROM tracks WHERE video_id=?", (video_id,))
        if not row:
            return None
        if datetime.now(timezone.utc) - datetime.fromisoformat(row["fetched_at"]) > self._tracks_ttl:
            return None
        data = json.loads(row["payload_json"])
        return [TrackInfo(**t) for t in data["tracks"]], VideoMeta(**data["meta"])

    def put_tracks(self, video_id: str, tracks: list[TrackInfo], meta: VideoMeta) -> None:
        payload = {"tracks": [t.to_dict() for t in tracks], "meta": meta.__dict__}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO tracks VALUES (?, ?, ?)",
                (video_id, json.dumps(payload, ensure_ascii=False), now),
            )
            self._conn.commit()

    # ── 재생목록 (v2) ──────────────────────────────────────

    def get_playlist(self, playlist_id: str) -> Playlist | None:
        row = self._one("SELECT payload_json FROM playlists WHERE playlist_id=?", (playlist_id,))
        return Playlist.from_dict(json.loads(row["payload_json"])) if row else None

    def put_playlist(self, playlist: Playlist) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._write(
            "INSERT OR REPLACE INTO playlists VALUES (?, ?, ?)",
            (playlist.playlist_id, json.dumps(playlist.to_dict(), ensure_ascii=False), now),
        )

    def playlists(self, limit: int) -> list[Playlist]:
        rows = self._all("SELECT payload_json FROM playlists ORDER BY fetched_at DESC LIMIT ?", (limit,))
        return [Playlist.from_dict(json.loads(r["payload_json"])) for r in rows]

    def saved_tracks(self, video_id: str) -> list[tuple[str, bool]]:
        rows = self._all(
            "SELECT language, is_generated FROM transcripts WHERE video_id=? ORDER BY fetched_at DESC", (video_id,)
        )
        return [(r["language"], bool(r["is_generated"])) for r in rows]

    def cached_video_ids(self, video_ids: list[str]) -> set[str]:
        marks = ",".join("?" * len(video_ids))
        rows = self._all(f"SELECT DISTINCT video_id FROM transcripts WHERE video_id IN ({marks})", tuple(video_ids))
        return {r["video_id"] for r in rows}

    def fetch_errors(self, video_ids: list[str]) -> dict[str, dict]:
        marks = ",".join("?" * len(video_ids))
        rows = self._all(f"SELECT * FROM fetch_errors WHERE video_id IN ({marks})", tuple(video_ids))
        return {r["video_id"]: {"code": r["code"], "message": r["message"]} for r in rows}

    def put_fetch_error(self, video_id: str, code: str, message: str) -> None:
        self._write("INSERT OR REPLACE INTO fetch_errors VALUES (?, ?, ?)", (video_id, code, message))

    def _write(self, sql: str, args: tuple) -> None:
        with self._lock:
            self._conn.execute(sql, args)
            self._conn.commit()

    def _all(self, sql: str, args: tuple) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _one(self, sql: str, args: tuple) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()


def _note_key(key: tuple) -> tuple:
    video_id, language, is_generated, kind, writer = key
    return (video_id, language, int(is_generated), kind, writer)
