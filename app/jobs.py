"""오래 걸리는 작업(음성 인식, 노트, 재생목록)을 백그라운드에서 하나씩 처리한다 (메모리 보관)."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from app.errors import AppError, JobNotFoundError

log = logging.getLogger("yt_insight.jobs")

# 단계: queued → downloading → transcribing | writing | fetching → done | error
ACTIVE = {"queued", "downloading", "transcribing", "writing", "fetching"}


@dataclass
class Job:
    id: str
    video_id: str
    status: str = "queued"
    progress: float = 0.0          # 현재 단계의 진행률 0~1
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    partial: str | None = None      # 생성 중인 글 (노트 스트리밍)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)  # 영상별 상태 (재생목록)
    cancel: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        end = self.finished_at or time.time()
        return {
            "id": self.id,
            "video_id": self.video_id,
            "status": self.status,
            "progress": round(self.progress, 3),
            "elapsed_sec": round(end - self.created_at, 1),
            "result": self.result,
            "error": self.error,
            "partial": self.partial if self.status in ACTIVE else None,
            "items": dict(self.items),
            "cancelling": self.cancel.is_set() and self.status in ACTIVE,
        }


class JobReporter:
    """작업 함수가 단계와 진행률을 알리는 통로."""

    def __init__(self, job: Job, lock: threading.Lock) -> None:
        self._job = job
        self._lock = lock

    def stage(self, status: str) -> None:
        with self._lock:
            self._job.status = status
            self._job.progress = 0.0

    def progress(self, value: float) -> None:
        with self._lock:
            self._job.progress = max(0.0, min(value, 1.0))

    def text(self, value: str) -> None:
        with self._lock:
            self._job.partial = value

    def item(self, key: str, status: str, error: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._job.items[key] = {"status": status, "error": error}

    def wait(self, seconds: float) -> bool:
        """seconds만큼 쉰다. 그 사이(또는 이미) 중지를 요청받았으면 바로 True."""
        return self._job.cancel.wait(seconds)


Work = Callable[[JobReporter], dict[str, Any]]


class JobManager:
    def __init__(self, keep: int = 20) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._keep = keep
        # 작업은 한 번에 하나: 집 IP와 GPU 메모리를 동시에 아낀다
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yti-job")

    def submit(self, video_id: str, work: Work) -> Job:
        """같은 키(영상 등)의 작업이 이미 진행 중이면 새로 만들지 않고 그 작업을 돌려준다."""
        with self._lock:
            running = next(
                (j for j in self._jobs.values() if j.video_id == video_id and j.status in ACTIVE), None
            )
            if running:
                return running
            job = Job(id=uuid.uuid4().hex[:12], video_id=video_id)
            self._jobs[job.id] = job
            self._trim()
        self._pool.submit(self._run, job, work)
        return job

    def active(self, key: str) -> dict[str, Any] | None:
        """같은 키로 진행 중인 작업 (화면을 새로 고친 뒤 이어서 보기용)."""
        with self._lock:
            return next(
                (j.to_dict() for j in self._jobs.values() if j.video_id == key and j.status in ACTIVE), None
            )

    def cancel(self, job_id: str) -> None:
        """중지 요청. 하던 영상 한 편은 마저 끝내고 멈춘다."""
        self.get(job_id).cancel.set()

    def has(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._jobs

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFoundError(detail=job_id)
        return job

    def snapshot(self, job_id: str) -> dict[str, Any]:
        job = self.get(job_id)
        with self._lock:
            return job.to_dict()

    def _run(self, job: Job, work: Work) -> None:
        reporter = JobReporter(job, self._lock)
        try:
            result = work(reporter)
            with self._lock:
                job.status, job.progress, job.result = "done", 1.0, result
        except AppError as err:
            log.warning("job %s %s failed: %s %s", job.id, job.video_id, err.code, err.detail)
            with self._lock:
                job.status, job.error = "error", err.to_dict()
        except Exception as exc:  # noqa: BLE001
            log.exception("job %s %s unexpected error", job.id, job.video_id)
            with self._lock:
                job.status = "error"
                job.error = AppError(detail=f"{type(exc).__name__}: {exc}").to_dict()
        finally:
            with self._lock:
                job.finished_at = time.time()

    def _trim(self) -> None:
        """끝난 작업이 너무 많으면 오래된 것부터 지운다 (lock 안에서 호출)."""
        finished = [j for j in self._jobs.values() if j.status not in ACTIVE]
        for old in sorted(finished, key=lambda j: j.created_at)[: max(0, len(finished) - self._keep)]:
            del self._jobs[old.id]
