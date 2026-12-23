"""
US23 — Fiabilité : un test par défaut corrigé lors de l'audit (détection, preuve, sécurité, PR, routeur, robustesse).
Chaque test échoue sur le code d'avant la correction.
"""

import json
import time

import pytest

from core.config import settings
from core.schemas import (DefectCandidate, DefectType, DetectionSource, RepairPatch,
                          TestRunResult, ValidationVerdict)


# ---------------- Détection ----------------

def test_cache_refuse_la_reponse_d_un_modele_faible(tmp_path, monkeypatch):
    from analyzer import detection_cache
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    detection_cache.put("p", '[{"line_start": 1}]', "qwen2.5-coder:7b [Ollama]", empty=False)
    assert detection_cache.get("p") is None                     # réponse partielle d'un modèle faible : jamais gardée
    detection_cache.put("p", "[]", "openai/gpt-oss-120b [Cloud]", empty=True)
    assert detection_cache.get("p") == "[]"


def test_bug_llm_pas_masque_par_un_avertissement_de_style():
    from analyzer.defect_filter import DefectFilter
    base = dict(file_path="m.py", line_start=5, line_end=5, code_snippet="x", evidence="e")
    lint = DefectCandidate(id="L1", defect_type=DefectType.STYLE_VIOLATION, linter_rule="E501",
                           description="Line too long", confidence=0.6,
                           detection_source=DetectionSource.LINTER, **base)
    llm = DefectCandidate(id="M1", defect_type=DefectType.LOGIC_ERROR, linter_rule="LLM_DETECT",
                          description="borne fausse", confidence=0.9,
                          detection_source=DetectionSource.LLM, **base)
    out = DefectFilter().filter_and_score([], static_candidates=[lint], llm_candidates=[llm])
    assert any(c.defect_type == DefectType.LOGIC_ERROR and c.description == "borne fausse" for c in out)


def test_un_element_invalide_ne_perd_pas_les_autres():
    from analyzer.llm_detector import LLMDetector
    d = LLMDetector.__new__(LLMDetector)          # sans routeur ni RAG
    raw = ('Voir [1].\n[{"line_start": "12-14", "description": "a"},'
           ' {"line_start": 2, "code_snippet": "return x", "description": "b", "evidence": "e", "confidence": 0.9}]')
    out = d._parse_llm_response(raw, "m.py", "python", "", code="def f(x):\n    return x\n")
    assert [c.description for c in out] == ["b"]


def test_tri_voit_la_docstring_de_la_fonction(tmp_path):
    from analyzer.defect_triage import DefectTriager
    body = ('def tarif(age):\n    """Réduction pour 65 ans et plus."""\n'
            + "    x = 1\n" * 10 + "    return age > 65\n")
    (tmp_path / "p.py").write_text(body, encoding="utf-8")
    c = DefectCandidate(id="DEF-001", file_path="p.py", line_start=13, line_end=13,
                        code_snippet="return age > 65", defect_type=DefectType.LOGIC_ERROR,
                        description="d", evidence="e", confidence=0.9)
    assert "65 ans et plus" in DefectTriager._context(str(tmp_path), c)


def test_tri_utilise_les_modeles_de_detection():
    from llm.llm_router import TASK_COMPLEXITY
    assert TASK_COMPLEXITY["triage"] == "complex"               # jamais le modèle local d'abord en politique frugale


# ---------------- Preuve et validation ----------------

def test_preuve_sans_verification_des_regressions_pas_acceptee(tmp_path):
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import TestBaseline, ValidationAgent
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    patch = RepairPatch(patch_id="P1", defect_id="DEF-001", file_path="calc.py",
                        search_block="    return 1\n", replace_block="    return 2\n", explanation="x",
                        repro_test_code="from calc import f\n\n\ndef test_f():\n    assert f() == 2\n",
                        repro_test_file="tests/test_repro_calc.py", is_syntax_valid=True)
    # suite d'origine « trop longue » (999 s) et aucun test lié au module : aucune régression vérifiable
    baseline = TestBaseline(test_run=TestRunResult(passed=1, passed_tests=["t::a"], duration_seconds=999,
                                                   exit_code=0, mode="local"))
    agent = ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=str(tmp_path / "ws"))
    v = agent.validate(str(repo), patch, baseline)
    assert v.repro_test_after and not v.repro_test_before            # le patch corrige bien le test rouge...
    assert v.verdict == ValidationVerdict.AUDIT_ONLY and v.regression_scope == "none"   # ... mais n'est pas « prouvé »

    from orchestrator.evidence import evidence_level
    from types import SimpleNamespace
    assert evidence_level(SimpleNamespace(final_patch=patch, validation=v))["level"] == "L2"



