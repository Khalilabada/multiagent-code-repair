"""
backend/tests/test_us08_pipeline.py
Suite de tests d'intégration US08 — Orchestration multi-agent.
Valide :
  K4.1 : graphe d'états (transitions du pipeline et de la boucle de réparation)
  K4.2 : l'orchestrateur fait circuler les contrats Pydantic entre les agents
  K4.3 : boucle de rétroaction bornée (retour d'échec transmis, 3 itérations max)
  K4.4 : erreurs et timeouts interceptés, rapport toujours produit
  Chaîne réelle : orchestrateur + vraie sandbox Docker (US06) : échec -> retour -> correction prouvée

Agents LLM remplacés par des agents scriptés : aucun réseau, aucun quota.

Responsable : Khalil Ben Abada
"""

import difflib
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.defect_filter import DefectFilter
from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    DefectStatus,
    DefectType,
    DetectionSource,
    PipelineStage,
    PipelineStatus,
    PreflightStatus,
    ProjectProfile,
    RepairPatch,
    RepairStep,
    Severity,
    TaxonomyCategory,
    TestProfile,
    TestRunResult,
    ValidationResult,
    ValidationVerdict,
)
from orchestrator import workflow
from orchestrator.orchestrator import RepairOrchestrator
from orchestrator.report import render_markdown, save_json
from repair.patch_reviewer import PatchReviewer

SEP = "=" * 65
TMP_DIRS: list[str] = []

SOURCE = """def calculate_discount(price, customer_age):
    if customer_age < 18:
        discount = 0.20
    elif customer_age > 60:
        discount = 0.30
    return price * (1 - discount)
"""
SEARCH = "def calculate_discount(price, customer_age):\n    if customer_age < 18:"
GOOD = "def calculate_discount(price, customer_age):\n    discount = 0.0\n    if customer_age < 18:"
NO_FIX = "def calculate_discount(price, customer_age):\n    # TODO\n    if customer_age < 18:"
REPRO = "from pricing import calculate_discount\n\n\ndef test_adult():\n    assert calculate_discount(100, 30) == 100.0\n"


def header(title: str) -> None:
    print(f"\n{SEP}\n {title}\n{SEP}")


def ok(label: str) -> None:
    print(f"  ✅ {label}")


def quiet(stage, message, progress):
    pass


# -----------------------------------------------------------------------------
# Agents factices scriptés
# -----------------------------------------------------------------------------

def make_candidate(i: int = 1, line: int = 6) -> DefectCandidate:
    return DefectCandidate(
        id=f"DEF-{i:03d}", file_path="pricing.py", line_start=line, line_end=line,
        code_snippet="    return price * (1 - discount)", defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="F821", description="discount non initialisée", evidence="e",
        confidence=0.95, detection_source=DetectionSource.HYBRID,
    )


class FakeLoader:
    def __init__(self, fail: bool = False):
        self.fail, self.cleaned = fail, []

    def clone_repository(self, url):
        if self.fail:
            raise RuntimeError("git clone: réseau indisponible")
        d = tempfile.mkdtemp(prefix="us08_repo_")
        TMP_DIRS.append(d)
        Path(d, "pricing.py").write_text(SOURCE, encoding="utf-8")
        Path(d, "tests").mkdir()
        Path(d, "tests", "test_pricing.py").write_text(
            "from pricing import calculate_discount\n\n\ndef test_child():\n"
            "    assert calculate_discount(100, 10) == 80.0\n", encoding="utf-8")
        return d, "abc1234def"

    def cleanup(self, path):
        self.cleaned.append(path)


class FakeProfiler:
    def __init__(self, status=PreflightStatus.ELIGIBLE):
        self.status = status

    def build(self, repo_url, local_path):
        return ProjectProfile(
            repo_url=repo_url, local_path=local_path, commit_hash="abc1234def", python_version="3.11",
            preflight_status=self.status, preflight_message="aucun fichier Python" if self.status != PreflightStatus.ELIGIBLE else None,
            source_files=["pricing.py", "tests/test_pricing.py"], dependencies=[],
            test_profile=TestProfile(has_tests=True, test_count=1, test_files=["tests/test_pricing.py"],
                                     baseline_passed=0, baseline_failed=0),
        )


class FakeStatic:
    def __init__(self, n: int = 1):
        self.n = n

    def analyze(self, path, language="python"):
        return [make_candidate(i, line=i) for i in range(1, self.n + 1)]


