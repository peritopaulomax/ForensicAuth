"""Jobs do painel: progresso, cancelamento e continuação até o fim.

Vivem no processo da API. Reinício do servidor descarta jobs em andamento; o
resultado de estatística fica em cache no disco e não se perde.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

IMMEDIATE_WAIT_S = 5.0
KEEP_FINISHED_S = 30 * 60
MAX_RUNNING_PER_OWNER = 4


class JobCancelled(Exception):
    pass


@dataclass
class Job:
    id: str
    kind: str
    owner: str
    evidence_id: str
    status: str = "running"
    progress: float = 0.0
    message: str = ""
    result: Any = None
    partial: Any = None
    error: str | None = None
    code: str | None = None
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _done: threading.Event = field(default_factory=threading.Event, repr=False)

    def report(self, progress: float, message: str = "", partial: Any = None) -> None:
        if self._cancel.is_set():
            raise JobCancelled()
        self.progress = max(0.0, min(1.0, progress))
        if message:
            self.message = message
        if partial is not None:
            self.partial = partial

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def public(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": round(self.progress, 4),
            "message": self.message,
            "error": self.error,
            "code": self.code,
            "elapsed_s": round((self.finished or time.monotonic()) - self.started, 3),
            "partial": self.partial if self.status != "done" else None,
            "result": self.result if self.status == "done" else None,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(self, kind: str, owner: str, evidence_id: str, work: Callable[[Job], Any]) -> Job:
        self._sweep()
        with self._lock:
            running = sum(1 for job in self._jobs.values() if job.owner == owner and job.status == "running")
            if running >= MAX_RUNNING_PER_OWNER:
                raise RuntimeError("Há jobs demais em andamento. Aguarde ou cancele um deles")
            job = Job(id=uuid.uuid4().hex, kind=kind, owner=owner, evidence_id=evidence_id)
            self._jobs[job.id] = job

        def run() -> None:
            try:
                job.result = work(job)
                job.progress = 1.0
                job.status = "done"
            except JobCancelled:
                job.status = "cancelled"
            except Exception as exc:  # noqa: BLE001 - erro vira estado do job
                job.status = "error"
                job.error = str(exc) or exc.__class__.__name__
                job.code = getattr(exc, "code", None)
            finally:
                job.finished = time.monotonic()
                job._done.set()

        threading.Thread(target=run, name=f"hex-job-{kind}", daemon=True).start()
        return job

    def find_running(self, kind: str, evidence_id: str) -> Job | None:
        with self._lock:
            for job in self._jobs.values():
                if job.kind == kind and job.evidence_id == evidence_id and job.status == "running":
                    return job
        return None

    def wait(self, job: Job, seconds: float = IMMEDIATE_WAIT_S) -> bool:
        return job._done.wait(seconds)

    def get(self, job_id: str, owner: str, evidence_id: str) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or job.evidence_id != evidence_id:
            return None
        # A estrutura é da evidência, não de quem pediu; o acesso já foi conferido na rota.
        if job.owner != owner and job.kind != "index":
            return None
        return job

    def cancel(self, job: Job) -> None:
        job._cancel.set()

    def _sweep(self) -> None:
        now = time.monotonic()
        with self._lock:
            for key in [k for k, j in self._jobs.items() if j.finished and now - j.finished > KEEP_FINISHED_S]:
                del self._jobs[key]


manager = JobManager()
