"""Long actions started from the UI (adding, updating, backing up) run in a
background thread as a job. The UI polls the job for its progress.

Jobs live only in memory: after a restart of app-host the UI just shows the
result in the state of the app (last error, last-update.log).
"""

import itertools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

log = logging.getLogger(__name__)

MAX_FINISHED = 50


class JobFailed(Exception):
    """An expected failure: the message is German and shown as it is, result
    can carry data for the UI (e.g. the settings an update still needs)."""

    def __init__(self, message: str, result: dict | None = None, output: str = ""):
        super().__init__(message)
        self.result = result
        self.output = output


@dataclass
class Job:
    id: str
    kind: str
    app: str | None
    started_at: datetime
    status: Literal["running", "done", "failed"] = "running"
    steps: list[str] = field(default_factory=list)  # progress, German
    error: str | None = None
    output: str = ""
    result: dict | None = None
    finished_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "app": self.app,
            "status": self.status,
            "steps": list(self.steps),
            "error": self.error,
            "output": self.output,
            "result": self.result,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds") if self.finished_at else None,
        }


class Jobs:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._clock = clock

    def start(self, kind: str, app: str | None, work: Callable[[Callable[[str], None]], dict | None]) -> Job:
        """Run work(progress) in a thread. work reports steps with progress()
        and returns the result for the UI; JobFailed marks an expected failure."""
        with self._lock:
            job = Job(id=str(next(self._ids)), kind=kind, app=app, started_at=self._clock())
            self._jobs[job.id] = job
            self._forget_old()

        def progress(step: str) -> None:
            with self._lock:
                job.steps.append(step)

        def run() -> None:
            try:
                result = work(progress)
            except JobFailed as e:
                self._finish(job, "failed", error=str(e), result=e.result, output=e.output)
            except Exception as e:  # any error must end the job, not hang the UI
                log.exception("job %s (%s) failed", job.id, kind)
                self._finish(job, "failed", error=f"Unerwarteter Fehler: {e.__class__.__name__}: {e}")
            else:
                self._finish(job, "done", result=result)

        threading.Thread(target=run, name=f"job-{job.id}-{kind}", daemon=True).start()
        return job

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def running_for(self, app: str) -> dict | None:
        with self._lock:
            for job in self._jobs.values():
                if job.app == app and job.status == "running":
                    return job.to_dict()
        return None

    def running(self) -> list[dict]:
        with self._lock:
            return [job.to_dict() for job in self._jobs.values() if job.status == "running"]

    def _finish(self, job: Job, status, error=None, result=None, output="") -> None:
        with self._lock:
            job.status, job.error, job.result, job.output = status, error, result, output
            job.finished_at = self._clock()

    def _forget_old(self) -> None:
        finished = [j for j in self._jobs.values() if j.status != "running"]
        for job in finished[:-MAX_FINISHED]:
            del self._jobs[job.id]