class FakeDetector:
    def __init__(self):
        self.files = []

    def detect_in_code(self, file_path, code, language, static_signals):
        self.files.append(file_path)
        return []


class FakeAnalyzer:
    def __init__(self):
        self.feedbacks: list[str] = []

    def analyze(self, candidate, feedback=""):
        self.feedbacks.append(feedback)
        return DefectAnalysis(
            defect_id=candidate.id, root_cause="discount non initialisée sur la branche adulte",
            probable_cause="pas de valeur par défaut", affected_function="calculate_discount()",
            impact="crash", taxonomy=TaxonomyCategory.INITIALIZATION_ERROR, cwe_id="CWE-457",
            severity=Severity.HIGH, priority=2, confidence=0.9, suggested_fix="discount = 0.0",
            model_used="fake-llm",
        )


class FakeGenerator:
    """Renvoie, itération après itération, les replace_block scriptés (None = pas de patch, Exception = plantage)."""

    def __init__(self, script: list, memory=None):
        self.script, self.calls, self.feedbacks, self.memory = list(script), 0, [], memory

    def generate(self, candidate, analysis, source_code, patch_index=1, feedback=""):
        self.feedbacks.append(feedback)
        item = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if item is None:
            return None
        if isinstance(item, Exception):
            raise item
        return RepairPatch(
            defect_id=candidate.id, file_path=candidate.file_path, search_block=SEARCH,
            replace_block=item, explanation="fix", repro_test_code=REPRO,
            unified_diff="".join(difflib.unified_diff(SOURCE.splitlines(True),
                                                      SOURCE.replace(SEARCH, item).splitlines(True),
                                                      "a/pricing.py", "b/pricing.py")),
            repro_test_file="tests/test_repro_pricing.py", is_syntax_valid=_compiles(SOURCE.replace(SEARCH, item)),
            model_used="fake-llm",
        )


def _compiles(code: str) -> bool:
    try:
        compile(code, "<patch>", "exec")
        return True
    except SyntaxError:
        return False


BROKEN = "def calculate_discount(price, customer_age):\n    discount = (\n    if customer_age < 18:"


class FakeBaseline:
    def __init__(self, broken=False, sandbox_error=None):
        self.test_run = TestRunResult(passed=1, exit_code=0, mode="docker", duration_seconds=1.0)
        self.sandbox_error, self.python_info = sandbox_error, "Python 3.11 (factice)"
        self._broken = broken

    @property
    def environment_broken(self):
        return self._broken


class FakeValidator:
    """Renvoie les verdicts scriptés dans l'ordre."""

    def __init__(self, verdicts: list[ValidationVerdict], broken=False, repro_before=False, delay=0.0):
        self.verdicts, self.calls, self.released = list(verdicts), 0, False
        self.broken, self.repro_before, self.delay = broken, repro_before, delay

    def compute_baseline(self, repo):
        return FakeBaseline(broken=self.broken)

    def release(self, baseline):
        self.released = True

    def validate(self, repo, patch, baseline, iteration=1):
        time.sleep(self.delay)
        v = self.verdicts[min(self.calls, len(self.verdicts) - 1)]
        self.calls += 1
        return ValidationResult(
            defect_id=patch.defect_id, patch_id=patch.patch_id, verdict=v,
            repro_test_before=self.repro_before, repro_test_after=v == ValidationVerdict.ACCEPTED,
            regression_found=v == ValidationVerdict.REGRESSION,
            regressed_tests=["tests/test_pricing.py::test_child"] if v == ValidationVerdict.REGRESSION else [],
            tests_passed_before=1, tests_passed_after=1, tests_failed_after=0, iteration=iteration,
            duration_seconds=0.1, reason=f"verdict scripté {v.value}",
            error_output="AssertionError: assert 70.0 == 100.0" if v != ValidationVerdict.ACCEPTED else None,
        )


class FakeMemory:
    def __init__(self):
        self.recorded = []

    def record(self, candidate, analysis, patch, validation, repo_url=""):
        self.recorded.append(patch.patch_id)

        class E:
            experience_id = "EXP-test"
        return E(), "Mémorisé"


