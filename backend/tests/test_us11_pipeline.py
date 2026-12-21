"""
backend/tests/test_us11_pipeline.py
Suite de tests US11 - Interface web : API (T3.1) et rapport exportable (T3.4).
Orchestrateur remplace par un double : aucun LLM, aucun Docker, aucun reseau.
(Les ecrans React T3.2/T3.3 sont verifies par `npm run build` et `npm run lint`.)
"""

import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from api.app import create_app, validate_repo_url
from api.jobs import JobManager
from core.schemas import (
    DefectCandidate, DefectOutcome, DefectStatus, DefectType, PipelineReport, PipelineStage, PipelineStatus,
    RepairAttempt, RepairPatch, ValidationResult, ValidationVerdict,
)

SEP = "=" * 70


def check(cond, msg):
    assert cond, msg
    print(f"  ✅ {msg}")


def make_report(url="https://github.com/o/r", status=PipelineStatus.COMPLETED) -> PipelineReport:
    d = DefectCandidate(id="DEF-001", file_path="app/calc.py", line_start=2, line_end=2,
                        code_snippet="return eval(expr)", defect_type=DefectType.SECURITY, linter_rule="S307",
                        description="eval dangereux", evidence="S307", confidence=0.9)
    patch = RepairPatch(defect_id="DEF-001", file_path="app/calc.py", search_block="return eval(expr)",
                        replace_block="return int(expr)", explanation="x",
                        unified_diff="--- a/app/calc.py\n+++ b/app/calc.py\n@@ -1,2 +1,2 @@\n-    return eval(expr)\n+    return int(expr)\n")
    val = ValidationResult(defect_id="DEF-001", patch_id=patch.patch_id, verdict=ValidationVerdict.ACCEPTED,
                           repro_test_before=False, repro_test_after=True, regression_found=False,
                           tests_passed_before=3, tests_passed_after=4, tests_failed_after=0, duration_seconds=2.0)
    out = DefectOutcome(defect=d, status=DefectStatus.FIXED, final_patch=patch, validation=val,
                        attempts=[RepairAttempt(iteration=1, outcome="ok", verdict=ValidationVerdict.ACCEPTED)],
                        reason="Corrigé et prouvé")
    now = datetime.now(timezone.utc)
    return PipelineReport(run_id="run1", repo_url=url, status=status, stage_reached=PipelineStage.DONE,
                          started_at=now, finished_at=now, defects_detected=1, outcomes=[out],
                          message="1 corrigé(s) et prouvé(s)")


class FakeOrchestrator:
    gate = None  # threading.Event éventuel pour bloquer l'exécution

    def __init__(self, on_event, **options):
        self.on_event, self.options = on_event, options

    def run(self, url):
        self.on_event("INGESTION", "Clonage", 5)
        if FakeOrchestrator.gate is not None:
            FakeOrchestrator.gate.wait(10)
        self.on_event("DETECTION", "1 défaut", 40)
        self.on_event("REPAIR", "Réparation DEF-001", 70)
        return make_report(url)


