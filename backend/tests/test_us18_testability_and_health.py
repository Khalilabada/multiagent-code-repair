"""
backend/tests/test_us18_testability_and_health.py
Corrige les causes des échecs réels : on traite d'abord ce qui peut être PROUVÉ (défauts couverts par des
tests), on dit tout de suite si l'environnement ne permet aucune preuve, et on liste les tests déjà en échec.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from api.jobs import Job, JobManager
from core.schemas import DefectStatus, DefectType, PipelineReport, PipelineStage, PipelineStatus, TestRunResult
from datetime import datetime
from orchestrator.report import render_markdown
from test_us08_pipeline import FakeBaseline, FakeValidator, build, make_candidate


def cand(i, file, rule="", dtype=DefectType.LOGIC_ERROR):
    return make_candidate(i).model_copy(update={"file_path": file, "linter_rule": rule, "defect_type": dtype})


def test_defauts_couverts_par_des_tests_passent_en_premier(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def g():\n    return 2\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("from a import f\n\n\ndef test_f():\n    assert f() == 1\n", encoding="utf-8")

    orch, _ = build()
    untested = cand(1, "b.py")
    tested = cand(2, "a.py")
    hygiene = cand(3, "a.py", rule="S603", dtype=DefectType.SECURITY)
    ranked = orch._rank_by_testability(str(tmp_path), [untested, hygiene, tested])
    assert [d.id for d in ranked] == ["DEF-002", "DEF-001", "DEF-003"]   # testé, non testé, avertissement
    assert orch.testability["DEF-002"] >= 1 and orch.testability["DEF-001"] == 0


def test_tests_deja_en_echec_sont_listes_dans_le_rapport():
    class Failing(FakeBaseline):
        def __init__(self):
            super().__init__()
            self.test_run = TestRunResult(passed=3, failed=2, exit_code=1, mode="docker",
                                          failed_tests=["tests/test_x.py::test_a", "tests/test_x.py::test_b"])

    class V(FakeValidator):
        def compute_baseline(self, repo):
            return Failing()

    events = []
    orch, _ = build(validator=V([]), on_event=lambda s, m, p: events.append(m))
    report = orch.run("x")
    assert report.baseline_failures == ["tests/test_x.py::test_a", "tests/test_x.py::test_b"]
    assert any("déjà en échec" in m for m in events)
    assert "tests/test_x.py::test_a" in render_markdown(report)


def test_environnement_inutilisable_est_signale_et_le_test_d_abord_est_evite():
    called = {"n": 0}

    class Gen:
        memory = None

        def generate_repro_test(self, *a, **k):
            called["n"] += 1
            return None

        def generate(self, *a, **k):
            return None

    class V(FakeValidator):
        def check_repro_red(self, *a, **k):
            raise AssertionError("ne doit pas être appelé")

    events = []
    orch, _ = build(validator=V([], broken=True), generator=Gen(), on_event=lambda s, m, p: events.append(m))
    report = orch.run("x")
    assert any("Environnement de test non fonctionnel" in e for e in report.errors)
    assert any("preuve impossible" in m for m in events)
    assert called["n"] == 0          # aucun appel LLM gaspillé à écrire un test qui ne pourra pas tourner


def test_la_selection_humaine_montre_les_tests_lies():
    mgr = JobManager(factory=lambda **kw: None, store_dir="", review_timeout=1)
    job = Job(id="j1", repo_url="x", options={})
    job.orchestrator = SimpleNamespace(testability={"DEF-001": 3})
    mgr._await_selection(job, [make_candidate(1)], ["DEF-001"])
    assert job.candidates[0]["related_tests"] == 3


# ---------------- timeout : on garde ce qui a déjà tourné (cas réel de click : 65 % sans échec) ----------------

CLICK_LIKE = """...............................................................s.. [ 10%]
........................................................................ [ 57%]
........................................................................ [ 65%]
[TIMEOUT] Suite interrompue après 300s."""


def test_progression_pytest_recuperee_apres_timeout(monkeypatch):
    from validation.sandbox_runner import SandboxRunner

    part = SandboxRunner._parse_progress(CLICK_LIKE)
    assert part.passed == 63 + 2 + 72 + 72 and part.skipped == 1 and part.failed == 0 and part.progress_percent == 65

    runner = SandboxRunner(mode="local")
    monkeypatch.setattr(runner, "_run_local", lambda *a, **k: (-1, CLICK_LIKE, True))
    run = runner.run_pytest(".", None, None)
    assert run.timed_out and run.passed == part.passed and run.progress_percent == 65
    assert run.failed_tests == [] and run.errors == 0        # suite saine mais lente : pas de faux « 1 échec »


def test_timeout_avec_echecs_observes_les_signale():
    from validation.sandbox_runner import SandboxRunner

    part = SandboxRunner._parse_progress("..F.E. [ 30%]\n")
    assert (part.passed, part.failed, part.errors, part.progress_percent) == (4, 1, 1, 30)


def test_timeout_sans_aucune_progression_garde_l_ancien_comportement(monkeypatch):
    from validation.sandbox_runner import SandboxRunner

    runner = SandboxRunner(mode="local")
    monkeypatch.setattr(runner, "_run_local", lambda *a, **k: (-1, "rien d'utile", True))
    run = runner.run_pytest(".", None, None)
    assert run.timed_out and run.errors == 1 and "timeout global" in run.failed_tests[0]