def build(verdicts=None, script=None, n_defects=1, validator=None, generator=None, analyzer=None,
          loader=None, profiler=None, **kw) -> tuple[RepairOrchestrator, dict]:
    parts = dict(
        loader=loader or FakeLoader(), profiler=profiler or FakeProfiler(), static_analyzer=FakeStatic(n_defects),
        detector=FakeDetector(), defect_filter=DefectFilter(), analyzer=analyzer or FakeAnalyzer(),
        generator=generator or FakeGenerator(script or [GOOD]), reviewer=PatchReviewer(),
        validator=validator or FakeValidator(verdicts or [ValidationVerdict.ACCEPTED]), memory=FakeMemory(),
    )
    kw.setdefault("on_event", quiet)
    kw.setdefault("max_iterations", 3)   # indépendant du .env (réglages de rapidité de l'utilisateur)
    kw.setdefault("max_defects", 10)
    return RepairOrchestrator(**parts, **kw), parts


# =============================================================================
# K4.1 — Graphe d'états
# =============================================================================

def test_k41_workflow_graph():
    header("K4.1 — Graphe d'états du workflow")
    path, stage = [], PipelineStage.INGESTION
    while stage != PipelineStage.DONE:
        path.append(stage.value)
        stage = workflow.next_stage(stage)
    assert path == ["INGESTION", "DETECTION", "BASELINE", "REPAIR", "REPORT"]
    assert workflow.next_stage(PipelineStage.DETECTION, ok=False) == PipelineStage.FAILED
    ok("Pipeline : " + " -> ".join(path) + " -> DONE (échec bloquant -> FAILED)")

    step, chain = RepairStep.ANALYZE, []
    while step != RepairStep.STOP:
        chain.append(step.value)
        step = workflow.next_repair_step(step, ok=True, iteration=1, max_iterations=3)
    assert chain == ["ANALYZE", "REPAIR", "REVIEW", "VALIDATE", "MEMORIZE"]
    ok("Boucle nominale : " + " -> ".join(chain) + " -> STOP")

    assert workflow.after_failure(1, 3, retryable=True) == RepairStep.RETRY
    assert workflow.after_failure(3, 3, retryable=True) == RepairStep.STOP
    assert workflow.after_failure(1, 3, retryable=False) == RepairStep.STOP
    ok("Échec : RETRY tant que itération < 3 et échec imputable au patch, sinon STOP")

    patch = FakeGenerator([GOOD]).generate(make_candidate(), None, SOURCE)

    def v(verdict, before=False):
        return FakeValidator([verdict], repro_before=before).validate("", patch.model_copy(update={"patch_id": "P"}), None)
    cases = [
        ("REJECTED", v(ValidationVerdict.REJECTED), True, True),
        ("REGRESSION", v(ValidationVerdict.REGRESSION), True, True),
        ("AUDIT_ONLY repro déjà vert", v(ValidationVerdict.AUDIT_ONLY, before=True), True, True),
        ("AUDIT_ONLY environnement cassé", v(ValidationVerdict.AUDIT_ONLY), False, False),
    ]
    for label, val, env_ok, expected in cases:
        retry, feedback = workflow.classify_validation(val, patch.model_copy(update={"patch_id": "P"}), env_ok)
        assert retry == expected, label
        print(f"     {label:<32} -> {'RETRY' if retry else 'STOP '} | {feedback.splitlines()[0][:70]}")
    retry, _ = workflow.classify_validation(v(ValidationVerdict.AUDIT_ONLY),
                                            patch.model_copy(update={"repro_test_code": ""}), True)
    assert retry is False
    ok("Classification des échecs : seuls les échecs imputables au patch/test relancent la boucle")


# =============================================================================
# K4.2 — Coordination et contrats
# =============================================================================

def test_k42_orchestration_contracts():
    header("K4.2 — Orchestrateur : agents coordonnés, contrats Pydantic")
    events = []
    orch, parts = build(verdicts=[ValidationVerdict.ACCEPTED], n_defects=2,
                        on_event=lambda s, m, p: events.append((s, p)))
    report = orch.run("https://example.org/shop.git")

    assert report.status == PipelineStatus.COMPLETED and report.stage_reached == PipelineStage.DONE
    assert report.defects_detected == 2 and len(report.outcomes) == 2
    assert all(o.status == DefectStatus.FIXED for o in report.outcomes)
    o = report.outcomes[0]
    assert o.analysis.cwe_id == "CWE-457" and o.final_patch.patch_id == "PATCH-001.1"
    assert o.validation.verdict == ValidationVerdict.ACCEPTED and o.experience_id == "EXP-test"
    ok(f"2 défauts -> 2 FIXED ; contrats DefectCandidate -> DefectAnalysis -> RepairPatch -> ValidationResult -> expérience")

    assert parts["detector"].files == ["pricing.py"]
    ok("Le détecteur LLM ne reçoit que le code de production (tests exclus)")

    assert [s for s, _ in events][:2] == ["INGESTION", "DETECTION"] and events[-1][1] == 100
    assert all(p1 <= p2 for (_, p1), (_, p2) in zip(events, events[1:]))
    ok(f"Progression publiée ({len(events)} événements, croissante jusqu'à 100 %) pour l'API /status")

    assert parts["validator"].released and parts["loader"].cleaned
    assert set(report.stage_durations) >= {"INGESTION", "DETECTION", "BASELINE", "REPAIR"}
    ok("Nettoyage effectué (clone + baseline) et durée mesurée par étape")

    md = render_markdown(report)
    assert "CORRIGÉ (prouvé)" in md and "```diff" in md
    out = save_json(report, str(Path(tempfile.mkdtemp(prefix="us08_json_")) / "r.json"))
    TMP_DIRS.append(str(out.parent))
    assert out.stat().st_size > 0
    ok("Rapport Markdown et JSON générés")


