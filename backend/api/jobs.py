"""
backend/api/jobs.py
Gestionnaire de taches d'analyse en arriere-plan (T3.1).
Une tache = une execution de l'orchestrateur ; ses evenements de progression sont conserves
pour le suivi (polling /status) et le streaming (/events). Les executions sont bornees
(API_MAX_CONCURRENT_JOBS) pour proteger Docker et les quotas LLM.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any
from collections.abc import Callable

from core.config import settings
from core.schemas import PipelineReport
from orchestrator.evidence import recheck_saved


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"   # pause humaine : en attente du choix des défauts à réparer
    COMPLETED = "completed"   # l'orchestrateur a produit un rapport (meme partiel / refuse)
    FAILED = "failed"         # erreur inattendue : pas de rapport
    CANCELLED = "cancelled"   # annulée avant son démarrage (aucun rapport)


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
    report: PipelineReport | None = None
    error: str | None = None
    decisions: dict[str, dict] = field(default_factory=dict)   # défaut -> {decision, comment, ts}
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    cancel_requested: bool = False
    candidates: list[dict] = field(default_factory=list)       # défauts proposés à la sélection humaine
    selection: dict | None = None                           # {défaut: indication} choisi par l'humain
    selection_event: threading.Event = field(default_factory=threading.Event, repr=False)
    orchestrator: Any = field(default=None, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def done(self) -> bool:
        return self.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED)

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
            "awaiting_review": self.status == JobStatus.AWAITING_REVIEW,
            "pipeline_status": r.status.value if r else None,
            "defects_detected": r.defects_detected if r else None,
            "outcomes": dict(Counter(o.status.value for o in r.outcomes)) if r else None,
        }


def _is_advisory(candidate) -> bool:
    """Avertissement/hygiène plutôt que bug probable (affiché comme tel dans la validation humaine)."""
    try:
        from analyzer.defect_filter import is_hygiene
        return bool(is_hygiene(candidate))
    except Exception:
        return False


def _triage_class(candidate) -> str:
    try:
        from analyzer.defect_triage import triage_class
        return triage_class(candidate)
    except Exception:
        return "bug"


OrchestratorFactory = Callable[..., Any]


def default_factory(on_event, **options):
    from orchestrator.orchestrator import RepairOrchestrator
    return RepairOrchestrator(on_event=on_event, **options)


class JobManager:
    def __init__(self, factory: OrchestratorFactory | None = None,
                 max_workers: int | None = None, max_jobs: int | None = None,
                 store_dir: str | None = None, review_timeout: int | None = None):
        self.factory = factory or default_factory
        self.review_timeout = settings.REVIEW_TIMEOUT if review_timeout is None else review_timeout
        store = settings.JOBS_DIR if store_dir is None else store_dir
        self.store_dir: Path | None = Path(store) if store else None
        self.max_jobs = max_jobs or settings.API_MAX_JOBS_KEPT
        self._pool = ThreadPoolExecutor(max_workers=max_workers or settings.API_MAX_CONCURRENT_JOBS,
                                        thread_name_prefix="repair-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._load_saved()

    def submit(self, repo_url: str, options: dict[str, Any] | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:8], repo_url=repo_url, options=dict(options or {}))
        with self._lock:
            self._jobs[job.id] = job
            self._evict()
        self._pool.submit(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def cancel(self, job_id: str) -> Job | None:
        """Annule une analyse. En attente : elle ne démarrera pas. En cours : l'étape courante est
        abandonnée et un rapport PARTIEL est produit (un appel LLM ou Docker en vol finit seul en arrière-plan)."""
        job = self.get(job_id)
        if job is None or job.done:
            return job
        job.cancel_requested = True
        if job.orchestrator is not None:
            job.orchestrator.cancel()
        job.add_event("CANCEL", "Annulation demandée", job.progress)
        job.selection_event.set()   # libère une éventuelle attente de sélection humaine
        return job

    # ---- point de contrôle humain -------------------------------------------------
    def submit_selection(self, job_id: str, selected: dict[str, str]) -> Job:
        """Enregistre le choix humain {défaut: indication}. ValueError si l'analyse n'attend pas ou id inconnu."""
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.status != JobStatus.AWAITING_REVIEW:
            raise ValueError("Cette analyse n'attend pas de sélection")
        known = {c["id"] for c in job.candidates}
        unknown = sorted(set(selected) - known)
        if unknown:
            raise ValueError(f"Défaut(s) inconnu(s) : {', '.join(unknown)}")
        job.selection = dict(selected)
        job.selection_event.set()
        return job

    def _await_selection(self, job: Job, candidates, preselected_ids) -> dict | None:
        pre = set(preselected_ids)
        job.candidates = [{
            "id": c.id, "file_path": c.file_path, "line_start": c.line_start, "line_end": c.line_end,
            "defect_type": c.defect_type.value, "description": c.description, "evidence": c.evidence,
            "confidence": c.confidence, "linter_rule": c.linter_rule,
            "detection_source": c.detection_source.value, "code_snippet": c.code_snippet,
            "preselected": c.id in pre,
            "advisory": _is_advisory(c),
            "triage_class": _triage_class(c),
            "triage_verdict": getattr(c, "triage_verdict", None),
            "triage_reason": getattr(c, "triage_reason", None),
            "related_tests": getattr(job.orchestrator, "testability", {}).get(c.id, -1),
        } for c in candidates]
        job.selection, job.selection_event = None, threading.Event()
        if job.cancel_requested:   # annulée pendant la détection : ne pas attendre une sélection
            return {}
        job.status = JobStatus.AWAITING_REVIEW
        job.add_event("REVIEW", f"{len(candidates)} défaut(s) détecté(s) : choisissez ceux à réparer", job.progress)
        answered = job.selection_event.wait(self.review_timeout or None)
        job.status = JobStatus.RUNNING
        if job.cancel_requested:
            return {}
        if not answered or job.selection is None:
            job.add_event("REVIEW", "Aucune réponse : présélection automatique appliquée", job.progress)
            return None
        job.add_event("REVIEW", f"{len(job.selection)} défaut(s) sélectionné(s) par l'humain", job.progress)
        return job.selection

    # ---- persistance : résultats et décisions survivent à un redémarrage ------------
    def save(self, job: Job) -> None:
        if self.store_dir is None:
            return
        try:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            data = {"id": job.id, "repo_url": job.repo_url, "options": {k: v for k, v in job.options.items()
                                                                          if isinstance(v, (int, float, str, bool))},
                    "status": job.status.value, "stage": job.stage, "progress": job.progress,
                    "message": job.message, "error": job.error, "decisions": job.decisions,
                    "created_at": job.created_at, "started_at": job.started_at, "finished_at": job.finished_at,
                    "report": json.loads(job.report.model_dump_json()) if job.report else None}
            tmp = self.store_dir / f"{job.id}.json.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.store_dir / f"{job.id}.json")   # écriture atomique
        except Exception as exc:   # la sauvegarde ne doit jamais casser une analyse
            print(f"⚠️ Sauvegarde du job {job.id} impossible : {exc}")

    def _load_saved(self) -> None:
        if self.store_dir is None or not self.store_dir.is_dir():
            return
        for f in sorted(self.store_dir.glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                status = JobStatus(d["status"])
                if status not in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                    # Sauvegardée en cours (démarrage) puis serveur arrêté : elle ne reprendra pas, on le dit
                    status, d["error"] = JobStatus.FAILED, "Interrompue par un redémarrage du serveur"
                job = Job(id=d["id"], repo_url=d["repo_url"], options=d.get("options", {}),
                          status=status, stage=d.get("stage", "DONE"),
                          progress=d.get("progress", 100), message=d.get("message", ""),
                          error=d.get("error"), decisions=d.get("decisions", {}),
                          created_at=d.get("created_at", 0.0), started_at=d.get("started_at"),
                          finished_at=d.get("finished_at"))
                if d.get("report"):
                    job.report = PipelineReport.model_validate(d["report"])
                    if not job.options.get("symptom") and recheck_saved(job.report):   # test fourni par l'utilisateur : il fait foi
                        job.message = job.report.message
                self._jobs[job.id] = job
            except Exception as exc:
                print(f"⚠️ Résultat sauvegardé illisible ({f.name}) : {exc}")
        self._evict()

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
        if job.cancel_requested:
            job.status = JobStatus.CANCELLED
            job.error = "Annulée avant son démarrage"
            job.finished_at = time.time()
            job.add_event("CANCELLED", job.error, 0)
            self.save(job)
            return
        job.status = JobStatus.RUNNING
        job.started_at = time.time()
        job.add_event("STARTING", "Analyse démarrée", 0)
        self.save(job)   # visible dans l'historique même si le serveur s'arrête (uvicorn --reload)
        try:
            options = dict(job.options)
            if options.pop("review", False):   # human-in-the-loop : pause après la détection
                options["select_defects"] = lambda cands, pre: self._await_selection(job, cands, pre)
            orchestrator = self.factory(on_event=job.add_event, **options)
            job.orchestrator = orchestrator
            if job.cancel_requested and hasattr(orchestrator, "cancel"):
                orchestrator.cancel()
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
            self.save(job)
