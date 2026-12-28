"""
Tests de la boucle humaine : niveau de preuve, décisions, export du patch, Pull Request (faux GitHub).
Lancer : pytest tests/test_us15_human_loop.py -q
"""

import base64
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.github_pr import GitHubError, GitHubPR, apply_patch_to_text, parse_repo
from api.jobs import Job, JobManager, JobStatus
from core.config import settings
from core.schemas import DefectStatus, PipelineStatus, RepairPatch, ValidationResult, ValidationVerdict
from orchestrator.evidence import evidence_level

SRC = "import os\n\ndef f(x):\n    return x / 0\n"


def patch(**kw):
    base = dict(defect_id="DEF-001", file_path="src\\m.py", search_block="    return x / 0",
                replace_block="    return secrets.randbelow(x)", explanation="fix", is_syntax_valid=True,
                unified_diff="--- a/m.py\n+++ b/m.py\n@@\n-    return x / 0\n+    return 0\n",
                add_imports=["import secrets"])
    base.update(kw)
    return RepairPatch(**base)


def validation(verdict, reason="ok"):
    return ValidationResult(defect_id="DEF-001", patch_id="P", verdict=verdict, repro_test_before=False,
                            repro_test_after=True, regression_found=False, tests_passed_before=1,
                            tests_passed_after=1, tests_failed_after=0, duration_seconds=1.0, reason=reason)


def outcome(did="DEF-001", status=DefectStatus.FIXED, p=None, v=None):
    defect = SimpleNamespace(id=did, severity=None, file_path="src/m.py", line_start=4, description="bug", linter_rule="")
    return SimpleNamespace(defect=defect, analysis=None, status=status, final_patch=p, validation=v)


# ---------------- échelle de preuve ----------------

def test_niveaux_de_preuve():
    assert evidence_level(outcome(p=None))["level"] is None
    assert evidence_level(outcome(p=patch(), v=validation(ValidationVerdict.ACCEPTED)))["level"] == "L3"
    assert evidence_level(outcome(p=patch(), v=validation(
        ValidationVerdict.ACCEPTED, "Suite complète trop longue : régressions vérifiées sur 2 fichier(s)")))["level"] == "L2"
    assert evidence_level(outcome(p=patch(), v=validation(ValidationVerdict.AUDIT_ONLY)))["level"] == "L1"
    assert evidence_level(outcome(p=patch(static_issues=["x"]), v=validation(ValidationVerdict.AUDIT_ONLY)))["level"] == "L0"
    assert evidence_level(outcome(p=patch(), v=validation(ValidationVerdict.REJECTED)))["level"] is None
    assert evidence_level(outcome(p=patch(is_syntax_valid=False)))["level"] is None


# ---------------- API ----------------

class _Mgr(JobManager):
    def submit(self, repo_url, options=None):   # pas d'exécution réelle
        raise NotImplementedError


def make_client(monkeypatch, with_patch=True):
    monkeypatch.setattr(settings, "API_KEY", "")
    mgr = _Mgr()
    job = Job(id="job1", repo_url="https://github.com/octo/demo", options={}, status=JobStatus.COMPLETED)
    p = patch() if with_patch else None
    job.report = SimpleNamespace(
        status=PipelineStatus.COMPLETED, baseline_failures=[], baseline_failed=0, baseline_passed=1, language="python", outcomes=[outcome(p=p, v=validation(ValidationVerdict.ACCEPTED))],
        model_dump_json=lambda indent=None: '{"outcomes":[{"defect":{"id":"DEF-001"}}]}', message="")
    mgr._jobs["job1"] = job
    app = create_app(mgr)
    return TestClient(app), app, job