# =============================================================================
# K4.3 — Boucle de rétroaction bornée
# =============================================================================

def test_k43_feedback_loop():
    header("K4.3 — Boucle de rétroaction bornée (Anti-Piège 4)")
    V = ValidationVerdict

    analyzer, generator = FakeAnalyzer(), FakeGenerator([NO_FIX, NO_FIX, GOOD])
    orch, _ = build(verdicts=[V.REJECTED, V.REGRESSION, V.ACCEPTED], analyzer=analyzer, generator=generator)
    o = orch.run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and len(o.attempts) == 3
    assert [a.verdict for a in o.attempts] == [V.REJECTED, V.REGRESSION, V.ACCEPTED]
    assert analyzer.feedbacks[0] == "" and "REFUSÉE" in analyzer.feedbacks[1] and "RÉGRESSION" in analyzer.feedbacks[2]
    assert "AssertionError" in generator.feedbacks[1] and "test_child" in generator.feedbacks[2]
    assert o.final_patch.patch_id == "PATCH-001.3"
    ok("REJECTED -> REGRESSION -> ACCEPTED : corrigé à l'itération 3")
    ok("Retour d'échec (trace pytest, tests régressés, patch refusé) transmis à Analysis ET Repair")

    orch, parts = build(verdicts=[V.REJECTED])
    o = orch.run("x").outcomes[0]
    assert len(o.attempts) == 3 and o.status == DefectStatus.FAILED and parts["validator"].calls == 3
    ok("Toujours REJECTED : arrêt après 3 itérations exactement -> FAILED (aucun patch faux proposé)")

    orch, _ = build(verdicts=[V.REJECTED], max_iterations=1)
    assert len(orch.run("x").outcomes[0].attempts) == 1
    ok("Borne configurable (MAX_REPAIR_ITERATIONS=1 -> 1 itération)")

    orch, parts = build(validator=FakeValidator([V.AUDIT_ONLY], broken=True))
    o = orch.run("x").outcomes[0]
    assert len(o.attempts) == 1 and o.status == DefectStatus.AUDIT_ONLY and o.final_patch is not None
    ok("Environnement de test cassé : pas de relance inutile, patch proposé en AUDIT_ONLY")

    orch, _ = build(validator=FakeValidator([V.AUDIT_ONLY, V.ACCEPTED], repro_before=True))
    o = orch.run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and len(o.attempts) == 2
    ok("Test de repro qui ne reproduisait rien : relance avec consigne, corrigé à l'itération 2")

    generator = FakeGenerator([None, GOOD])
    orch, _ = build(generator=generator)
    o = orch.run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and "search_block" in generator.feedbacks[1]
    ok("Aucun patch généré à l'itération 1 : relance avec consigne, corrigé à l'itération 2")

    orch, _ = build(generator=FakeGenerator([BROKEN, GOOD]))
    o = orch.run("x").outcomes[0]
    assert o.attempts[0].review_status != "APPROVED" and o.status == DefectStatus.FIXED
    ok(f"Revue refusée ({o.attempts[0].review_status}) : patch non validé, relance, puis corrigé")


# =============================================================================
# K4.4 — Erreurs et timeouts
# =============================================================================

