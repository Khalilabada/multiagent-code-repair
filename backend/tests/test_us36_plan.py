"""US36 — Plan d'action : ordre fixe, et jamais « prouvé » sans preuve."""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from test_us08_pipeline import make_candidate

from core.schemas import (
    DefectOutcome,
    DefectStatus,
    PipelineReport,
    PipelineStage,
    PipelineStatus,
    Severity,
)
from orchestrator import plan
from orchestrator.report import render_markdown


def report(outcomes=(), **kw):
    base = {"run_id": "r", "repo_url": "x", "language": "python", "status": PipelineStatus.COMPLETED,
            "stage_reached": PipelineStage.REPORT, "started_at": datetime.now(), "baseline_passed": 5, "baseline_failed": 0}
    return PipelineReport(**{**base, **kw}, outcomes=list(outcomes))


def outcome(i, severity=None, rule=""):
    d = make_candidate(i).model_copy(update={"severity": severity, "linter_rule": rule, "description": f"bug {i}"})
    return DefectOutcome(defect=d, status=DefectStatus.FIXED)


def test_ordre_et_gravite(monkeypatch):
    levels = {1: "L3", 2: "L1", 3: None, 4: None}
    monkeypatch.setattr(plan, "evidence_level", lambda o: {"level": levels[int(o.defect.id[-1])]})
    r = report([outcome(3, Severity.LOW), outcome(4, Severity.CRITICAL), outcome(2), outcome(1)], baseline_failures=["tests/t.py::a"])
    steps = plan.action_plan(r)
    assert [s["title"].split()[0] for s in steps] == ["Relire", "Regarder", "Vérifier", "Examiner", "Moderniser"]
    assert "bug 4 (gravité critique)" in steps[3]["items"][0] and "bug 3" in steps[3]["items"][1]
    assert "## Plan d'action" in render_markdown(r)


def test_statut_corrige_sans_preuve_n_est_pas_annonce_prouve():
    assert plan.action_plan(report([outcome(1)]))[0]["title"].startswith("Examiner")   # FIXED, mais aucun patch


def test_sans_tests_on_conseille_des_tests_et_pas_de_moderniser():
    assert [s["title"] for s in plan.action_plan(report(baseline_passed=0))] == ["Ajouter des tests"]
    assert plan.action_plan(report(baseline_passed=None, baseline_failed=None)) == []   # tests jamais lancés : requests en a, on ne sait pas
    assert not any(s["title"].startswith("Moderniser") for s in plan.action_plan(report([outcome(1, rule="MODERN")])))


@pytest.mark.parametrize("status", [PipelineStatus.REJECTED, PipelineStatus.FAILED])
def test_depot_non_analyse_sans_plan(status):
    assert plan.action_plan(report(status=status)) == [] and "Plan d'action" not in render_markdown(report(status=status))


def test_variantes_regroupees_et_modernisation_a_part(monkeypatch):
    monkeypatch.setattr(plan, "evidence_level", lambda o: {"level": "L1"})
    steps = plan.action_plan(report([outcome(1, rule="MODERN")], baseline_failed=5, baseline_failures=["t::a[x]", "t::a[y]", "t::b"]))
    assert steps[0]["items"] == ["t::a (2 variantes)", "t::b", "et 2 autre(s) échec(s), non listé(s) ici"]
    assert [s["title"] for s in steps][1:] == ["Relire et accepter la modernisation"]
