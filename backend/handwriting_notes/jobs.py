"""Background jobs: sheet processing and full renders run off the request thread.

A POST returns a job id at once; the client polls ``status`` for progress and
can ask for cancellation. Work functions receive a :class:`JobContext` with
``progress()`` and ``cancelled()``.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_KEPT = 50  # finished jobs kept for status / download


class JobCancelled(Exception):
    pass


class JobFailed(Exception):
    """A failure with a stable code and a message for people."""

    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


@dataclass
class Job:
    id: str
    kind: str
    state: str = "queued"  # queued | running | done | failed | cancelled
    done: int = 0
    total: int | None = None
    message: str = ""
    result: Any = None
    error: dict | None = None
    file: Path | None = None  # downloadable result
    filename: str | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "progress": {"done": self.done, "total": self.total, "message": self.message},
            "result": self.result,
            "error": self.error,
            "download": f"/api/jobs/{self.id}/result" if self.file is not None and self.state == "done" else None,
        }


class JobContext:
    def __init__(self, job: Job, manager: JobManager):
        self.job = job
        self.manager = manager

    def progress(self, done: int, total: int | None = None, message: str | None = None) -> None:
        self.job.done = done
        if total is not None:
            self.job.total = total
        if message is not None:
            self.job.message = message

    def cancelled(self) -> bool:
        return self.job.cancel_event.is_set() or self.manager.closing

    def check(self) -> None:
        if self.cancelled():
            raise JobCancelled()

    @property
    def workdir(self) -> Path:
        d = self.manager.workdir / self.job.id
        d.mkdir(parents=True, exist_ok=True)
        return d


class JobManager:
    def __init__(self, workdir: Path, workers: int = 2):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self.closing = False

    def submit(self, kind: str, fn: Callable[[JobContext], Any], on_done: Callable[[Job], None] | None = None) -> Job:
        if self.closing:
            raise JobFailed("shutting_down", "The app is closing.")
        job = Job(uuid.uuid4().hex, kind)
        with self._lock:
            self._jobs[job.id] = job
            self._prune()

        def run() -> None:
            if job.cancel_event.is_set() or self.closing:
                job.state = "cancelled"
                job.finished = time.time()
                return
            job.state = "running"
            ctx = JobContext(job, self)
            try:
                job.result = fn(ctx)
                if ctx.cancelled():
                    raise JobCancelled()
                job.state = "done"
            except JobCancelled:
                job.state = "cancelled"
                job.message = "Cancelled"
                self._drop_file(job)
            except JobFailed as exc:
                job.state = "failed"
                job.error = {"code": exc.code, "message": exc.message, "details": exc.details}
                self._drop_file(job)
            except Exception as exc:  # noqa: BLE001 - reported to the client without a trace
                import logging

                logging.getLogger(__name__).exception("job %s failed", job.id)
                job.state = "failed"
                msg = f"Something went wrong ({type(exc).__name__}). Try again."
                job.error = {"code": "internal", "message": msg, "details": None}
                self._drop_file(job)
            finally:
                job.finished = time.time()
                if on_done:
                    try:
                        on_done(job)
                    except Exception:  # noqa: BLE001
                        pass

        self._pool.submit(run)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self.get(job_id)
        if job is not None and job.state in ("queued", "running"):
            job.cancel_event.set()
            if job.state == "queued":
                job.message = "Cancelling"
        return job

    def active(self) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs.values() if j.state in ("queued", "running")]

    def _drop_file(self, job: Job) -> None:
        if job.file is not None:
            job.file.unlink(missing_ok=True)
            job.file = None

    def _prune(self) -> None:
        finished = sorted((j for j in self._jobs.values() if j.finished), key=lambda j: j.finished or 0)
        for j in finished[: max(0, len(finished) - MAX_KEPT)]:
            self._drop_file(j)
            self._jobs.pop(j.id, None)

    def shutdown(self, timeout: float = 10.0) -> None:
        """Cancel everything, wait briefly for workers, delete result files."""
        self.closing = True
        for j in self.active():
            j.cancel_event.set()
            if j.state == "queued":  # never started: the pool drops it
                j.state = "cancelled"
                j.finished = time.time()
        self._pool.shutdown(wait=False, cancel_futures=True)
        end = time.time() + timeout
        while self.active() and time.time() < end:
            time.sleep(0.05)
        with self._lock:
            for j in self._jobs.values():
                self._drop_file(j)
