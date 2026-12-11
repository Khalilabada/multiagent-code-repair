"""
backend/validation/validation_agent.py
US06 — Validation Agent.

Tâches :
  K3.3 — Validation formelle en 2 temps : le test de reproduction doit être
         ROUGE avant le patch puis VERT après (Anti-Piège 2).
  K3.4 — Détection des régressions : aucun test qui passait dans la baseline
         ne doit échouer après le patch.

Verdicts (ValidationVerdict) :
  ACCEPTED   : repro ROUGE -> VERT et aucune régression.
  REGRESSION : au moins un test de la baseline est cassé par le patch.
  REJECTED   : patch inapplicable, repro toujours ROUGE, ou suite bloquée (timeout).
  AUDIT_ONLY : impossible de prouver la correction automatiquement
               (pas de test de repro, repro déjà VERT avant le patch,
               environnement de test non fonctionnel, langage non supporté)
               -> revue humaine requise.

Le dépôt d'origine n'est jamais modifié : chaque validation travaille sur
une copie isolée créée par IsolatedPatcher (CdC §1, §8, §12).

Responsable : Khalil Ben Abada
"""

import sys
import time
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import RepairPatch, TestRunResult, ValidationResult, ValidationVerdict
from repair.isolated_patcher import IsolatedPatcher
from validation.sandbox_runner import (
    SandboxRunner,
    SandboxUnavailableError,
    make_temp_dir,
    remove_dir,
)

SUPPORTED_EXTENSIONS = {".py"}   # V1 du CdC : Python uniquement
TRACE_CHARS = 2500


class TestBaseline(BaseModel):
    """État de la suite de tests du dépôt AVANT toute correction (référence K3.4)."""
    __test__ = False

    test_run        : TestRunResult
    deps_dir        : Optional[str] = None
    install_ok      : bool = True
    install_message : str = ""
    sandbox_error   : Optional[str] = None
    sandbox_image   : str = ""
    python_info     : str = ""

    @property
    def has_tests(self) -> bool:
        return self.test_run.total > 0

    @property
    def environment_broken(self) -> bool:
        """La suite ne peut pas tourner correctement (dépendances manquantes, collecte cassée…)."""
        if self.sandbox_error:
            return True
        run = self.test_run
        return run.passed == 0 and (run.errors > 0 or run.exit_code in (2, 3, 4) or run.timed_out)


