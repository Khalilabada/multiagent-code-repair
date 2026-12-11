"""
backend/api/jobs.py
Gestionnaire de taches d'analyse en arriere-plan (T3.1).
Une tache = une execution de l'orchestrateur ; ses evenements de progression sont conserves
pour le suivi (polling /status) et le streaming (/events). Les executions sont bornees
(API_MAX_CONCURRENT_JOBS) pour proteger Docker et les quotas LLM.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from core.config import settings
from core.schemas import PipelineReport


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"   # l'orchestrateur a produit un rapport (meme partiel / refuse)
    FAILED = "failed"         # erreur inattendue : pas de rapport


@dataclass
class Job:
    id: str
    repo_url: str
    options: dict[str, Any]
    status: JobStatus = JobStatus.QUEUED
    stage: str = "QUEUED"
    progress: int = 0
    message: str = "En attente de démarrage"
    events: list[dict] = field(default_factory=list)
    report: Optional[PipelineReport] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def done(self) -> bool:
        return self.status in (JobStatus.COMPLETED, JobStatus.FAILED)

    def add_event(self, stage: str, message: str, progress: int) -> None:
        with self.lock:
            self.stage, self.message, self.progress = stage, message, progress
            self.events.append({"seq": len(self.events), "ts": round(time.time(), 3),
                                "stage": stage, "message": message, "progress": progress})

    def events_since(self, seq: int) -> list[dict]:
        with self.lock:
            return list(self.events[seq:])

    def summary(self) -> dict:
        r = self.report
        return {
            "job_id": self.id,
            "repo_url": self.repo_url,
            "status": self.status.value,
            "stage": self.stage,
            "progress": self.progress,
            "message": self.message,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "pipeline_status": r.status.value if r else None,
            "defects_detected": r.defects_detected if r else None,
        }


OrchestratorFactory = Callable[..., Any]


def default_factory(on_event, **options):
    from orchestrator.orchestrator import RepairOrchestrator
    return RepairOrchestrator(on_event=on_event, **options)


class JobManager:
    def __init__(self, factory: Optional[OrchestratorFactory] = None,
                 max_workers: Optional[int] = None, max_jobs: Optional[int] = None):
        self.factory = factory or default_factory
        self.max_jobs = max_jobs or settings.API_MAX_JOBS_KEPT
        self._pool = ThreadPoolExecutor(max_workers=max_workers or settings.API_MAX_CONCURRENT_JOBS,
                                        thread_name_prefix="repair-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(self, repo_url: str, options: Optional[dict[str, Any]] = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:8], repo_url=repo_url, options=dict(options or {}))
        with self._lock:
            self._jobs[job.id] = job
            self._evict()
        self._pool.submit(self._run, job)
        return job

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------
    def _evict(self) -> None:
        """Garde au plus max_jobs taches : supprime les plus anciennes deja terminees."""
        excess = len(self._jobs) - self.max_jobs
        if excess <= 0:
            return
        for j in sorted((j for j in self._jobs.values() if j.done), key=lambda j: j.created_at)[:excess]:
            del self._jobs[j.id]

    def _run(self, job: Job) -> None:
        job.status = JobStatus.RUNNING
        job.started_at = time.time()
        job.add_event("STARTING", "Analyse démarrée", 0)
        try:
            orchestrator = self.factory(on_event=job.add_event, **job.options)
            report = orchestrator.run(job.repo_url)
            job.report = report
            job.status = JobStatus.COMPLETED
            job.add_event("DONE", report.message or "Terminé", 100)
        except Exception as e:  # noqa: BLE001 - l'orchestrateur ne leve pas, mais la fabrique peut
            job.error = f"{type(e).__name__}: {e}"
            job.status = JobStatus.FAILED
            job.add_event("FAILED", job.error, job.progress)
        finally:
            job.finished_at = time.time()