def test_k44_errors_and_timeouts():
    header("K4.4 — Erreurs et timeouts globaux")
    orch, _ = build(loader=FakeLoader(fail=True))
    r = orch.run("https://example.org/introuvable.git")
    assert r.status == PipelineStatus.FAILED and r.stage_reached == PipelineStage.INGESTION
    assert "réseau indisponible" in r.errors[0] and r.finished_at is not None
    ok(f"Clone impossible -> rapport FAILED propre : {r.errors[0][:60]}")

    orch, _ = build(profiler=FakeProfiler(PreflightStatus.REJECTED))
    r = orch.run("x")
    assert r.status == PipelineStatus.REJECTED and not r.outcomes
    ok(f"Préflight refusé -> REJECTED : {r.message}")

    generator = FakeGenerator([ConnectionError("429 Too Many Requests"), GOOD])
    orch, _ = build(generator=generator)
    o = orch.run("x").outcomes[0]
    assert "ConnectionError" in o.attempts[0].outcome and o.status == DefectStatus.FIXED
    ok("Agent qui plante (quota LLM) : itération en échec, relance, pipeline non interrompu")

    # 8 défauts, 3 réparés à la fois (REPAIR_WORKERS) : les premiers lots tiennent dans le budget, pas le dernier
    orch, parts = build(n_defects=8, validator=FakeValidator([ValidationVerdict.ACCEPTED], delay=0.6),
                        pipeline_timeout=1, max_defects=8)
    r = orch.run("x")
    skipped = r.count(DefectStatus.SKIPPED)
    assert r.status == PipelineStatus.PARTIAL and skipped >= 1 and r.count(DefectStatus.FIXED) >= 1
    ok(f"Budget global dépassé -> PARTIAL : {r.count(DefectStatus.FIXED)} corrigé(s), {skipped} non traité(s)")

    def broken_callback(stage, message, progress):
        raise RuntimeError("UI déconnectée")
    orch, _ = build(on_event=broken_callback)
    assert orch.run("x").status == PipelineStatus.COMPLETED
    ok("Callback de progression défaillant : ignoré, pipeline terminé")

    class CrashBaseline(FakeValidator):
        def compute_baseline(self, repo):
            raise OSError("Docker daemon arrêté")
    orch, _ = build(validator=CrashBaseline([ValidationVerdict.AUDIT_ONLY]))
    r = orch.run("x")
    assert r.status == PipelineStatus.COMPLETED and "Docker daemon arrêté" in r.errors[0]
    ok("Panne Docker pendant la baseline : mode dégradé, incident tracé dans le rapport")


# =============================================================================
# Chaîne réelle avec la sandbox Docker (US06)
# =============================================================================

def test_k43_real_sandbox_loop():
    header("Chaîne réelle : orchestrateur + sandbox Docker : échec -> retour -> correction prouvée")
    from tests.test_us06_pipeline import make_runner
    from validation.validation_agent import ValidationAgent

    ws = tempfile.mkdtemp(prefix="us08_ws_")
    TMP_DIRS.append(ws)
    generator = FakeGenerator([NO_FIX, GOOD])
    orch, _ = build(generator=generator,
                    validator=ValidationAgent(runner=make_runner(), workspace_dir=ws))
    report = orch.run("local://mini-shop")
    o = report.outcomes[0]
    for a in o.attempts:
        print(f"     itération {a.iteration} : {a.verdict.value if a.verdict else '-'} | {a.outcome[:70]}")
    assert report.baseline_passed == 1, report.errors
    assert [a.verdict for a in o.attempts] == [ValidationVerdict.REJECTED, ValidationVerdict.ACCEPTED]
    assert o.status == DefectStatus.FIXED
    assert "Validation REFUSÉE" in generator.feedbacks[1] and "Trace pytest" in generator.feedbacks[1]
    ok(f"Vraie sandbox : patch inefficace REJECTED, trace pytest renvoyée, correctif ACCEPTED ({report.duration_seconds:.0f}s)")


if __name__ == "__main__":
    tests = [
        ("K4.1", test_k41_workflow_graph),
        ("K4.2", test_k42_orchestration_contracts),
        ("K4.3", test_k43_feedback_loop),
        ("K4.4", test_k44_errors_and_timeouts),
        ("K4.3-réel", test_k43_real_sandbox_loop),
    ]
    passed = 0
    try:
        for label, fn in tests:
            try:
                fn()
                passed += 1
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"\n  ❌ ECHEC [{label}] : {e!r}")
    finally:
        for d in TMP_DIRS:
            shutil.rmtree(d, ignore_errors=True)
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US08 ORCHESTRATION : 100% SUCCÈS !")
    print(SEP)
    sys.exit(0 if passed == len(tests) else 1)