def wait_done(client, job_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/status/{job_id}").json()
        if s["status"] in ("completed", "failed"):
            return s
        time.sleep(0.05)
    raise AssertionError("tache non terminee")


def stream_text(client, url):
    with client.stream("GET", url) as resp:
        return resp, "".join(resp.iter_text())


def test_t31_api():
    print(f"\n{SEP}\n  T3.1 - API FastAPI\n{SEP}")
    mgr = JobManager(factory=FakeOrchestrator, max_workers=1)
    client = TestClient(create_app(mgr))

    check(client.get("/health").json() == {"status": "healthy"} and client.get("/").json()["status"] == "running",
          "/health et / répondent")

    # --- validation des URL (sécurité) ---
    hosts = ["github.com", "gitlab.com"]
    bad_urls = ["C:/Users/moi/depot", "/etc/passwd", "file:///etc", "git@github.com:o/r.git",
                "http://github.com/o/r", "https://evil.com/o/r", "https://github.com/seul",
                "https://user:pw@github.com/o/r", "https://github.com/o/r?x=1", ""]
    for bad in bad_urls:
        try:
            validate_repo_url(bad, False, hosts)
            check(False, f"URL refusée : {bad!r}")
        except ValueError:
            pass
    print(f"  ✅ {len(bad_urls)} URL dangereuses refusées (chemin local, file://, ssh, http, hôte inconnu, identifiants...)")
    check(validate_repo_url("https://github.com/o/r.git", False, hosts) == "https://github.com/o/r.git",
          "URL github https acceptée")
    check(validate_repo_url("C:/dev/depot", True, hosts) == "C:/dev/depot", "chemin local accepté seulement en mode dev")
    check(client.post("/analyze", json={"repo_url": "/etc/passwd"}).status_code == 422,
          "POST /analyze avec un chemin local -> 422")
    check(client.post("/analyze", json={"repo_url": "https://github.com/o/r", "max_defects": -1}).status_code == 422,
          "borne max_defects contrôlée")
    check(client.post("/analyze", json={}).status_code == 422, "repo_url obligatoire")

    # --- cycle complet ---
    FakeOrchestrator.gate = threading.Event()
    r = client.post("/analyze", json={"repo_url": "https://github.com/o/r", "max_defects": 3, "validate_patches": False})
    check(r.status_code == 202 and len(r.json()["job_id"]) == 8, "POST /analyze -> 202 + job_id")
    jid = r.json()["job_id"]
    time.sleep(0.3)
    s = client.get(f"/status/{jid}").json()
    check(s["status"] == "running" and s["stage"] == "INGESTION" and s["progress"] == 5,
          "GET /status en cours : étape et progression")
    check(client.get(f"/results/{jid}").status_code == 409, "résultats pas prêts -> 409")
    r2 = client.post("/analyze", json={"repo_url": "https://github.com/o/autre"}).json()["job_id"]
    check(client.get(f"/status/{r2}").json()["status"] == "queued", "2e analyse en file d'attente (1 seule à la fois)")
    FakeOrchestrator.gate.set()
    s = wait_done(client, jid)
    check(s["status"] == "completed" and s["pipeline_status"] == "COMPLETED" and s["defects_detected"] == 1,
          "analyse terminée : statut et défauts détectés")
    wait_done(client, r2)
    FakeOrchestrator.gate = None
    check(mgr.get(jid).options == {"validate": False, "max_defects": 3}, "options transmises à l'orchestrateur")

    res = client.get(f"/results/{jid}").json()
    check(res["outcomes"][0]["status"] == "FIXED" and res["outcomes"][0]["validation"]["verdict"] == "ACCEPTED",
          "GET /results : rapport structuré (défaut, patch, validation)")
    check("unified_diff" in res["outcomes"][0]["final_patch"], "le diff est dans le rapport")

    # --- flux SSE ---
    resp, body = stream_text(client, f"/events/{jid}")
    check(resp.headers["content-type"].startswith("text/event-stream"), "/events : flux text/event-stream")
    events = [json.loads(l[6:]) for l in body.splitlines() if l.startswith("data: ") and '"seq"' in l]
    check([e["stage"] for e in events] == ["STARTING", "INGESTION", "DETECTION", "REPAIR", "DONE"],
          "tous les événements de progression diffusés dans l'ordre")
    check("event: end" in body, "événement final 'end' envoyé")
    _, part = stream_text(client, f"/events/{jid}?last_event_id=3")
    check('"stage": "REPAIR"' not in part and '"stage": "DONE"' in part, "reprise du flux après last_event_id")
    with client.stream("GET", f"/events/{jid}", headers={"Last-Event-ID": "3"}) as resp:
        part = "".join(resp.iter_text())
    check('"stage": "DONE"' in part and '"stage": "REPAIR"' not in part,
          "reprise automatique du navigateur (en-tête Last-Event-ID : dernier événement reçu)")

    # --- rapports exportables (T3.4) ---
    md = client.get(f"/results/{jid}/report.md")
    check(md.status_code == 200 and "attachment" in md.headers["content-disposition"] and "DEF-001" in md.text
          and "```diff" in md.text, "rapport Markdown téléchargeable avec le diff")
    js = client.get(f"/results/{jid}/report.json")
    check(js.status_code == 200 and json.loads(js.text)["run_id"] == "run1"
          and "attachment" in js.headers["content-disposition"], "rapport JSON téléchargeable")

    check(client.get("/status/inconnu").status_code == 404 and client.get("/events/x").status_code == 404
          and client.get("/results/x").status_code == 404, "tâche inconnue -> 404")
    listed = client.get("/jobs").json()
    check(len(listed) == 2 and listed[0]["job_id"] == r2, "historique : tâches les plus récentes d'abord")
    mgr.shutdown()


def test_t31_errors_and_limits():
    print(f"\n{SEP}\n  T3.1 - Erreurs et limites\n{SEP}")

    def boom(on_event, **o):
        raise RuntimeError("fabrique cassée")

    mgr = JobManager(factory=boom, max_workers=1)
    client = TestClient(create_app(mgr))
    jid = client.post("/analyze", json={"repo_url": "https://github.com/o/r"}).json()["job_id"]
    s = wait_done(client, jid)
    check(s["status"] == "failed" and "fabrique cassée" in s["error"], "erreur inattendue -> tâche 'failed' avec message")
    r = client.get(f"/results/{jid}")
    check(r.status_code == 422 and "fabrique cassée" in r.json()["detail"], "pas de rapport -> 422 explicite")
    _, body = stream_text(client, f"/events/{jid}")
    check('"stage": "FAILED"' in body and "event: end" in body, "le flux se termine aussi en cas d'échec")
    mgr.shutdown()

    class Rejecting(FakeOrchestrator):
        def run(self, url):
            rep = make_report(url, PipelineStatus.REJECTED)
            rep.outcomes = []
            rep.message = "Dépôt refusé"
            return rep

    mgr = JobManager(factory=Rejecting, max_workers=1)
    client = TestClient(create_app(mgr))
    jid = client.post("/analyze", json={"repo_url": "https://github.com/o/r"}).json()["job_id"]
    s = wait_done(client, jid)
    check(s["status"] == "completed" and s["pipeline_status"] == "REJECTED", "dépôt refusé : rapport disponible")
    check(client.get(f"/results/{jid}/report.md").status_code == 200, "rapport Markdown même sans défaut")
    mgr.shutdown()

    mgr = JobManager(factory=FakeOrchestrator, max_workers=1, max_jobs=3)
    client = TestClient(create_app(mgr))
    ids = []
    for _ in range(5):
        ids.append(client.post("/analyze", json={"repo_url": "https://github.com/o/r"}).json()["job_id"])
        wait_done(client, ids[-1])
    check(len(mgr.list()) <= 4 and client.get(f"/status/{ids[0]}").status_code == 404,
          "historique borné : les plus anciennes tâches terminées sont purgées")
    mgr.shutdown()

    app = create_app(JobManager(factory=FakeOrchestrator))
    r = TestClient(app).options("/analyze", headers={"Origin": "http://localhost:5173",
                                                     "Access-Control-Request-Method": "POST"})
    check(r.headers.get("access-control-allow-origin") == "http://localhost:5173", "CORS ouvert pour le front React")
    r = TestClient(app).options("/analyze", headers={"Origin": "http://site-inconnu.com",
                                                     "Access-Control-Request-Method": "POST"})
    check("access-control-allow-origin" not in r.headers, "CORS fermé aux autres origines")


if __name__ == "__main__":
    tests = [("T3.1 / T3.4", test_t31_api), ("T3.1-erreurs", test_t31_errors_and_limits)]
    passed = 0
    for label, fn in tests:
        try:
            fn()
            passed += 1
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"\n  ❌ ECHEC [{label}] : {e!r}")
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US11 API : 100% SUCCÈS !")
    print(SEP)
    sys.exit(0 if passed == len(tests) else 1)
