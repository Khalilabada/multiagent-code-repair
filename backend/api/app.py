"""
backend/api/app.py
API REST du systeme (T3.1) :
  POST /analyze                    lance une analyse en arriere-plan -> job_id
  GET  /status/{job_id}            etat et progression
  GET  /events/{job_id}            progression en direct (Server-Sent Events)
  GET  /results/{job_id}           rapport final (JSON structure)
  GET  /results/{job_id}/report.md | report.json    rapports telechargeables (T3.4)
  GET  /jobs                       historique
"""

from __future__ import annotations

import json
import re
import time
from typing import Optional
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from api.jobs import JobManager
from core.config import settings
from orchestrator.report import render_markdown

SCP_LIKE = re.compile(r"^[\w.-]+@[\w.-]+:")


def validate_repo_url(url: str, allow_local: bool, allowed_hosts: list[str]) -> str:
    """Accepte uniquement une URL https d'un hote autorise (jamais un chemin du serveur, jamais ssh/file)."""
    url = url.strip()
    if not url:
        raise ValueError("URL du dépôt vide")
    if allow_local:
        return url
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or SCP_LIKE.match(url):
        raise ValueError("Seules les URL https:// de dépôts git publics sont acceptées")
    if parsed.hostname.lower() not in allowed_hosts:
        raise ValueError(f"Hôte non autorisé : {parsed.hostname} (autorisés : {', '.join(allowed_hosts)})")
    if len([p for p in parsed.path.split("/") if p]) < 2:
        raise ValueError("URL attendue : https://hote/proprietaire/depot")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("L'URL ne doit contenir ni identifiants ni paramètres")
    return url


class AnalyzeRequest(BaseModel):
    repo_url: str = Field(..., description="URL https du dépôt git")
    max_defects: Optional[int] = Field(None, ge=0, le=100, description="Défauts traités (0 = tous)")
    max_iterations: Optional[int] = Field(None, ge=1, le=10, description="Itérations de réparation par défaut")
    validate_patches: bool = Field(True, description="Valider chaque patch dans la sandbox Docker")

    @field_validator("repo_url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        hosts = [h.strip().lower() for h in settings.API_ALLOWED_HOSTS.split(",") if h.strip()]
        return validate_repo_url(v, settings.API_ALLOW_LOCAL_PATHS, hosts)


def create_app(manager: Optional[JobManager] = None) -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Système intelligent multi-agent de correction de défauts logiciels",
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.API_CORS_ORIGINS.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    jobs = manager or JobManager()
    app.state.jobs = jobs

    def get_job(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Analyse inconnue : {job_id}")
        return job

    def get_report(job_id: str):
        job = get_job(job_id)
        if job.report is None:
            if job.done:
                raise HTTPException(status_code=422, detail=f"Aucun rapport : {job.error or 'échec'}")
            raise HTTPException(status_code=409, detail="Analyse en cours : rapport pas encore disponible")
        return job.report

    @app.get("/")
    def root():
        return {"app": settings.APP_NAME, "version": settings.APP_VERSION, "status": "running", "docs": "/docs"}

    @app.get("/health")
    def health():
        return {"status": "healthy"}

    @app.post("/analyze", status_code=202)
    def analyze(req: AnalyzeRequest):
        options = {"validate": req.validate_patches}
        if req.max_defects is not None:
            options["max_defects"] = req.max_defects
        if req.max_iterations is not None:
            options["max_iterations"] = req.max_iterations
        job = jobs.submit(req.repo_url, options)
        return {"job_id": job.id, "status": job.status.value, "message": f"Analyse de {req.repo_url} démarrée"}

    @app.get("/jobs")
    def list_jobs():
        return [j.summary() for j in jobs.list()]

    @app.get("/status/{job_id}")
    def status(job_id: str):
        return get_job(job_id).summary()

    @app.get("/events/{job_id}")
    def events(job_id: str, last_event_id: int = -1,
               header_last_id: Optional[str] = Header(None, alias="Last-Event-ID")):
        job = get_job(job_id)
        # Le navigateur renvoie Last-Event-ID tout seul apres une coupure : on reprend apres cet evenement
        start = int(header_last_id) + 1 if header_last_id and header_last_id.isdigit() else last_event_id + 1

        def stream():
            seq = max(0, start)
            idle = 0.0
            while True:
                batch = job.events_since(seq)
                for ev in batch:
                    yield f"id: {ev['seq']}\nevent: progress\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    seq = ev["seq"] + 1
                if job.done and not job.events_since(seq):
                    yield f"event: end\ndata: {json.dumps(job.summary(), ensure_ascii=False)}\n\n"
                    return
                if batch:
                    idle = 0.0
                else:
                    time.sleep(0.4)
                    idle += 0.4
                    if idle >= 15:      # keep-alive : evite la coupure des proxys
                        yield ": keep-alive\n\n"
                        idle = 0.0

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/results/{job_id}")
    def results(job_id: str):
        report = get_report(job_id)
        return JSONResponse(json.loads(report.model_dump_json()))

    @app.get("/results/{job_id}/report.json")
    def report_json(job_id: str):
        report = get_report(job_id)
        return Response(report.model_dump_json(indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="rapport-{job_id}.json"'})

    @app.get("/results/{job_id}/report.md")
    def report_md(job_id: str):
        report = get_report(job_id)
        return Response(render_markdown(report), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="rapport-{job_id}.md"'})

    return app
