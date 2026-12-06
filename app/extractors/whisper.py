"""음성 인식 추출기 (v2): yt-dlp로 음성만 받고 mlx-whisper로 받아 적는다.

자막 추출기 체인과는 별개다. 자막이 없는 영상에서 사용자가 직접 요청할 때만 쓴다.
- download_audio: YouTube 요청 (집 IP 보호를 위해 호출하는 쪽이 전역 lock을 잡는다)
- recognize: 로컬 계산만 (네트워크는 최초 1회 모델 다운로드뿐)
"""
from __future__ import annotations

import platform
import shutil
import sys
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable, Iterator

from app.errors import AppError, NoSpeechError, VideoTooLongError, WhisperUnavailableError
from app.extractors.base import throttle
from app.extractors.ytdlp import _QuietLogger, _translate
from app.models import Segment, TrackInfo, VideoMeta

Progress = Callable[[float], None]  # 0.0 ~ 1.0

# 환각(hallucination)으로 보고 버리는 기준. whisper 기본 임계값과 같다.
_NO_SPEECH_PROB = 0.6
_LOW_LOGPROB = -1.0
_MAX_COMPRESSION = 2.4


class WhisperTranscriber:
    name = "whisper"

    def __init__(self, model: str, max_duration_sec: int) -> None:
        self.model = model
        self.max_duration_sec = max_duration_sec

    def is_available(self) -> tuple[bool, str]:
        if sys.platform != "darwin" or platform.machine() != "arm64":
            return False, "Apple Silicon Mac에서만 사용할 수 있습니다."
        try:
            ver = version("mlx-whisper")
        except PackageNotFoundError:
            return False, "mlx-whisper가 설치되어 있지 않습니다."
        if not shutil.which("ffmpeg"):
            return False, "ffmpeg가 없습니다 (brew install ffmpeg)."
        return True, ver

    def ensure_available(self) -> None:
        ok, reason = self.is_available()
        if not ok:
            raise WhisperUnavailableError(detail=reason)

    # ── 1단계: 음성 내려받기 (YouTube 요청) ─────────────────────

    def download_audio(self, video_id: str, dest_dir: Path, on_progress: Progress) -> tuple[Path, VideoMeta]:
        import yt_dlp

        logger = _QuietLogger()

        def hook(d: dict[str, Any]) -> None:
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if d.get("status") == "downloading" and total:
                on_progress(min(d.get("downloaded_bytes", 0) / total, 1.0))

        opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": str(dest_dir / "%(id)s.%(ext)s"),
            "quiet": True,
            "logger": logger,
            "noplaylist": True,
            "socket_timeout": 20,
            "progress_hooks": [hook],
        }
        throttle.wait()
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
                duration = int(info.get("duration") or 0)
                if duration > self.max_duration_sec:
                    raise VideoTooLongError(duration, self.max_duration_sec)
                info = ydl.process_ie_result(info, download=True)
                path = Path(ydl.prepare_filename(info))
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc
        if not path.exists():
            raise AppError(detail=f"음성 파일이 만들어지지 않았습니다: {path.name}")
        meta = VideoMeta(
            title=info.get("title") or "",
            channel=info.get("channel") or info.get("uploader") or "",
            duration_sec=duration,
        )
        on_progress(1.0)
        return path, meta

    # ── 2단계: 받아 적기 (로컬 계산) ─────────────────────────────

    def recognize(
        self, audio_path: Path, on_progress: Progress, language: str | None = None
    ) -> tuple[TrackInfo, list[Segment]]:
        """language가 None이면 처음 30초로 언어를 자동 감지한다.

        한국어 설명 + 영어 예문이 섞인 강의는 "ko"로 고정하는 편이 안전하다
        (자동 감지가 en으로 잡으면 한국어 부분이 번역·누락될 수 있다).
        """
        self.ensure_available()
        import mlx_whisper
        from mlx_whisper.tokenizer import LANGUAGES

        try:
            with _report_progress(on_progress):
                result = mlx_whisper.transcribe(
                    str(audio_path),
                    path_or_hf_repo=self.model,
                    verbose=False,  # False여야 진행률(tqdm)을 낸다
                    condition_on_previous_text=False,  # 반복 환각 줄이기
                    language=language,
                )
        except Exception as exc:  # noqa: BLE001
            raise AppError(detail=f"음성 인식 실패: {type(exc).__name__}: {exc}") from exc
        segments = clean_whisper_segments(result.get("segments") or [])
        if not segments:
            raise NoSpeechError(detail="whisper가 유효한 구간을 돌려주지 않았습니다.")
        lang = result.get("language") or "und"
        name = LANGUAGES.get(lang, lang).title()
        return TrackInfo(lang, f"{name} (음성 인식)", True), segments


def clean_whisper_segments(raw: list[dict[str, Any]]) -> list[Segment]:
    """whisper 구간 → Segment. 말소리 없음·환각·연속 반복 구간을 버린다."""
    segments: list[Segment] = []
    for r in raw:
        text = (r.get("text") or "").strip()
        if not text:
            continue
        silent = r.get("no_speech_prob", 0) > _NO_SPEECH_PROB and r.get("avg_logprob", 0) < _LOW_LOGPROB
        looping = r.get("compression_ratio", 0) > _MAX_COMPRESSION
        if silent or looping:
            continue
        if segments and segments[-1].text == text:
            continue  # "Thank you." 같은 같은 문장 반복
        start = float(r.get("start", 0))
        end = max(float(r.get("end", start)), start)
        segments.append(Segment(round(start, 3), round(end - start, 3), text))
    return segments


class _ProgressBar:
    """mlx_whisper가 쓰는 tqdm.tqdm 자리에 넣어 진행률을 콜백으로 전달한다."""

    def __init__(self, on_progress: Progress, total: int = 0, **_: Any) -> None:
        self.on_progress = on_progress
        self.total = total or 0
        self.n = 0

    def __enter__(self) -> "_ProgressBar":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def update(self, n: int = 1) -> None:
        self.n += n
        if self.total:
            self.on_progress(min(self.n / self.total, 1.0))


@contextmanager
def _report_progress(on_progress: Progress) -> Iterator[None]:
    """mlx_whisper.transcribe 모듈의 tqdm을 잠시 바꿔 끼운다.

    음성 인식은 한 번에 하나만 돌므로(서비스의 lock) 모듈 속성을 바꿔도 안전하다.
    라이브러리 구조가 바뀌어 속성이 없으면 진행률 없이 그대로 진행한다.
    """
    module = sys.modules.get("mlx_whisper.transcribe")
    original = getattr(module, "tqdm", None)
    if module is None or original is None:
        yield
        return

    class _Shim:
        @staticmethod
        def tqdm(*args: Any, **kwargs: Any) -> _ProgressBar:
            return _ProgressBar(on_progress, **kwargs)

    module.tqdm = _Shim  # type: ignore[attr-defined]
    try:
        yield
    finally:
        module.tqdm = original  # type: ignore[attr-defined]