def test_decision_et_resultats_enrichis(monkeypatch):
    client, _, _ = make_client(monkeypatch)
    r = client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "accepted", "comment": "ok"})
    assert r.status_code == 200 and r.json()["decision"] == "accepted"
    data = client.get("/results/job1").json()
    assert data["outcomes"][0]["evidence"]["level"] == "L3"
    assert data["outcomes"][0]["decision"]["decision"] == "accepted"
    assert client.post("/results/job1/decisions", json={"defect_id": "NOPE", "decision": "accepted"}).status_code == 404
    assert client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "peut-etre"}).status_code == 422


def test_export_diff_seulement_si_accepte(monkeypatch):
    client, _, _ = make_client(monkeypatch)
    assert client.get("/results/job1/patches.diff").status_code == 422
    client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "accepted"})
    r = client.get("/results/job1/patches.diff")
    assert r.status_code == 200 and "DEF-001 - preuve L3" in r.text and "+    return 0" in r.text


def test_pull_request_desactivee_sans_jeton(monkeypatch):
    client, _, _ = make_client(monkeypatch)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "")
    client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "accepted"})
    assert client.post("/results/job1/pull-request", json={}).status_code == 503


def test_pull_request_exige_une_correction_acceptee(monkeypatch):
    client, _, _ = make_client(monkeypatch)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "t")
    assert client.post("/results/job1/pull-request", json={}).status_code == 422


class FakeResp:
    def __init__(self, data, code=200):
        self.data, self.status_code = data, code

    def json(self):
        return self.data


class FakeSession:
    def __init__(self):
        self.calls = []
        self.file = SRC

    def request(self, method, url, headers=None, timeout=None, json=None):
        self.calls.append((method, url.replace("https://api.github.com", ""), json))
        path = url.replace("https://api.github.com", "")
        if method == "GET" and path.endswith("/repos/octo/demo"):
            return FakeResp({"default_branch": "main"})
        if method == "GET" and "/git/ref/heads/main" in path:
            return FakeResp({"object": {"sha": "abc"}})
        if method == "GET" and "/contents/src/m.py" in path:
            return FakeResp({"content": base64.b64encode(self.file.encode()).decode(), "sha": "fsha"})
        if method == "POST" and path.endswith("/pulls"):
            return FakeResp({"html_url": "https://github.com/octo/demo/pull/7", "number": 7})
        return FakeResp({})


def test_pull_request_complete_avec_faux_github(monkeypatch):
    client, app, _ = make_client(monkeypatch)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "secret-token")
    sess = FakeSession()
    app.state.github_factory = lambda token: GitHubPR(token, session=sess)
    client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "accepted"})
    r = client.post("/results/job1/pull-request", json={"title": "T"})
    assert r.status_code == 200 and r.json()["url"].endswith("/pull/7") and r.json()["base"] == "main"
    put = next(c for c in sess.calls if c[0] == "PUT")
    new_text = base64.b64decode(put[2]["content"]).decode()
    assert "import secrets" in new_text and "secrets.randbelow(x)" in new_text      # import ajouté
    assert put[2]["branch"].startswith("multiagent-fix-")
    pr = next(c for c in sess.calls if c[1].endswith("/pulls"))
    assert pr[2]["title"] == "T" and "approuvées par un humain" in pr[2]["body"]
    assert "secret-token" not in str(r.json())                                        # jamais renvoyé


def test_erreur_github_devient_502(monkeypatch):
    client, app, _ = make_client(monkeypatch)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "t")

    class Boom:
        def __init__(self, token): pass
        def create_pull_request(self, *a, **k): raise GitHubError("GitHub POST /git/refs -> 403 forbidden")

    app.state.github_factory = Boom
    client.post("/results/job1/decisions", json={"defect_id": "DEF-001", "decision": "accepted"})
    r = client.post("/results/job1/pull-request", json={})
    assert r.status_code == 502 and "403" in r.json()["detail"]


