"""데이터 클래스. 추출기·후처리·포매터·캐시가 공유한다."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class TrackInfo:
    language: str          # 언어 코드 (예: "ko", "en", "en-US")
    language_name: str     # 표시용 이름 (예: "Korean", "English (auto-generated)")
    is_generated: bool     # 자동 생성 자막 여부

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Segment:
    start: float
    duration: float
    text: str


@dataclass(frozen=True)
class Paragraph:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class VideoMeta:
    title: str = ""
    channel: str = ""
    duration_sec: int = 0


@dataclass(frozen=True)
class RawTranscript:
    """추출기가 돌려주는 원본. 후처리 전 상태."""
    video_id: str
    track: TrackInfo
    segments: list[Segment]
    extractor: str
    meta: VideoMeta = field(default_factory=VideoMeta)


@dataclass(frozen=True)
class Transcript:
    """최종 결과. to_dict()가 CLAUDE.md 5.5의 JSON 스키마와 일치한다."""
    video_id: str
    url: str
    title: str
    channel: str
    duration_sec: int
    language: str
    is_generated: bool
    extractor: str
    fetched_at: str
    segments: list[Segment]
    paragraphs: list[Paragraph]
    full_text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Transcript":
        return cls(
            video_id=data["video_id"],
            url=data["url"],
            title=data.get("title", ""),
            channel=data.get("channel", ""),
            duration_sec=int(data.get("duration_sec", 0) or 0),
            language=data["language"],
            is_generated=bool(data["is_generated"]),
            extractor=data["extractor"],
            fetched_at=data["fetched_at"],
            segments=[Segment(**s) for s in data.get("segments", [])],
            paragraphs=[Paragraph(**p) for p in data.get("paragraphs", [])],
            full_text=data.get("full_text", ""),
        )


@dataclass(frozen=True)
class PlaylistItem:
    video_id: str
    title: str
    duration_sec: int = 0


@dataclass(frozen=True)
class Playlist:
    playlist_id: str
    title: str
    channel: str
    total: int  # YouTube가 알려 준 전체 편수 (items는 앞부분만일 수 있다)
    items: list[PlaylistItem]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Playlist":
        return cls(**{**data, "items": [PlaylistItem(**i) for i in data["items"]]})