# ---------------- Sécurité ----------------

def test_cle_api_protege_aussi_la_lecture(monkeypatch):
    from fastapi.testclient import TestClient
    from api.app import create_app
    from api.jobs import JobManager
    monkeypatch.setattr(settings, "API_KEY", "k")
    client = TestClient(create_app(JobManager(store_dir="")))
    assert client.get("/health").status_code == 200
    assert client.get("/jobs").status_code == 401                 # rapports et code des dépôts : protégés
    assert client.get("/results/inconnu/report.md").status_code == 401
    assert client.get("/jobs", headers={"X-API-Key": "k"}).status_code == 200


# ---------------- Pull Request ----------------

class _Resp:
    def __init__(self, code, data=None):
        self.status_code, self._data = code, data or {}

    def json(self):
        return self._data


def _patch(**kw):
    base = dict(patch_id="P1", defect_id="DEF-001", file_path="m.py", search_block="a = 1",
                replace_block="a = 2", explanation="x")
    base.update(kw)
    return RepairPatch(**base)


def test_pr_echouee_supprime_sa_branche():
    from api.github_pr import GitHubError, GitHubPR

    class Session:
        calls = []

        def request(self, method, url, **kw):
            Session.calls.append(method)
            if method == "GET" and "/contents/" in url:
                return _Resp(404, {"message": "Not Found"})
            return _Resp(204 if method == "DELETE" else 201)

    with pytest.raises(GitHubError):
        GitHubPR("t", session=Session()).create_pull_request(
            "https://github.com/o/r", [_patch()], "T", "B", base="main", commit_sha="abc")
    assert "DELETE" in Session.calls                               # pas de branche orpheline


def test_pr_part_du_commit_analyse_et_contient_les_tests():
    import base64
    from api.github_pr import GitHubPR

    class Session:
        calls = []

        def request(self, method, url, json=None, **kw):
            Session.calls.append((method, url.replace("https://api.github.com", ""), json))
            if method == "GET" and "/contents/m.py" in url:
                return _Resp(200, {"content": base64.b64encode(b"a = 1\n").decode(), "sha": "fsha"})
            if method == "POST" and url.endswith("/pulls"):
                return _Resp(201, {"html_url": "u", "number": 1})
            return _Resp(201)

    GitHubPR("t", session=Session()).create_pull_request(
        "https://github.com/o/r", [_patch(repro_test_code="def test_a():\n    assert True\n",
                                          repro_test_file="tests/test_repro_m.py")],
        "T", "B", base="main", commit_sha="c0ffee")
    ref = next(c for c in Session.calls if c[1].endswith("/git/refs"))
    assert ref[2]["sha"] == "c0ffee"                               # branche depuis le commit analysé
    assert not any("/git/ref/heads/" in c[1] for c in Session.calls)
    assert any(c[0] == "PUT" and c[1].endswith("tests/test_repro_m_def_001.py") for c in Session.calls)


# ---------------- IA frugale ----------------

def test_pause_de_quota_partagee_entre_agents(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "GROQ_API_KEY", "k")
    r1, r2 = LLMRouter(task="analysis"), LLMRouter(task="patch")
    assert r1.cloud and r2.cloud and r1.cloud[0] is not r2.cloud[0]       # connecteurs distincts par agent
    for c in r1.cloud:                                                     # un agent a vu un 429 partout
        LLMRouter._UNTIL[LLMRouter._key(c)] = time.monotonic() + 100
    for c in r2.cloud:
        monkeypatch.setattr(c, "chat", lambda *a, **k: pytest.fail("quota en pause : aucun appel attendu"))
    assert r2._try_cloud([{"role": "user", "content": "x"}], 0.1) is None


# ---------------- Ingestion ----------------

def test_depot_non_python_refuse_en_v1(tmp_path):
    from analyzer.preflight_checker import PreflightChecker
    from core.schemas import PreflightStatus
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "index.js").write_text("module.exports = 1\n", encoding="utf-8")
    rep = PreflightChecker().check(str(tmp_path))
    assert rep.status == PreflightStatus.REJECTED and "Python" in rep.message


# ---------------- Robustesse ----------------

