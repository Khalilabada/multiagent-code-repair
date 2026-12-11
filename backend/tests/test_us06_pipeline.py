"""
backend/tests/test_us06_pipeline.py
Suite de tests d'intégration US06 — Tests et validation.
Valide :
  K3.1 : Schémas TestRunResult et ValidationResult
  K3.2 : SandboxRunner (pytest en Docker sans réseau, rapport JUnit, timeout strict)
  K3.3 : Validation en 2 temps (test de repro ROUGE avant -> VERT après)
  K3.4 : Détection des régressions par rapport à la baseline

Utilise un mini-dépôt Python buggé créé à la volée (aucun réseau, aucun LLM).
Mode Docker si l'image sandbox-python est disponible, sinon mode local.

Responsable : Khalil Ben Abada
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import RepairPatch, TestRunResult, ValidationResult, ValidationVerdict
from validation.sandbox_runner import SandboxRunner
from validation.validation_agent import ValidationAgent

SEP = "=" * 65

BUGGY_PRICING = """def calculate_discount(price, customer_age):
    if customer_age < 18:
        discount = 0.20
    elif customer_age > 60:
        discount = 0.30
    return price * (1 - discount)
"""

EXISTING_TESTS = """from pricing import calculate_discount


def test_child_discount():
    assert calculate_discount(100, 10) == 80.0


def test_senior_discount():
    assert calculate_discount(100, 70) == 70.0
"""

REPRO_TEST = """from pricing import calculate_discount


def test_adult_has_no_discount():
    assert calculate_discount(100, 30) == 100.0