def test_utilitaires_github():
    assert parse_repo("https://github.com/octo/demo.git") == ("octo", "demo")
    assert parse_repo("git@github.com:octo/demo") == ("octo", "demo")
    try:
        parse_repo("https://gitlab.com/a/b")
        assert False
    except GitHubError:
        pass
    assert apply_patch_to_text(SRC.replace("\n", "\r\n"), patch()).count("\r\n") == 5      # fins de ligne conservées
    try:
        apply_patch_to_text("x = 1\n", patch())
        assert False
    except GitHubError:
        pass


# ---------------- annulation ----------------

def test_orchestrateur_annule_et_produit_un_rapport_partiel():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us08_pipeline import build

    orch, _ = build(n_defects=3)
    orch.cancel()
    report = orch.run("x")
    assert report.status == PipelineStatus.PARTIAL and "annulée" in report.message.lower()


def test_annulation_d_un_job_en_cours(monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()

    class Slow:
        cancelled = False

        def __init__(self, on_event=None, **kw):
            pass

        def cancel(self):
            self.cancelled = True
            release.set()

        def run(self, url):
            started.set()
            release.wait(5)
            return SimpleNamespace(message="partiel", status=PipelineStatus.PARTIAL)

    monkeypatch.setattr(settings, "API_KEY", "")
    mgr = JobManager(factory=lambda **kw: Slow(**kw))
    client = TestClient(create_app(mgr))
    job_id = client.post("/analyze", json={"repo_url": "https://github.com/octo/demo"}).json()["job_id"]
    assert started.wait(5)
    assert client.post(f"/jobs/{job_id}/cancel").status_code == 200
    job = mgr.get(job_id)
    for _ in range(50):
        if job.done:
            break
        import time as _t
        _t.sleep(0.05)
    assert job.done and job.orchestrator.cancelled
    assert client.post("/jobs/inconnu/cancel").status_code == 404


@pytest.mark.parametrize("bloque", ["detection", "baseline", "reparation"])
def test_annulation_rend_la_main_meme_si_une_etape_est_bloquee(bloque):
    """Cas réel (click) : annulée pendant la détection, l'analyse restait « En cours » et bloquait la file."""
    import threading
    import time as _t
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us08_pipeline import build

    entered, release, events = threading.Event(), threading.Event(), []
    orch, parts = build(n_defects=2, on_event=lambda *e: events.append(e))
    agent, name = {"detection": (parts["detector"], "detect_in_code"),
                   "baseline": (parts["validator"], "compute_baseline"),
                   "reparation": (parts["generator"], "generate")}[bloque]
    original = getattr(agent, name)

    def slow(*a, **k):
        entered.set()
        release.wait(20)
        return original(*a, **k)

    setattr(agent, name, slow)
    out = {}
    runner = threading.Thread(target=lambda: out.update(report=orch.run("x")), daemon=True)
    runner.start()
    try:
        assert entered.wait(10)
        t0 = _t.monotonic()
        orch.cancel()
        runner.join(5)
        assert "report" in out and _t.monotonic() - t0 < 5
        assert out["report"].status == PipelineStatus.PARTIAL and "annulée" in out["report"].message
        count = len(events)
    finally:
        release.set()
    _t.sleep(0.5)
    assert len(events) == count   # l'étape abandonnée n'écrit plus dans l'analyse terminée


def test_annulee_pendant_la_detection_n_attend_pas_la_selection_humaine():
    from api.jobs import Job
    mgr = JobManager(factory=lambda **kw: None, store_dir="", review_timeout=30)
    job = Job(id="j", repo_url="x", options={})
    job.cancel_requested = True
    assert mgr._await_selection(job, [], []) == {}


def test_routeur_ne_lance_plus_d_appel_apres_annulation(monkeypatch):
    from llm.llm_router import LLMRouter
    router = LLMRouter(task="detection", policy="local_only")
    monkeypatch.setattr(router, "_try_local", lambda *a: pytest.fail("appel lancé après annulation"))
    router.should_stop = lambda: True
    assert router.chat("x")[0] is None
