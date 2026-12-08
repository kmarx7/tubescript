"""내부 예외와 사용자용 한국어 메시지.

각 예외는 다음을 가진다.
- code: UI/로그에서 쓰는 짧은 식별자
- message: 사용자에게 보여 줄 원인 + 조치 (한국어)
- http_status: API 응답 코드
- pass_to_next: True면 추출기 체인이 다음 추출기로 넘긴다
"""
from __future__ import annotations

from dataclasses import dataclass


class AppError(Exception):
    code = "unknown"
    http_status = 500
    pass_to_next = True
    default_message = (
        "알 수 없는 오류가 발생했습니다. 자세한 내용은 data/app.log 파일을 확인하세요."
    )

    def __init__(self, message: str | None = None, detail: str = "", **extra: object):
        self.message = message or self.default_message
        self.detail = detail
        self.extra = extra
        super().__init__(self.message)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "detail": self.detail,
            **self.extra,
        }


# ── 입력 오류 ────────────────────────────────────────────────

SUPPORTED_URL_HINT = (
    "지원 형식: youtube.com/watch?v=…, youtu.be/…, youtube.com/shorts/…, "
    "youtube.com/live/…, youtube.com/embed/…, m.youtube.com/watch?v=…, 또는 11자 영상 ID"
)


class InvalidUrlError(AppError):
    code = "invalid_url"
    http_status = 400
    pass_to_next = False

    def __init__(self, detail: str = ""):
        super().__init__(f"올바른 YouTube 영상 주소가 아닙니다. {SUPPORTED_URL_HINT}", detail)


class IsPlaylistError(AppError):
    code = "is_playlist"
    http_status = 400
    pass_to_next = False
    default_message = "재생목록 주소입니다. 영상 한 편을 열려면 그 영상의 주소를 넣어 주세요."


class PlaylistUnavailableError(AppError):
    code = "playlist_unavailable"
    http_status = 404
    pass_to_next = False
    default_message = (
        "재생목록을 열 수 없습니다. 비공개이거나 삭제되었거나 주소가 잘못되었을 수 있습니다. "
        "내 재생목록이라면 공개 범위를 '일부 공개'로 바꿔 보세요."
    )


# ── 재시도해도 결과가 같은 오류 (다음 추출기로 넘기지 않음) ─────────────


class NoTranscriptError(AppError):
    code = "no_transcript"
    http_status = 404
    pass_to_next = False
    default_message = (
        "이 영상은 자막을 제공하지 않습니다. "
        "음성 인식으로 영상의 말을 직접 받아 적을 수 있습니다."
    )


class LanguageNotAvailableError(AppError):
    code = "language_not_available"
    http_status = 404
    pass_to_next = False

    def __init__(self, language: str, available: list[str], detail: str = ""):
        langs = ", ".join(available) if available else "없음"
        super().__init__(
            f"요청한 언어({language}) 자막이 없습니다. 사용 가능한 언어: {langs}",
            detail,
            available_languages=available,
        )


class VideoUnavailableError(AppError):
    code = "video_unavailable"
    http_status = 404
    pass_to_next = False
    default_message = (
        "영상을 찾을 수 없습니다. 삭제되었거나 비공개이거나 주소가 잘못되었을 수 있습니다."
    )


class RestrictedVideoError(AppError):
    code = "restricted_video"
    http_status = 403
    pass_to_next = False
    default_message = (
        "연령 제한 또는 회원 전용 영상입니다. 로그인이 필요한 영상은 v1에서 지원하지 않습니다."
    )


# ── 다음 추출기로 넘길 오류 ───────────────────────────────────


class BlockedError(AppError):
    code = "blocked"
    http_status = 429
    pass_to_next = True
    default_message = (
        "YouTube가 요청을 일시적으로 막았습니다. 잠시 후 다시 시도하거나 "
        "update.sh로 라이브러리를 업데이트하세요."
    )


