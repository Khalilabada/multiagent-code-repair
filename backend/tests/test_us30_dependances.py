"""US30 : bibliothèques vulnérables (base OSV simulée) et dépôts mélangés."""

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from analyzer import dependency_audit
from analyzer.preflight_checker import PreflightChecker
from analyzer.repo_diagnostic import diagnose_repo
from core.schemas import RepairPatch, RepairStrategy, Severity, TestRunResult, ValidationVerdict
from orchestrator.evidence import tool_checked
from repair.defect_analyzer import DefectAnalyzer
from repair.patch_generator import PatchGenerator
from validation.sandbox_runner import InstallResult, SandboxRunner, python_root
from validation.validation_agent import TestBaseline, ValidationAgent


def _vuln(cve, *fixed):
    return {"id": f"GHSA-{cve}", "aliases": [f"CVE-{cve}"], "database_specific": {"severity": "HIGH"},
            "affected": [{"ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, *({"fixed": f} for f in fixed)]}]}]}


@pytest.fixture
def osv(monkeypatch):
    base = {("requests", "2.19.0"): [_vuln("1", "2.20.0"), _vuln("2", "2.31.0")],
            ("requests", "2.31.0"): [_vuln("3", "2.32.0rc1", "2.32.4")],   # la version corrigée a sa propre faille
            ("vieux", "1.0"): [_vuln("4")]}

    def query(name, version):
        if name == "panne":
            raise httpx.ConnectError("coupé")
        return base.get((name, version), [])
    monkeypatch.setattr(dependency_audit, "_query", query)


def test_version_corrigee_verifiee_et_rien_de_cache(tmp_path, osv):
    (tmp_path / "requirements.txt").write_text(
        "# outils\nrequests[socks]==2.19.0 ; python_version > '3'  # http\nvieux==1.0\npanne==1.0\nflask>=2\nsain==3.*\n", encoding="utf-8")
    found, note = dependency_audit.audit(str(tmp_path))
    assert [(c.line_start, c.fixed_version) for c in found] == [(2, "2.32.4"), (3, None)]
    assert dependency_audit.upgrade(found[0])[1] == "requests[socks]==2.32.4 ; python_version > '3'  # http"
    assert dependency_audit.upgrade(found[1]) is None
    assert DefectAnalyzer._compute_severity(None, found[0]) == Severity.HIGH   # gravité publiée, pas « critique » d'office
    assert "2 version(s) vérifiée(s)" in note and "1 non vérifiée(s)" in note and "2 sans version exacte" in note


def test_une_empreinte_de_paquet_n_est_jamais_modifiee(tmp_path, osv):
    (tmp_path / "requirements.txt").write_text("requests==2.19.0 --hash=sha256:abc\n", encoding="utf-8")
    assert dependency_audit.audit(str(tmp_path))[0][0].fixed_version is None


def _patch():
    return RepairPatch(patch_id="P", defect_id="D", file_path="requirements.txt", line_start=1, line_end=1,
                       search_block="requests==2.19.0", replace_block="requests==2.32.4", unified_diff="", explanation="",
                       strategy=RepairStrategy.MINIMAL_REPLACE, confidence=0.9, repro_test_code="", repro_test_file="",
                       model_used="", is_syntax_valid=True)


@pytest.mark.parametrize("install, passed, verdict", [
    (True, ["a", "b"], ValidationVerdict.AUDIT_ONLY),
    (True, ["a"], ValidationVerdict.REGRESSION),
    (False, ["a", "b"], ValidationVerdict.REJECTED),
])
def test_la_nouvelle_version_est_installee_et_testee(tmp_path, monkeypatch, install, passed, verdict):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests==2.19.0\n", encoding="utf-8")
    seen = []

    class Runner(SandboxRunner):
        def prepare_dependencies(self, workspace, deps_dir, timeout=None):
            seen.append((Path(workspace) / "requirements.txt").read_text(encoding="utf-8"))
            return InstallResult(success=install, deps_dir=deps_dir, message="")

        def run_pytest(self, *a, **k):
            return TestRunResult(passed=len(passed), passed_tests=passed)

    agent = ValidationAgent(runner=Runner(mode="local"), workspace_dir=str(tmp_path / "ws"))
    before = TestBaseline(test_run=TestRunResult(passed=2, passed_tests=["a", "b"]))
    out = agent.validate(str(repo), _patch(), before)
    assert out.verdict == verdict and seen == ["requests==2.32.4\n"]
    assert (repo / "requirements.txt").read_text(encoding="utf-8") == "requests==2.19.0\n"
    if verdict == ValidationVerdict.AUDIT_ONLY:
        o = SimpleNamespace(status="AUDIT_ONLY", validation=out, final_patch=_patch(), defect=SimpleNamespace(linter_rule="OSV:CVE-1"))
        assert tool_checked(o)


def test_correctif_sans_ia(tmp_path, osv):
    (tmp_path / "requirements.txt").write_text("requests==2.19.0\n", encoding="utf-8")
    fix = PatchGenerator._deterministic_fix(dependency_audit.audit(str(tmp_path))[0][0], "requests==2.19.0\n")
    assert fix["replace_block"] == "requests==2.32.4" and "OSV" in fix["engine"]


def test_depot_melange_analyse_la_partie_python(tmp_path):
    for name, text in {"backend/requirements.txt": "flask\n", "backend/app.py": "x = 1\n", "frontend/package.json": "{}",
                       "frontend/a.js": "1", "frontend/b.jsx": "2"}.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    rep = PreflightChecker().check(str(tmp_path))
    assert rep.is_eligible and rep.detected_language == "python" and rep.build_file == "backend/requirements.txt"
    assert any("NON analysé : 2 fichier(s) javascript" in n for n in diagnose_repo(str(tmp_path)))
    assert python_root(tmp_path) == tmp_path / "backend"
    runner = SandboxRunner(mode="docker")
    assert runner._install_steps(tmp_path)[0] == "cd /sandbox/backend"
    assert runner._pythonpath(tmp_path, "/sandbox", "/deps", ":") == "/sandbox:/sandbox/backend:/deps"
    (tmp_path / "autre").mkdir()
    (tmp_path / "autre" / "setup.py").write_text("", encoding="utf-8")
    assert python_root(tmp_path) == tmp_path   # deux projets Python : on ne devine pas


def test_l_analyse_statique_inclut_les_bibliotheques(tmp_path, osv, monkeypatch):
    from analyzer import static_analyzer
    (tmp_path / "requirements.txt").write_text("requests==2.19.0\n", encoding="utf-8")
    analyzer = static_analyzer.StaticAnalyzer()
    assert [c.linter_rule for c in analyzer.analyze(str(tmp_path))] == ["OSV:CVE-2"] and "1 vulnérable" in analyzer.dependency_note
    monkeypatch.setattr(static_analyzer.settings, "DEPS_AUDIT", False)
    assert analyzer.analyze(str(tmp_path)) == [] and analyzer.dependency_note == ""
