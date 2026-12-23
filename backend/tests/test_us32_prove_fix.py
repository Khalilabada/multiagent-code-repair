"""US32 : prove_fix, la preuve d'une correction écrite par un agent MCP (vraie sandbox pour les verdicts)."""

import pytest

from core.schemas import RepairPatch, TestRunResult, ValidationVerdict
from skills.repair_skills import ProveFixSkill, RunTestsSkill
from validation.sandbox_runner import SandboxRunner
from validation.validation_agent import TestBaseline, ValidationAgent

GOOD = {"file_path": "calc.py", "search_block": "    return sum(v) / len(v)", "description": "mean([]) plante, attendu 0",
        "replace_block": "    return sum(v) / len(v) if v else 0",
        "test_code": "from calc import mean\n\n\ndef test_vide():\n    assert mean([]) == 0\n"}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "calc.py").write_text("def mean(v):\n    return sum(v) / len(v)\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text(
        "from calc import mean\n\n\ndef test_mean():\n    assert mean([2, 4]) == 3\n", encoding="utf-8")
    return tmp_path


def prove(repo, **changes):
    done = ProveFixSkill().run({"repo_path": str(repo), **GOOD, **changes})
    assert done.ok, done.error
    return done.output


@pytest.mark.parametrize("changes, message", [
    ({"repo_path": "."}, "chemin absolu"),
    ({"file_path": "../calc.py"}, "fichier Python du depot"),
    ({"search_block": "absent"}, "present 0 fois"),
    ({"replace_block": "    return ("}, "Syntaxe invalide"),
    ({"replace_block": "    return inconnu(v)"}, "noms non définis"),
    ({"test_code": "from calc import _x\n\n\ndef test_a():\n    assert _x() == 0\n"}, "fonctions publiques"),
])
def test_refus_immediat_sans_docker(repo, monkeypatch, changes, message):
    monkeypatch.setattr(ValidationAgent, "compute_baseline", lambda *a: pytest.fail("Docker ne doit pas être lancé"))
    out = prove(repo, **changes)
    assert not out["proven"] and message in out["reason"]


@pytest.mark.skipif(not SandboxRunner().is_docker_available(), reason="Docker indisponible")
def test_verdicts_en_vraie_sandbox(repo):
    before = (repo / "calc.py").read_bytes()
    out = prove(repo)
    assert out["proven"] and out["level"] == "L3", out
    assert (repo / "calc.py").read_bytes() == before and len(list((repo / "tests").iterdir())) == 1   # dépôt intact
    green = prove(repo, test_code="from calc import mean\n\n\ndef test_a():\n    assert mean([1]) == 1\n")
    assert not green["proven"] and "GREEN" in green["reason"]
    useless = prove(repo, replace_block="    return sum(v) / len(v) if v else 1")
    assert not useless["proven"] and "pas corrigé" in useless["reason"]
    breaks = prove(repo, replace_block="    return 0")
    assert not breaks["proven"] and breaks["regressed_tests"] and "CONFLIT" in breaks["reason"]


def test_suite_d_origine_cassee_jamais_annoncee_sans_regression(repo):
    """Aucun test d'origine ne passait : rien n'a pu être comparé, la preuve ne peut pas être L3."""
    class Runner:
        mode, image = "local", ""

        def run_pytest(self, ws, deps_dir=None, targets=None, ignore=None, timeout=None):
            return TestRunResult(passed=1, exit_code=0, passed_tests=["r"]) if targets else TestRunResult(errors=3, exit_code=2)

    agent = ValidationAgent(runner=Runner())
    patch = RepairPatch(defect_id="D", explanation="x", repro_test_file="tests/test_repro_calc.py",
                        repro_test_code=GOOD["test_code"], **{k: GOOD[k] for k in ("file_path", "search_block", "replace_block")})
    agent._verified_red.add((str(repo), GOOD["test_code"]))
    result = agent.validate(str(repo), patch, TestBaseline(test_run=TestRunResult(errors=3, exit_code=2)))
    assert result.verdict == ValidationVerdict.ACCEPTED and result.regression_scope == "none"


@pytest.mark.skipif(not SandboxRunner().is_docker_available(), reason="Docker indisponible")
def test_l_agent_execute_ses_cas_limites_sans_toucher_au_depot(repo):
    code = "from calc import mean\n\n\ndef test_un():\n    assert mean([3]) == 3\n\n\ndef test_vide():\n    assert mean([]) == 0\n"
    done = RunTestsSkill().run({"workspace": str(repo), "test_code": code})
    assert done.ok, done.error
    assert (done.output["passed"], done.output["failed"]) == (1, 1) and "ZeroDivisionError" in done.output["output"]
    assert [f.name for f in (repo / "tests").iterdir()] == ["test_calc.py"]
    assert not RunTestsSkill().run({"workspace": ".", "test_code": code}).ok