"""

SEARCH = "def calculate_discount(price, customer_age):\n    if customer_age < 18:"


def header(title: str) -> None:
    print(f"\n{SEP}\n {title}\n{SEP}")


def ok(label: str) -> None:
    print(f"  ✅ {label}")


def make_repo(root: Path) -> Path:
    repo = root / "buggy_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pricing.py").write_text(BUGGY_PRICING, encoding="utf-8")
    (repo / "tests" / "test_pricing.py").write_text(EXISTING_TESTS, encoding="utf-8")
    (repo / "requirements.txt").write_text("# aucune dependance\n", encoding="utf-8")
    return repo


def make_patch(replace: str, repro: str = REPRO_TEST, patch_id: str = "PATCH-001") -> RepairPatch:
    return RepairPatch(
        patch_id=patch_id,
        defect_id="DEF-001",
        file_path="pricing.py",
        search_block=SEARCH,
        replace_block=replace,
        explanation="test",
        repro_test_code=repro,
        repro_test_file="tests/test_repro_pricing.py",
        is_syntax_valid=True,
    )


def make_runner() -> SandboxRunner:
    runner = SandboxRunner(mode="docker", test_timeout=5, suite_timeout=180)
    if not runner.is_docker_available():
        print("  ⚠️ Image sandbox-python indisponible : bascule en mode local (non isolé).")
        runner = SandboxRunner(mode="local", test_timeout=5, suite_timeout=180)
    return runner


# Patchs utilisés par les scénarios
GOOD_FIX = "def calculate_discount(price, customer_age):\n    discount = 0.0\n    if customer_age < 18:"
NO_FIX = "def calculate_discount(price, customer_age):\n    # TODO corriger\n    if customer_age < 18:"
BREAKING_FIX = "def calculate_discount(price, customer_age):\n    discount = 0.0\n    if customer_age < 0:"


# =============================================================================
# K3.1 — Schémas
# =============================================================================

def test_k31_schemas():
    header("K3.1 — Schémas TestRunResult & ValidationResult (US06)")
    run = TestRunResult(passed=3, failed=0, exit_code=0, passed_tests=["a", "b", "c"])
    assert run.total == 3 and run.all_passed
    assert not TestRunResult(passed=2, failed=1, exit_code=1).all_passed
    ok("TestRunResult : total et all_passed cohérents")

    res = ValidationResult(
        defect_id="DEF-001", patch_id="PATCH-001", verdict=ValidationVerdict.ACCEPTED,
        repro_test_before=False, repro_test_after=True, regression_found=False,
        tests_passed_before=2, tests_passed_after=3, tests_failed_after=0,
        duration_seconds=1.2, reason="ok",
    )
    assert res.iteration == 1 and res.regressed_tests == []
    ok("ValidationResult valide (verdict, repro avant/après, régressions)")


# =============================================================================
# K3.2 — Sandbox pytest
# =============================================================================

def test_k32_sandbox_runner():
    header("K3.2 — SandboxRunner : pytest isolé + JUnit + timeout (US06)")
    runner = make_runner()
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_repo(Path(tmp))
        run = runner.run_pytest(str(repo))
        assert run.passed == 2 and run.failed == 0, f"Attendu 2 succès, obtenu {run}"
        assert "tests.test_pricing::test_child_discount" in run.passed_tests
        ok(f"Suite exécutée en mode {run.mode} : {run.passed} réussis en {run.duration_seconds}s")

        # Un test qui boucle à l'infini doit être stoppé par le timeout PAR test
        (repo / "tests" / "test_loop.py").write_text(
            "def test_infinite_loop():\n    while True:\n        pass\n", encoding="utf-8")
        run_loop = runner.run_pytest(str(repo), targets=["tests/test_loop.py"])
        assert run_loop.failed + run_loop.errors == 1 and not run_loop.all_passed
        ok(f"Boucle infinie stoppée par le timeout strict ({runner.test_timeout}s/test)")
        assert not list(repo.glob(".sandbox_junit_*.xml")), "Le rapport JUnit temporaire doit être supprimé"
        ok("Rapport JUnit lu puis supprimé")


# =============================================================================
# K3.3 — Validation en 2 temps (repro ROUGE -> VERT)
# =============================================================================

def test_k33_two_phase_validation():
    header("K3.3 — Validation en 2 temps : ROUGE avant / VERT après (US06)")
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_repo(Path(tmp))
        agent = ValidationAgent(runner=make_runner(), workspace_dir=str(Path(tmp) / "ws"))
        baseline = agent.compute_baseline(str(repo))
        assert baseline.test_run.passed == 2, f"Baseline attendue 2/2, obtenue {baseline.test_run}"
        ok(f"Baseline : {baseline.test_run.passed} test(s) réussi(s)")

        good = agent.validate(str(repo), make_patch(GOOD_FIX), baseline)
        assert good.verdict == ValidationVerdict.ACCEPTED, good.reason
        assert good.repro_test_before is False and good.repro_test_after is True
        ok(f"Bon patch -> {good.verdict.value} ({good.reason})")

        bad = agent.validate(str(repo), make_patch(NO_FIX, patch_id="PATCH-002"), baseline)
        assert bad.verdict == ValidationVerdict.REJECTED, bad.reason
        ok(f"Patch sans effet -> {bad.verdict.value} ({bad.reason})")

        weak_repro = "from pricing import calculate_discount\n\ndef test_child():\n    assert calculate_discount(100, 10) == 80.0\n"
        audit = agent.validate(str(repo), make_patch(GOOD_FIX, repro=weak_repro, patch_id="PATCH-003"), baseline)
        assert audit.verdict == ValidationVerdict.AUDIT_ONLY, audit.reason
        ok(f"Repro déjà VERT avant le patch -> {audit.verdict.value}")

        no_repro = agent.validate(str(repo), make_patch(GOOD_FIX, repro="", patch_id="PATCH-004"), baseline)
        assert no_repro.verdict == ValidationVerdict.AUDIT_ONLY
        ok(f"Sans test de repro -> {no_repro.verdict.value}")

        assert (repo / "pricing.py").read_text(encoding="utf-8") == BUGGY_PRICING
        ok("Dépôt d'origine intact après toutes les validations")
        agent.release(baseline)


# =============================================================================
# K3.4 — Détection des régressions
# =============================================================================

def test_k34_regression_detection():
    header("K3.4 — Détection des régressions (US06)")
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_repo(Path(tmp))
        agent = ValidationAgent(runner=make_runner(), workspace_dir=str(Path(tmp) / "ws"))
        baseline = agent.compute_baseline(str(repo))

        res = agent.validate(str(repo), make_patch(BREAKING_FIX), baseline)
        assert res.verdict == ValidationVerdict.REGRESSION, res.reason
        assert res.regression_found and "tests.test_pricing::test_child_discount" in res.regressed_tests
        assert res.repro_test_after is True, "Le bug visé est corrigé mais un autre test casse"
        ok(f"Patch qui casse un test existant -> {res.verdict.value} : {res.regressed_tests}")

        # Un test de repro défectueux ne doit PAS faire croire à une régression
        broken_repro = "from pricing import calculate_discount\n\ndef test_adult(:\n    pass\n"
        res_broken = agent.validate(str(repo), make_patch(GOOD_FIX, repro=broken_repro, patch_id="PATCH-006"), baseline)
        assert not res_broken.regression_found, f"Fausse régression : {res_broken.regressed_tests}"
        assert res_broken.tests_passed_after == 2, res_broken
        assert res_broken.verdict == ValidationVerdict.AUDIT_ONLY, res_broken.reason
        ok(f"Test de repro invalide -> {res_broken.verdict.value}, aucune fausse régression")

        unappliable = make_patch(GOOD_FIX, patch_id="PATCH-005").model_copy(
            update={"search_block": "ce bloc n'existe pas"})
        res2 = agent.validate(str(repo), unappliable, baseline)
        assert res2.verdict == ValidationVerdict.REJECTED
        ok(f"Patch inapplicable -> {res2.verdict.value}")
        agent.release(baseline)


# =============================================================================
# K3.2 bis — Choix de la version de Python de la sandbox
# =============================================================================

def test_k32_python_version_selection():
    header("K3.2 bis — Choix de la version de Python selon le dépôt (US06)")
    from validation.python_env import pick_python_version

    all_versions = ["3.10", "3.11", "3.12", "3.13"]
    cases = [
        ("pyproject.toml", '[project]\nname="x"\nrequires-python = ">=3.12"\n', "3.13"),
        ("pyproject.toml", '[tool.poetry.dependencies]\npython = ">=3.12,<3.13"\n', "3.12"),
        ("pyproject.toml", '[tool.poetry.dependencies]\npython = "^3.10"\n', "3.13"),
        ("pyproject.toml", '[tool.poetry.dependencies]\npython = "~3.10"\n', "3.10"),
        ("setup.cfg", "[options]\npython_requires = >=3.10, <3.12\n", "3.11"),
        ("setup.py", "setup(name='x', python_requires='>=3.11,<3.12')\n", "3.11"),
        (".python-version", "3.10.4\n", "3.10"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        for idx, (fname, content, expected) in enumerate(cases):
            repo = Path(tmp) / f"r{idx}"
            repo.mkdir()
            (repo / fname).write_text(content, encoding="utf-8")
            version, why = pick_python_version(repo, all_versions)
            assert version == expected, f"{fname} {content!r} -> {version} (attendu {expected})"
            ok(f"{fname:<15} {content.strip().splitlines()[-1][:38]:<38} -> Python {version}")

        empty = Path(tmp) / "empty"
        empty.mkdir()
        assert pick_python_version(empty, all_versions)[0] == "3.11"
        ok("Aucune contrainte -> Python 3.11 par défaut")

        # Image compatible absente : repli explicite avec la commande de construction
        need312 = Path(tmp) / "need312"
        need312.mkdir()
        (need312 / "pyproject.toml").write_text('[project]\nrequires-python = "==3.12.*"\n', encoding="utf-8")
        version, why = pick_python_version(need312, ["3.11"])
        assert version == "3.11" and "PYTHON_VERSION=3.12" in why
        ok("Image manquante -> repli 3.11 + commande docker build indiquée")

    # Exécution réelle dans la bonne image si elle est construite
    runner = SandboxRunner(mode="docker", test_timeout=10, suite_timeout=180)
    if "3.12" not in runner.available_python_versions():
        print("  ⚠️ Image sandbox-python:3.12 absente : test d'exécution réel ignoré.")
        return
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_repo(Path(tmp))
        (repo / "pyproject.toml").write_text('[project]\nname="demo"\nrequires-python = ">=3.12,<3.13"\n',
                                             encoding="utf-8")
        (repo / "tests" / "test_version.py").write_text(
            "import sys\n\ndef test_python_312():\n    assert sys.version_info[:2] == (3, 12)\n",
            encoding="utf-8")
        agent = ValidationAgent(runner=runner, workspace_dir=str(Path(tmp) / "ws"))
        baseline = agent.compute_baseline(str(repo))
        assert baseline.sandbox_image == "sandbox-python:3.12", baseline.python_info
        assert "tests.test_version::test_python_312" in baseline.test_run.passed_tests, baseline.test_run.output
        ok(f"Dépôt Python 3.12 exécuté dans {baseline.sandbox_image}")
        agent.release(baseline)


# =============================================================================
# K3.4 bis — Tests instables (flaky) : relance de confirmation
# =============================================================================

class _ScriptedRunner(SandboxRunner):
    """Runner simulé : rejoue une séquence de résultats pour la suite complète."""

    def __init__(self, suite_results: list[list[str]], all_tests: list[str]):
        super().__init__(mode="local")
        self.suite_results = list(suite_results)
        self.all_tests = all_tests

    def ensure_ready(self):
        pass

    def select_image_for(self, workspace):
        return "simulé"

    def prepare_dependencies(self, workspace, deps_dir):
        from validation.sandbox_runner import InstallResult
        return InstallResult(success=True, deps_dir=deps_dir, message="simulé")

    def run_pytest(self, workspace, deps_dir=None, targets=None, ignore=None, timeout=None):
        if targets:   # test de repro : ROUGE avant patch, VERT après
            patched = "discount = 0.0" in (Path(workspace) / "pricing.py").read_text(encoding="utf-8")
            return TestRunResult(passed=int(patched), failed=int(not patched),
                                 exit_code=0 if patched else 1)
        passed = self.suite_results.pop(0)
        failed = [t for t in self.all_tests if t not in passed]
        return TestRunResult(passed=len(passed), failed=len(failed), passed_tests=passed,
                             failed_tests=failed, exit_code=0 if not failed else 1)


def test_k34_flaky_tests():
    header("K3.4 bis — Tests instables : relance avant de conclure (US06)")
    tests_ids = ["t::a", "t::b"]
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_repo(Path(tmp))
        ws = str(Path(tmp) / "ws")

        # baseline a+b | après patch : b échoue | relance : b repasse -> instable
        runner = _ScriptedRunner([tests_ids, ["t::a"], tests_ids], tests_ids)
        agent = ValidationAgent(runner=runner, workspace_dir=ws)
        baseline = agent.compute_baseline(str(repo))
        res = agent.validate(str(repo), make_patch(GOOD_FIX), baseline)
        assert res.verdict == ValidationVerdict.ACCEPTED, res.reason
        assert res.flaky_tests == ["t::b"] and not res.regression_found
        ok(f"Échec non reproduit -> {res.verdict.value}, instable signalé : {res.flaky_tests}")

        # baseline a+b | après patch : b échoue | relance : b échoue encore -> régression confirmée
        runner = _ScriptedRunner([tests_ids, ["t::a"], ["t::a"]], tests_ids)
        agent = ValidationAgent(runner=runner, workspace_dir=ws)
        baseline = agent.compute_baseline(str(repo))
        res = agent.validate(str(repo), make_patch(GOOD_FIX), baseline)
        assert res.verdict == ValidationVerdict.REGRESSION and res.regressed_tests == ["t::b"]
        assert res.flaky_tests == []
        ok(f"Échec reproduit -> {res.verdict.value} confirmée : {res.regressed_tests}")


if __name__ == "__main__":
    tests = [
        ("K3.1", test_k31_schemas),
        ("K3.2", test_k32_sandbox_runner),
        ("K3.2bis", test_k32_python_version_selection),
        ("K3.3", test_k33_two_phase_validation),
        ("K3.4", test_k34_regression_detection),
        ("K3.4bis", test_k34_flaky_tests),
    ]
    passed = 0
    for label, fn in tests:
        try:
            fn()
            passed += 1
        except Exception as e:
            print(f"\n  ❌ ECHEC [{label}] : {e}")
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US06 TESTS ET VALIDATION : 100% SUCCÈS !")
    print(SEP)