def test_analyse_interrompue_marquee_echouee(tmp_path):
    from api.jobs import JobManager, JobStatus
    (tmp_path / "ab12.json").write_text(json.dumps(
        {"id": "ab12", "repo_url": "https://github.com/o/r", "status": "running"}), encoding="utf-8")
    job = JobManager(store_dir=str(tmp_path)).get("ab12")
    assert job.status == JobStatus.FAILED and "redémarrage" in job.error


def test_analyse_en_cours_sauvegardee_des_le_demarrage(tmp_path):
    import threading
    from api.jobs import JobManager
    started, release = threading.Event(), threading.Event()

    class Slow:
        def run(self, url):
            started.set()
            release.wait(5)
            raise RuntimeError("fin")

    mgr = JobManager(factory=lambda **kw: Slow(), store_dir=str(tmp_path))
    job = mgr.submit("https://github.com/o/r")
    assert started.wait(5)
    saved = json.loads((tmp_path / f"{job.id}.json").read_text(encoding="utf-8"))
    release.set()
    mgr.shutdown()
    assert saved["status"] == "running"


def test_cache_des_dependances_purge_les_vieux_dossiers(tmp_path):
    import os
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import ValidationAgent
    cache = tmp_path / ".deps_cache"
    old, recent = cache / "old", cache / "recent"
    for d in (old, recent):
        d.mkdir(parents=True)
        (d / ".ok").write_text("ok", encoding="utf-8")
    past = time.time() - 40 * 86400
    for p in (old / ".ok", old):
        os.utime(p, (past, past))
    ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=str(tmp_path))._purge_deps_cache()
    assert not old.exists() and recent.exists()


# ---------------- plugin pytest cassé du dépôt (cas réel : dbader/schedule et pytest-flake8) ----------------

def test_plugin_pytest_casse_desactive_puis_relance(tmp_path):
    from validation.sandbox_runner import SandboxRunner, broken_plugin
    crash = ("Error while loading plugin \"pytest11\".\npluggy._manager.PluginValidationError: Plugin 'flake8' for hook "
             "'pytest_collect_file'")
    assert broken_plugin(crash) == "flake8" and broken_plugin("1 passed") is None
    runner = SandboxRunner(mode="local")
    calls = []

    def fake(ws, deps, args, limit):
        calls.append(args)
        return (0, "1 passed", False) if "no:flake8" in args else (1, crash, False)
    runner._run_local = fake
    first = runner.run_pytest(str(tmp_path), deps_dir="d")
    assert len(calls) == 2 and first.exit_code == 0 and "flake8" in first.output
    runner.run_pytest(str(tmp_path), deps_dir="d")      # le plugin cassé est retenu : aucun nouvel échec à payer
    assert len(calls) == 3 and "no:flake8" in calls[2]


def test_plugin_casse_toujours_present_ne_boucle_pas(tmp_path):
    from validation.sandbox_runner import SandboxRunner
    runner = SandboxRunner(mode="local")
    calls = []
    runner._run_local = lambda ws, deps, args, limit: calls.append(args) or (1, "PluginValidationError: Plugin 'x' ", False)
    runner.run_pytest(str(tmp_path), deps_dir="d")
    assert len(calls) == 2


def test_installation_partielle_gardee_si_les_tests_tournent(tmp_path):
    """Cas réel (dbader/schedule) : typed-ast ne compile pas, mais 100+ tests passent ; ne pas tout réinstaller."""
    from core.schemas import TestRunResult
    from validation.sandbox_runner import InstallResult
    from validation.validation_agent import ValidationAgent

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements-dev.txt").write_text("black==20.8b1\npytest\n", encoding="utf-8")
    (repo / "test_x.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    class Runner:
        mode, image, installs = "docker", "sandbox-python:3.13", 0
        def select_image_for(self, path): return ""
        def ensure_ready(self): pass
        def deps_ready(self, deps): return True
        def prepare_dependencies(self, iso, deps, timeout=None):
            Runner.installs += 1
            return InstallResult(success=False, deps_dir=deps, message="Installation partielle : typed-ast")
        def run_pytest(self, iso, deps_dir=None, timeout=None):
            return TestRunResult(passed=3, exit_code=0, total=3)

    agent = ValidationAgent(runner=Runner(), workspace_dir=str(tmp_path / "ws"))
    first = agent.compute_baseline(str(repo))
    second = agent.compute_baseline(str(repo))
    assert not first.environment_broken and Runner.installs == 1
    assert second.install_message == "Dépendances réutilisées depuis le cache."