class ValidationAgent:
    """Agent de validation : applique le patch en isolation, teste et décide."""

    def __init__(
        self,
        runner: Optional[SandboxRunner] = None,
        patcher: Optional[IsolatedPatcher] = None,
        workspace_dir: str = "workspace_temp",
    ):
        self.runner = runner or SandboxRunner()
        self.workspace_dir = workspace_dir
        self.patcher = patcher or IsolatedPatcher(base_workspace_dir=workspace_dir)

    # ------------------------------------------------------------------
    # Baseline (une fois par dépôt)
    # ------------------------------------------------------------------

    def compute_baseline(self, repo_path: str) -> TestBaseline:
        """
        Choisit la sandbox selon la version de Python du dépôt, installe les
        dépendances puis exécute la suite complète sur le code d'origine.
        """
        # Choix de l'image (sandbox-python:3.10 … 3.13) selon requires-python & co
        python_info = self.runner.select_image_for(repo_path)
        try:
            self.runner.ensure_ready()
        except SandboxUnavailableError as e:
            return TestBaseline(test_run=TestRunResult(mode=self.runner.mode),
                                install_ok=False, sandbox_error=str(e),
                                sandbox_image=self.runner.image, python_info=python_info)

        iso = self.patcher.create_isolated_workspace(repo_path)
        deps_dir = make_temp_dir("deps_", self.workspace_dir)
        try:
            install = self.runner.prepare_dependencies(iso, deps_dir)
            run = self.runner.run_pytest(iso, deps_dir=deps_dir)
            return TestBaseline(
                test_run=run,
                deps_dir=deps_dir,
                install_ok=install.success,
                install_message=install.message,
                sandbox_image=self.runner.image,
                python_info=python_info,
            )
        finally:
            self.patcher.cleanup(iso)

    @staticmethod
    def suite_budget(baseline_seconds: float) -> int:
        """5x la durée de la baseline + 60 s de marge (démarrage Docker), au moins 120 s."""
        return max(120, int(baseline_seconds * 5) + 60)

    def release(self, baseline: Optional[TestBaseline]) -> None:
        """Supprime le dossier de dépendances partagé d'une baseline."""
        if baseline:
            remove_dir(baseline.deps_dir)

    # ------------------------------------------------------------------
    # Validation d'un patch
    # ------------------------------------------------------------------

    def validate(
        self,
        repo_path: str,
        patch: RepairPatch,
        baseline: TestBaseline,
        iteration: int = 1,
    ) -> ValidationResult:
        start = time.time()
        base_run = baseline.test_run

        def result(verdict: ValidationVerdict, reason: str, *,
                   repro_before: bool = False, repro_after: bool = False,
                   after: Optional[TestRunResult] = None,
                   regressed: Optional[list[str]] = None,
                   flaky: Optional[list[str]] = None,
                   trace: Optional[str] = None) -> ValidationResult:
            after = after or TestRunResult(mode=self.runner.mode)
            return ValidationResult(
                defect_id=patch.defect_id,
                patch_id=patch.patch_id,
                verdict=verdict,
                repro_test_before=repro_before,
                repro_test_after=repro_after,
                regression_found=bool(regressed),
                regressed_tests=regressed or [],
                flaky_tests=flaky or [],
                tests_passed_before=base_run.passed,
                tests_failed_before=base_run.failed + base_run.errors,
                tests_passed_after=after.passed,
                tests_failed_after=after.failed + after.errors,
                iteration=iteration,
                duration_seconds=round(time.time() - start, 2),
                sandbox_mode=self.runner.mode,
                sandbox_image=self.runner.image if self.runner.mode == "docker" else "",
                reason=reason,
                error_output=(trace or None) and trace[-TRACE_CHARS:],
            )

        # --- Garde-fous préalables ---
        if baseline.sandbox_error:
            return result(ValidationVerdict.AUDIT_ONLY,
                          f"Sandbox indisponible, validation impossible : {baseline.sandbox_error}")
        if Path(patch.file_path).suffix.lower() not in SUPPORTED_EXTENSIONS:
            return result(ValidationVerdict.AUDIT_ONLY,
                          "Validation pytest disponible pour Python uniquement (V1 du CdC).")

        if baseline.sandbox_image and self.runner.mode == "docker":
            self.runner.image = baseline.sandbox_image   # même Python que la baseline

        has_repro = bool(patch.repro_test_code.strip() and patch.repro_test_file)
        iso = self.patcher.create_isolated_workspace(repo_path)
        # Délai proportionnel à la baseline : un patch qui bloque (boucle infinie) est
        # coupé vite au lieu d'attendre SUITE_TIMEOUT (600 s) pour une suite de 10 s.
        budget = self.suite_budget(base_run.duration_seconds)
        try:
            # --- K3.3 (temps 1) : le test de repro doit être ROUGE sur le code d'origine ---
            repro_before = False
            repro_target = None
            if has_repro:
                repro_target = self._write_repro_test(iso, patch)
                if repro_target is None:
                    has_repro = False
                else:
                    run_before = self.runner.run_pytest(iso, baseline.deps_dir, [repro_target], timeout=budget)
                    repro_before = run_before.all_passed

            # --- Application du patch dans la copie isolée ---
            applied = self.patcher.apply_patch(iso, patch, write_repro_test=False)
            if not applied.success:
                return result(ValidationVerdict.REJECTED,
                              f"Patch inapplicable : {applied.message}",
                              repro_before=repro_before)

            # --- K3.3 (temps 2) : le test de repro doit être VERT après le patch ---
            repro_after = False
            repro_trace = ""
            repro_invalid = False
            if has_repro:
                run_after = self.runner.run_pytest(iso, baseline.deps_dir, [repro_target], timeout=budget)
                if not run_after.all_passed and not run_after.timed_out:
                    # Relance de confirmation : un échec isolé peut venir d'un test instable
                    run_after = self.runner.run_pytest(iso, baseline.deps_dir, [repro_target], timeout=budget)
                repro_after = run_after.all_passed
                repro_trace = run_after.output
                # Erreur de collecte (import, syntaxe) et aucun test exécuté :
                # c'est le TEST généré qui est invalide, pas forcément le patch.
                repro_invalid = (not repro_after and run_after.failed == 0
                                 and run_after.passed == 0
                                 and (run_after.errors > 0 or run_after.exit_code in (2, 4, 5)))

            # --- K3.4 : suite EXISTANTE (sans le test de repro) comparée à la baseline ---
            # Le test de repro est exclu : s'il est défectueux (erreur d'import ou de
            # syntaxe), il ne doit pas casser la collecte et fausser la détection.
            after = self.runner.run_pytest(
                iso, baseline.deps_dir, ignore=[repro_target] if repro_target else None,
                timeout=budget,
            )
            regressed = sorted(set(base_run.passed_tests) - set(after.passed_tests))

            # Relance de confirmation : seul un échec REPRODUIT est une régression.
            # Un test qui échoue puis réussit est instable (flaky) et seulement signalé.
            flaky: list[str] = []
            if regressed and not after.timed_out:
                rerun = self.runner.run_pytest(
                    iso, baseline.deps_dir, ignore=[repro_target] if repro_target else None,
                    timeout=budget,
                )
                if not rerun.timed_out:
                    confirmed = sorted(set(regressed) - set(rerun.passed_tests))
                    flaky = sorted(set(regressed) - set(confirmed))
                    regressed = confirmed
                    after = rerun
            flaky_note = (f" {len(flaky)} test(s) instable(s) ignoré(s) (échec non reproduit) : "
                          f"{', '.join(flaky[:3])}." if flaky else "")

            # --- Décision ---
            if after.timed_out:
                return result(ValidationVerdict.REJECTED,
                              "La suite de tests ne se termine plus après le patch (timeout) : "
                              "boucle infinie ou blocage probable.",
                              repro_before=repro_before, repro_after=repro_after,
                              after=after, trace=after.output)

            if regressed:
                return result(ValidationVerdict.REGRESSION,
                              f"{len(regressed)} test(s) de la baseline cassé(s) par le patch.",
                              repro_before=repro_before, repro_after=repro_after,
                              after=after, regressed=regressed, flaky=flaky, trace=after.output)

            if not has_repro:
                reason = ("Aucun test de reproduction fourni : la correction ne peut pas être prouvée"
                          + (", mais aucune régression détectée." if baseline.has_tests
                             else " et le dépôt n'a pas de tests (mode audit)."))
                return result(ValidationVerdict.AUDIT_ONLY, reason + flaky_note, after=after, flaky=flaky)

            if not repro_after:
                if repro_invalid:
                    return result(ValidationVerdict.AUDIT_ONLY,
                                  "Le test de reproduction généré est invalide (erreur d'import ou de "
                                  "syntaxe à la collecte) : correction non prouvée, aucune régression détectée.",
                                  repro_before=repro_before, after=after, flaky=flaky, trace=repro_trace)
                if baseline.environment_broken:
                    return result(ValidationVerdict.AUDIT_ONLY,
                                  "Environnement de test non fonctionnel (dépendances ou collecte) : "
                                  f"{baseline.install_message or 'la baseline ne passe aucun test'}.",
                                  repro_before=repro_before, after=after, flaky=flaky, trace=repro_trace)
                return result(ValidationVerdict.REJECTED,
                              "Le test de reproduction échoue encore après le patch : le bug n'est pas corrigé.",
                              repro_before=repro_before, after=after, flaky=flaky, trace=repro_trace)

            if repro_before:
                return result(ValidationVerdict.AUDIT_ONLY,
                              "Le test de reproduction passait déjà AVANT le patch : "
                              "il ne reproduit pas le bug, la correction n'est pas prouvée.",
                              repro_before=True, repro_after=True, after=after, flaky=flaky)

            return result(ValidationVerdict.ACCEPTED,
                          "Test de reproduction ROUGE -> VERT et aucune régression." + flaky_note,
                          repro_before=False, repro_after=True, after=after, flaky=flaky)
        finally:
            self.patcher.cleanup(iso)

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------

    @staticmethod
    def _write_repro_test(iso: str, patch: RepairPatch) -> Optional[str]:
        """Écrit le test de repro dans la copie isolée (anti path traversal). Retourne son chemin relatif."""
        root = Path(iso).resolve()
        target = (root / patch.repro_test_file).resolve()
        try:
            rel = target.relative_to(root)
        except ValueError:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(patch.repro_test_code, encoding="utf-8", newline="\n")
        return rel.as_posix()
