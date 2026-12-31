"""
backend/api/app.py
API REST du systeme (T3.1) :
  POST /analyze                    lance une analyse en arriere-plan -> job_id
  GET  /status/{job_id}            etat et progression
  GET  /events/{job_id}            progression en direct (Server-Sent Events)
  GET  /results/{job_id}           rapport final (JSON structure)
  GET  /results/{job_id}/report.md | report.json    rapports telechargeables (T3.4)
  GET  /jobs                       historique
  GET  /memory, /memory/search     contenu du RAG statique et dynamique
  GET  /benchmarks                 mesures enregistrees (CdC 15)
"""

from __future__ import annotations

import difflib
import hmac
import json
import re
import time
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from pydantic import BaseModel, Field, field_validator, model_validator

from api import insights
from api.github_pr import GitHubError, GitHubPR, build_body
from api.jobs import JobManager
from core.config import settings
from orchestrator.evidence import evidence_level
from orchestrator.plan import action_plan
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
    if not re.fullmatch(r"/[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+(?:\.git)?/?", parsed.path):
        raise ValueError("Chemin de dépôt invalide : seuls lettres, chiffres, . _ - sont acceptés")
    return url


class AnalyzeRequest(BaseModel):
    repo_url: str = Field(..., description="URL https du dépôt git")
    max_defects: int | None = Field(None, ge=0, le=100, description="Défauts traités (0 = tous)")
    max_iterations: int | None = Field(None, ge=1, le=10, description="Itérations de réparation par défaut")
    validate_patches: bool = Field(True, description="Valider chaque patch dans la sandbox Docker")
    review_defects: bool = Field(False, description="Pause humaine après la détection : vous choisissez les défauts à réparer")

    symptom: str = Field("", max_length=50_000,
                         description="Test qui échoue, chemin d'un test du dépôt ou message d'erreur : seul ce défaut est cherché")

    modernize: bool = Field(False, description="Moderniser le code ancien (règles Ruff, sans IA) au lieu de chercher des bugs")

    failing_tests: bool = Field(False, description="Réparer d'abord les tests du dépôt déjà en échec ; sans test à réparer, recherche habituelle")

    @model_validator(mode="after")
    def _one_mode(self):
        if self.modernize + self.failing_tests + bool(self.symptom.strip()) > 1:
            raise ValueError("Choisissez un seul mode : moderniser, réparer les tests en échec, ou réparer un symptôme")
        if self.failing_tests and not self.validate_patches:
            raise ValueError("Réparer les tests en échec demande la validation Docker")
        return self

    @field_validator("repo_url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        hosts = [h.strip().lower() for h in settings.API_ALLOWED_HOSTS.split(",") if h.strip()]
        return validate_repo_url(v, settings.API_ALLOW_LOCAL_PATHS, hosts)


class SelectionItem(BaseModel):
    defect_id: str = Field(..., min_length=1, max_length=40)
    hint: str = Field("", max_length=500, description="Indication au système pour guider la réparation")


class SelectionRequest(BaseModel):
    selected: list[SelectionItem] = Field(default_factory=list, description="Défauts à réparer (liste vide = aucun)")


class DecisionRequest(BaseModel):
    defect_id: str = Field(..., min_length=1, max_length=40)
    decision: Literal["accepted", "rejected", "pending"]
    comment: str = Field("", max_length=500)


class PullRequestRequest(BaseModel):
    title: str | None = Field(None, max_length=200)
    base_branch: str | None = Field(None, max_length=100)


def join_diffs(diffs: list[str]) -> str:
    """Un seul diff par fichier : git apply refusait deux corrections du même fichier qui ajoutent un import.
    Chaque diff part du fichier d'ORIGINE : on réunit leurs lignes. Même ligne modifiée deux fois : laissés tels quels, git refuse."""
    by_file: dict[str, list[str]] = {}
    for diff in diffs:
        by_file.setdefault(diff[diff.find("--- "):].split("\n")[0], []).append(diff)
    return "\n".join(_merge_file_diffs(group) or "\n".join(group) if len(group) > 1 else group[0] for group in by_file.values())


def _merge_file_diffs(diffs: list[str]) -> str | None:
    known: dict[int, str] = {}
    deleted: set[int] = set()
    added: dict[int, list[str]] = {}   # numéro de la ligne d'origine qui suit -> lignes ajoutées
    for diff in diffs:
        if "\n\\ No newline" in diff:
            return None
        mine: dict[int, list[str]] = {}
        gone, number = set(), 0
        for line in diff[diff.find("@@ "):].splitlines(keepends=True):
            if start := re.match(r"@@ -(\d+)", line):
                number = int(start.group(1))
            elif line[0] == "+":
                mine.setdefault(number, []).append(line[1:])
            else:
                known[number] = line[1:]
                gone |= {number} if line[0] == "-" else set()
                number += 1
        if gone & deleted:
            return None
        deleted |= gone
        for at, lines in mine.items():
            added[at] = added.get(at, []) + [new for new in lines if new not in added.get(at, [])]
    # Les lignes inconnues (hors contexte) ne servent qu'à garder les bons numéros : jamais affichées
    old = [known.get(n, f"\0{n}") for n in range(1, max(known) + 1)]
    new = [text for n in range(1, len(old) + 2) for text in
           added.get(n, []) + ([old[n - 1]] if n <= len(old) and n not in deleted else [])]
    titles = "".join(d[:d.find("--- ")] for d in diffs)
    head = diffs[0][diffs[0].find("--- "):].split("\n")
    return titles + "".join(difflib.unified_diff(old, new, head[0][4:], head[1][4:]))


OPEN_PATHS = {"/", "/health"}   # sonde de vie : toujours accessibles


def require_api_key(request: Request, x_api_key: str | None = Header(None)) -> None:
    """Quand API_KEY est définie, TOUTE l'API l'exige (lecture comprise : rapports, code et diffs des dépôts
    analysés), sauf / et /health. Sans API_KEY : accès libre, usage local."""
    expected = settings.API_KEY
    if not expected or request.url.path in OPEN_PATHS:
        return
    if not hmac.compare_digest(x_api_key or "", expected):
        raise HTTPException(status_code=401, detail="Clé d'API manquante ou invalide (en-tête X-API-Key)")


def create_app(manager: JobManager | None = None) -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Système intelligent multi-agent de correction de défauts logiciels",
        docs_url="/docs",
        redoc_url="/redoc",
        dependencies=[Depends(require_api_key)],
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
    app.state.github_factory = None   # injectable pour les tests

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
        options: dict[str, object] = {"validate": req.validate_patches}
        if req.modernize:
            options["modernize"] = True
        elif req.symptom.strip():
            options["symptom"] = req.symptom   # un seul défaut, déjà désigné : pas de pause pour choisir
        else:
            if req.failing_tests:
                options["failing_tests"] = True
            if req.review_defects:   # pause seulement si la recherche par les agents a lieu
                options["review"] = True
        if req.max_defects is not None:
            options["max_defects"] = req.max_defects
        if req.max_iterations is not None:
            options["max_iterations"] = req.max_iterations
        job = jobs.submit(req.repo_url, options)
        return {"job_id": job.id, "status": job.status.value, "message": f"Analyse de {req.repo_url} démarrée"}

    @app.get("/jobs")
    def list_jobs():
        return [j.summary() for j in jobs.list()]

    @app.get("/memory")
    def memory():
        return insights.memory_overview(*insights._stores())

    @app.get("/memory/search")
    def memory_search(q: str = Query(..., min_length=2, max_length=500)):
        return insights.memory_search(insights._stores()[0], q)

    @app.get("/benchmarks")
    def benchmarks():
        return insights.benchmark_runs()

    @app.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Analyse inconnue : {job_id}")
        return job.summary()

    @app.get("/jobs/{job_id}/candidates")
    def candidates(job_id: str):
        """Défauts détectés proposés à la sélection humaine (points de contrôle human-in-the-loop)."""
        job = get_job(job_id)
        return {"awaiting_review": job.status.value == "awaiting_review", "candidates": job.candidates,
                "timeout_seconds": jobs.review_timeout}

    @app.post("/jobs/{job_id}/selection")
    def selection(job_id: str, req: SelectionRequest):
        """Valide le choix humain : seuls les défauts sélectionnés seront réparés, avec vos indications."""
        get_job(job_id)
        try:
            job = jobs.submit_selection(job_id, {i.defect_id: i.hint for i in req.selected})
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return job.summary()

    @app.get("/status/{job_id}")
    def status(job_id: str):
        return get_job(job_id).summary()

    @app.get("/events/{job_id}")
    def events(job_id: str, last_event_id: int = -1,
               header_last_id: str | None = Header(None, alias="Last-Event-ID")):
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
        job = get_job(job_id)
        report = get_report(job_id)
        data = json.loads(report.model_dump_json())
        for raw, outcome in zip(data["outcomes"], report.outcomes):
            raw["evidence"] = evidence_level(outcome)                       # échelle de preuve L0..L3
            raw["decision"] = job.decisions.get(outcome.defect.id)          # décision humaine éventuelle
        data["plan"] = action_plan(report)
        return JSONResponse(data)

    def accepted_patches(job):
        report = get_report(job.id)
        out = []
        for o in report.outcomes:
            d = job.decisions.get(o.defect.id)
            if d and d["decision"] == "accepted" and o.final_patch is not None:
                out.append(o)
        return out

    @app.post("/results/{job_id}/decisions")
    def decide(job_id: str, req: DecisionRequest):
        job = get_job(job_id)
        report = get_report(job_id)
        outcome = next((o for o in report.outcomes if o.defect.id == req.defect_id), None)
        if outcome is None:
            raise HTTPException(status_code=404, detail=f"Défaut inconnu : {req.defect_id}")
        if req.decision == "accepted" and outcome.final_patch is None:
            raise HTTPException(status_code=422, detail="Aucun patch à accepter pour ce défaut")
        job.decisions[req.defect_id] = {"decision": req.decision, "comment": req.comment, "ts": round(time.time(), 3)}
        jobs.save(job)   # la décision humaine survit à un redémarrage
        return {"defect_id": req.defect_id, **job.decisions[req.defect_id]}

    @app.get("/results/{job_id}/decisions")
    def list_decisions(job_id: str):
        return get_job(job_id).decisions

    @app.get("/results/{job_id}/patches.diff")
    def patches_diff(job_id: str):
        """Diff unifié des corrections ACCEPTÉES, applicable avec `git apply`."""
        job = get_job(job_id)
        chunks = []
        for o in accepted_patches(job):
            chunks.append(f"# {o.defect.id} - preuve {evidence_level(o)['level'] or '-'}\n{o.final_patch.unified_diff}")
        if not chunks:
            raise HTTPException(status_code=422, detail="Aucune correction acceptée : acceptez-en au moins une.")
        return Response(join_diffs(chunks), media_type="text/x-diff; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="corrections-{job_id}.diff"'})

    @app.post("/results/{job_id}/pull-request")
    def pull_request(job_id: str, req: PullRequestRequest):
        """Crée une Pull Request (nouvelle branche) avec les corrections acceptées. La fusion reste humaine."""
        job = get_job(job_id)
        if not settings.GITHUB_TOKEN:
            raise HTTPException(status_code=503, detail="Création de Pull Request désactivée : GITHUB_TOKEN non configuré")
        accepted = accepted_patches(job)
        if not accepted:
            raise HTTPException(status_code=422, detail="Aucune correction acceptée : acceptez-en au moins une.")
        items = [{"defect_id": o.defect.id, "file": o.final_patch.file_path.replace("\\", "/"),
                  "level": evidence_level(o)["level"], "explanation": o.final_patch.explanation} for o in accepted]
        try:
            gh = (app.state.github_factory or GitHubPR)(settings.GITHUB_TOKEN)
            commit = getattr(job.report, "commit_hash", "") or None
            commit = None if commit == "unknown_commit" else commit
            return gh.create_pull_request(
                # Tests déjà dans le dépôt : ne pas les copier une 2e fois dans la PR
                job.repo_url, [o.final_patch.model_copy(update={"repro_test_code": ""}) if job.options.get("failing_tests") and o.defect.linter_rule == "SYMPTOM"
                               else o.final_patch for o in accepted],
                title=req.title or f"Corrections automatiques ({len(accepted)}) - analyse {job_id}",
                body=build_body(job_id, items), base=req.base_branch, commit_sha=commit)
        except GitHubError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e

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