class ParseError(AppError):
    code = "parse_error"
    http_status = 502
    pass_to_next = True
    default_message = (
        "YouTube 응답을 해석하지 못했습니다. YouTube 구조가 바뀌었을 수 있습니다. "
        "update.sh로 라이브러리를 업데이트해 보세요."
    )


class ExtractorUnavailableError(AppError):
    code = "extractor_unavailable"
    http_status = 503
    pass_to_next = True
    default_message = "추출기를 사용할 수 없습니다."


# ── 음성 인식 (v2) ────────────────────────────────────────


class WhisperUnavailableError(AppError):
    code = "whisper_unavailable"
    http_status = 503
    pass_to_next = False
    default_message = (
        "음성 인식을 사용할 수 없습니다. Apple Silicon Mac에서 mlx-whisper와 ffmpeg가 필요합니다. "
        "README의 '음성 인식' 항목을 확인하세요."
    )


class VideoTooLongError(AppError):
    code = "video_too_long"
    http_status = 400
    pass_to_next = False

    def __init__(self, duration_sec: int, limit_sec: int, detail: str = ""):
        super().__init__(
            f"영상이 너무 깁니다({duration_sec // 60}분). 음성 인식은 {limit_sec // 60}분 이하 영상만 지원합니다. "
            "설정의 YTI_WHISPER_MAX_MIN으로 한도를 바꿀 수 있습니다.",
            detail,
        )


class NoSpeechError(AppError):
    code = "no_speech"
    http_status = 422
    pass_to_next = False
    default_message = "영상에서 말소리를 찾지 못했습니다. 음악이나 효과음만 있는 영상일 수 있습니다."


class JobNotFoundError(AppError):
    code = "job_not_found"
    http_status = 404
    pass_to_next = False
    default_message = "작업을 찾을 수 없습니다. 서버가 재시작되었을 수 있습니다. 다시 시도해 주세요."


# ── 노트 (v3, Claude API) ──────────────────────────────────


class NotCachedError(AppError):
    code = "not_cached"
    http_status = 404
    pass_to_next = False
    default_message = "먼저 자막을 가져온 뒤 노트를 만드세요."


class NotesAuthError(AppError):
    code = "notes_auth"
    http_status = 503
    pass_to_next = False
    default_message = (
        "Claude API 인증 정보가 없습니다. 터미널에서 'ant auth login'으로 로그인하거나 "
        "ANTHROPIC_API_KEY를 설정한 뒤 서버를 다시 시작하세요. (README의 '노트 만들기' 참고)"
    )


class NotesCreditError(AppError):
    code = "notes_credit"
    http_status = 402
    pass_to_next = False
    default_message = "Claude API 크레딧이 부족합니다. Claude Console의 Billing에서 크레딧을 충전하세요."


class NotesRefusedError(AppError):
    code = "notes_refused"
    http_status = 422
    pass_to_next = False
    default_message = "Claude가 이 내용으로 노트를 만들지 않았습니다. 다른 노트 종류로 시도해 보세요."


class NotesFailedError(AppError):
    code = "notes_failed"
    http_status = 502
    pass_to_next = False
    default_message = "노트를 만들지 못했습니다. 잠시 후 다시 시도하세요. 계속되면 data/app.log를 확인하세요."


@dataclass
class Attempt:
    extractor: str
    code: str
    detail: str


class AllExtractorsFailed(AppError):
    """모든 추출기가 '넘길 오류'로 실패. 차단이 하나라도 있으면 차단 메시지를 쓴다."""

    def __init__(self, attempts: list[Attempt]):
        self.attempts = attempts
        blocked = any(a.code == BlockedError.code for a in attempts)
        base = BlockedError() if blocked else AppError()
        self.code = base.code
        self.http_status = base.http_status
        detail = "\n".join(f"[{a.extractor}] {a.code}: {a.detail}" for a in attempts)
        super().__init__(base.message, detail)

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["attempts"] = [a.__dict__ for a in self.attempts]
        return data
