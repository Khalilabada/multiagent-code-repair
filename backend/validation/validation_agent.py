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

"""

import ast
import os
import hashlib
import re
import sys
import time
from pathlib import Path

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import RepairPatch, TestRunResult, ValidationResult, ValidationVerdict
from repair.isolated_patcher import IsolatedPatcher
from validation.sandbox_runner import (
    REQUIREMENT_FILES,
    SandboxRunner,
    SandboxUnavailableError,
    make_temp_dir,
    python_root,
)

SUPPORTED_EXTENSIONS = {".py"}   # V1 du CdC : Python uniquement
TRACE_CHARS = 2500


class TestBaseline(BaseModel):
    """État de la suite de tests du dépôt AVANT toute correction (référence K3.4)."""
    __test__ = False

    test_run        : TestRunResult
    deps_dir        : str | None = None
    install_ok      : bool = True
    install_message : str = ""
    sandbox_error   : str | None = None
    sandbox_image   : str = ""
    python_info     : str = ""
    deps_shared     : bool = False   # dossier de dépendances en cache : ne pas le supprimer

    @property
    def has_tests(self) -> bool:
        return self.test_run.total > 0

    @property
    def environment_broken(self) -> bool:
        """La suite ne peut pas tourner correctement (dépendances manquantes, collecte cassée…)."""
        if self.sandbox_error:
            return True
        run = self.test_run
        if run.timed_out:
            # Suite trop longue ≠ environnement cassé : la validation ciblée (tests liés au module) prend le relais.
            # Seule une installation échouée rend l'environnement suspect.
            return not self.install_ok
        return run.passed == 0 and (run.errors > 0 or run.exit_code in (2, 3, 4))


class ValidationAgent:
    """Agent de validation : applique le patch en isolation, teste et décide."""

    def __init__(
        self,
        runner: SandboxRunner | None = None,
        patcher: IsolatedPatcher | None = None,
        workspace_dir: str = "workspace_temp",
    ):
        self.runner = runner or SandboxRunner()
        self.workspace_dir = workspace_dir
        self._verified_red: set[tuple[str, str]] = set()   # (dépôt, test) déjà vus ROUGES sur le code d'origine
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

        self._purge_deps_cache()
        iso = self.patcher.create_isolated_workspace(repo_path)
        try:
            install, deps_dir, cache_dir, cached = self._install_deps(iso)
            run = self.runner.run_pytest(iso, deps_dir=deps_dir, timeout=settings.BASELINE_TIMEOUT)
            if not cached and not install.success and cache_dir is not None and run.passed > 0 and not run.timed_out:
                # Un paquet non compilable (ex. typed-ast sans gcc) mais les tests tournent : l'installation est
                # utilisable. Sans ce repère, chaque analyse refaisait plusieurs minutes d'installation inutile.
                (cache_dir / ".ok").write_text(f"partiel : {install.message}", encoding="utf-8")
            return TestBaseline(
                test_run=run,
                deps_dir=deps_dir,
                install_ok=install.success,
                install_message=install.message,
                sandbox_image=self.runner.image,
                python_info=python_info,
                deps_shared=cache_dir is not None,   # même incomplet : les téléchargements serviront au prochain essai
            )
        finally:
            self.patcher.cleanup(iso)

    def run_new_tests(self, repo_path: str, test_code: str, timeout: int) -> TestRunResult:
        """Exécute un fichier de tests écrit par l'agent sur une copie du dépôt, sans lancer la suite existante."""
        self.runner.select_image_for(repo_path)
        self.runner.ensure_ready()
        iso = self.patcher.create_isolated_workspace(repo_path)
        deps_dir = cache_dir = None
        try:
            _, deps_dir, cache_dir, _ = self._install_deps(iso)
            target = self._write_test_file(iso, "tests/test_repro_exploration.py", test_code)
            return self.runner.run_pytest(iso, deps_dir, [target], timeout=timeout)
        finally:
            self.patcher.cleanup(iso)
            if deps_dir and cache_dir is None:
                self.runner.remove_deps(deps_dir)

    def trace_symptom(self, repo_path: str, test_code: str, baseline: TestBaseline, test_file: str = "tests/test_repro_symptome.py",
                      patches: list[RepairPatch] = ()) -> tuple[TestRunResult, list[tuple[str, int]]]:
        """Exécute le test du symptôme sur le code d'origine (plus `patches`) : (résultat, fonctions traversées par ses échecs)."""
        from analyzer.symptom import TRACE_FILE, TRACER, read_trace
        if baseline.sandbox_image and self.runner.mode == "docker":
            self.runner.image = baseline.sandbox_image
        iso = self.patcher.create_isolated_workspace(repo_path)
        try:
            for patch in patches:
                self.patcher.apply_patch(iso, patch, write_repro_test=False)
            trace = Path(iso) / TRACE_FILE
            trace.unlink(missing_ok=True)   # un fichier du dépôt ne doit pas passer pour notre trace
            target = self._write_test_file(iso, test_file, test_code + TRACER)
            run = self.runner.run_pytest(iso, baseline.deps_dir, [target], timeout=settings.SCOPED_TIMEOUT)
            return run, read_trace(trace, {t.split("::")[-1].split("[")[0] for t in run.failed_tests})
        finally:
            self.patcher.cleanup(iso)

    def _install_deps(self, iso: str):
        """(installation, dossier des dépendances, dossier de cache ou None, déjà en cache)."""
        # Cache : mêmes fichiers de dépendances + même image = mêmes paquets. On évite ainsi de
        # réinstaller (plusieurs minutes) à chaque analyse d'un dépôt déjà vu.
        cache_dir = self._deps_cache_dir(iso)
        cached = cache_dir is not None and (cache_dir / ".ok").is_file() and self.runner.deps_ready(str(cache_dir))
        deps_dir = str(cache_dir) if cache_dir is not None else make_temp_dir("deps_", self.workspace_dir)
        if cached:
            (cache_dir / ".ok").touch()   # date de dernière utilisation : lue par _purge_deps_cache
            from validation.sandbox_runner import InstallResult
            install = InstallResult(success=True, deps_dir=deps_dir,
                                    message="Dépendances réutilisées depuis le cache.")
        else:
            if cache_dir is not None:
                cache_dir.mkdir(parents=True, exist_ok=True)
            # Sans aucun test dans le dépôt, l'installation ne sert qu'aux tests de reproduction générés :
            # on ne lui laisse pas 5 minutes (cas réel : 300 s perdus sur un dépôt Flask/celery sans test).
            if self._repo_has_tests(iso):
                install = self.runner.prepare_dependencies(iso, deps_dir)
            else:
                install = self.runner.prepare_dependencies(iso, deps_dir, timeout=settings.NO_TESTS_INSTALL_TIMEOUT)
            if install.success and cache_dir is not None:
                (cache_dir / ".ok").write_text("ok", encoding="utf-8")
        return install, deps_dir, cache_dir, cached

    def _purge_deps_cache(self, days: int = 30) -> None:
        """Supprime les dépendances en cache inutilisées depuis `days` jours (sinon le dossier grossit sans fin)."""
        limit = time.time() - days * 86400
        for d in (Path(self.workspace_dir).resolve() / ".deps_cache").glob("*"):
            ok = d / ".ok"
            # dossier modifié récemment = installation peut-être en cours (sans .ok) : on n'y touche pas
            if d.is_dir() and d.stat().st_mtime < limit and (not ok.is_file() or ok.stat().st_mtime < limit):
                self.runner.remove_deps(str(d))

    @staticmethod
    def _repo_has_tests(path: str) -> bool:
        skip = {"node_modules", "venv", ".venv", ".git", "site-packages", "__pycache__"}
        for _root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in skip]
            if any((f.startswith("test_") or f.endswith("_test.py")) and f.endswith(".py") for f in files):
                return True
        return False

    def check_repro_red(self, repo_path: str, test_code: str, test_file: str,
                        baseline: TestBaseline, defect=None) -> tuple[str, str]:
        """
        TDD d'abord : exécute le test de reproduction sur le code d'ORIGINE (aucun patch).
        Retourne (statut, détail) avec statut :
          RED      le test échoue pour de bon : il reproduit le défaut (le seul cas utilisable)
          GREEN    le test passe déjà : il ne prouve rien
          INVALID  erreur d'import ou de syntaxe à la collecte
          SKIPPED  vérification impossible (sandbox indisponible, langage non supporté)
        """
        if baseline is None or baseline.sandbox_error:
            return "SKIPPED", "Sandbox indisponible."
        if baseline.sandbox_image and self.runner.mode == "docker":
            self.runner.image = baseline.sandbox_image
        iso = self.patcher.create_isolated_workspace(repo_path)
        try:
            target = self._write_test_file(iso, test_file, test_code)
            if target is None:
                return "SKIPPED", "Chemin de test interdit."
            run = self.runner.run_pytest(iso, baseline.deps_dir, [target], timeout=settings.SCOPED_TIMEOUT)
            if run.all_passed:
                return "GREEN", "Le test PASSE déjà sur le code bogué : il ne reproduit pas le défaut."
            if getattr(run, "skipped", 0) > 0 and run.failed == 0 and run.passed == 0 and run.errors == 0:
                return "INVALID", ("Le test de reproduction a été SAUTÉ (pytest.skip) : il n'exécute rien et ne prouve rien. "
                                   "Écris un test qui appelle réellement le code, sans pytest.skip.")
            # Aucun test en échec (pytest a planté, rien collecté) : ce n'est pas un test ROUGE
            if run.failed == 0 or run.timed_out:
                return "INVALID", (run.output or "")[-1200:]
            # Un test qui plante sur un nom indéfini ou un import cassé est mal écrit : il n'est « rouge » que par accident
            broken = re.search(r"^E\s+(NameError|ModuleNotFoundError|ImportError|SyntaxError|IndentationError)\b",
                               run.output or "", re.MULTILINE)
            invented = re.search(r"^E\s+AttributeError: .*has no attribute '(\w+)'", run.output or "", re.MULTILINE)
            in_test = re.search(rf"{re.escape(Path(test_file).name)}:\d+: AttributeError", run.output or "")
            if (defect is not None and invented and in_test
                    and invented.group(1) not in f"{defect.description} {defect.evidence} {defect.code_snippet}"):
                return "INVALID", (f"Ton test utilise « {invented.group(1)} », qui n'existe pas dans le code et que le défaut ne "
                                   "mentionne pas. Utilise seulement les noms réels du module.")
            on_defect = defect is not None and self._fails_on_defect(run.output or "", repo_path, defect)
            # NameError dans la fonction signalée : c'est le défaut lui-même (nom non défini, F821), pas un test mal écrit
            if broken and not (on_defect and broken.group(1) == "NameError") and not re.search(r"^E\s+(AssertionError|assert )", run.output or "", re.MULTILINE):
                return "INVALID", f"Le test échoue pour une mauvaise raison ({broken.group(1)}), pas à cause du défaut.\n" + (run.output or "")[-800:]
            if defect is not None and not on_defect:
                return "INVALID", ("Le test plante AVANT d'atteindre le défaut (préparation incorrecte des objets) : un patch "
                                   f"correct ne pourrait jamais le faire passer. Il doit échouer dans la fonction de la ligne "
                                   f"{defect.line_start}, ou sur un assert. Imite la préparation des tests existants du dépôt.\n"
                                   + (run.output or "")[-800:])
            self._verified_red.add((str(repo_path), test_code))
            return "RED", (run.output or "")[-600:]
        finally:
            self.patcher.cleanup(iso)

    @staticmethod
    def _fails_on_defect(output: str, repo_path: str, defect) -> bool:
        """Vrai si l'échec est un assert, ou si la trace passe par la fonction qui contient le défaut."""
        if re.search(r"^E\s+(AssertionError|assert |Failed: )", output, re.MULTILINE):
            return True
        path = defect.file_path.replace("\\", "/")
        first, last = defect.line_start, max(defect.line_start, defect.line_end)
        try:
            tree = ast.parse((Path(repo_path) / path).read_text(encoding="utf-8-sig", errors="ignore"))
            spans = [(n.lineno, n.end_lineno) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and n.lineno <= first <= n.end_lineno]
            if spans:
                first, last = min(spans, key=lambda s: s[1] - s[0])
        except (OSError, SyntaxError, ValueError):
            pass
        frames = re.findall(r"^(\S.*?\.py):(\d+): ", output, re.MULTILINE)
        return any(name.replace("\\", "/").endswith(path) and first <= int(line) <= last for name, line in frames)

    @staticmethod
    def _related_tests(workspace: str, file_path: str, limit: int = 10) -> list[str]:
        """Fichiers de test qui importent le module modifié (validation ciblée)."""
        stem = Path(file_path).stem
        if stem == "__init__":
            stem = Path(file_path).parent.name
        pattern = re.compile(rf"^\s*(?:from|import)\s+[\w.]*\b{re.escape(stem)}\b", re.MULTILINE)
        root = Path(workspace)
        related: list[str] = []
        for f in sorted(root.rglob("*.py")):
            name = f.name
            if not (name.startswith("test_") or name.endswith("_test.py")) or name.startswith("test_repro_"):
                continue
            rel = f.relative_to(root)
            if any(part in {"node_modules", ".git", "venv", ".venv"} for part in rel.parts):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if pattern.search(text) or name in (f"test_{stem}.py", f"{stem}_test.py"):
                related.append(rel.as_posix())
            if len(related) >= limit:
                break
        return related

    def _deps_cache_dir(self, workspace: str) -> Path | None:
        """Dossier de cache des dépendances, clé = image + contenu des fichiers de dépendances.
        None si le dépôt n'a aucun fichier de dépendances ou en mode local (rien à installer)."""
        if self.runner.mode != "docker":
            return None
        h = hashlib.sha256(self.runner.image.encode() + b"/bin")   # à changer si _install_steps change : réinstalle les dépôts en cache
        found = False
        for name in sorted([*REQUIREMENT_FILES, "pyproject.toml", "setup.py", "setup.cfg"]):
            f = python_root(Path(workspace)) / name
            if f.is_file():
                h.update(name.encode())
                h.update(f.read_bytes())
                found = True
        if not found:
            return None
        return Path(self.workspace_dir).resolve() / ".deps_cache" / h.hexdigest()[:16]

    @staticmethod
    def suite_budget(baseline_seconds: float) -> int:
        """5x la durée de la baseline + 60 s de marge (démarrage Docker), au moins 120 s."""
        return max(120, int(baseline_seconds * 5) + 60)

    def release(self, baseline: TestBaseline | None) -> None:
        """Supprime le dossier de dépendances partagé d'une baseline."""
        if baseline and not baseline.deps_shared:
            self.runner.remove_deps(baseline.deps_dir)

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
        scope = "full"   # étendue de la vérification des régressions, lue par result() au moment de l'appel

        def result(verdict: ValidationVerdict, reason: str, *,
                   repro_before: bool = False, repro_after: bool = False,
                   after: TestRunResult | None = None,
                   regressed: list[str] | None = None,
                   flaky: list[str] | None = None,
                   trace: str | None = None) -> ValidationResult:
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
                regression_scope=scope,
            )

        # --- Garde-fous préalables ---
        if baseline.sandbox_error:
            return result(ValidationVerdict.AUDIT_ONLY,
                          f"Sandbox indisponible, validation impossible : {baseline.sandbox_error}")
        if Path(patch.file_path).name in REQUIREMENT_FILES:
            return self._validate_dependency(repo_path, patch, baseline, result)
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
                elif (str(repo_path), patch.repro_test_code) not in self._verified_red:   # déjà vu ROUGE : inutile de le relancer
                    run_before = self.runner.run_pytest(iso, baseline.deps_dir, [repro_target], timeout=budget)
                    repro_before = run_before.all_passed

            # --- Suite trop longue : validation ciblée (tests liés au module modifié) ---
            scoped = base_run.timed_out or base_run.duration_seconds > settings.SCOPED_SUITE_THRESHOLD
            scope = "scoped" if scoped else "full"
            scoped_targets: list[str] = self._related_tests(iso, patch.file_path) if scoped else []
            scoped_before = TestRunResult(mode=self.runner.mode)
            if scoped and scoped_targets:
                scoped_before = self.runner.run_pytest(iso, baseline.deps_dir, scoped_targets,
                                                       timeout=settings.SCOPED_TIMEOUT)
            if scoped:
                # Ciblée : 2x la durée mesurée sur le code d'origine (+ marge), jamais plus de SCOPED_TIMEOUT.
                # Cas réel (click) : un patch de testing.py a bloqué une suite 9 min au lieu de ~2.
                budget = min(self.suite_budget(scoped_before.duration_seconds),
                             max(120, int(scoped_before.duration_seconds * 2) + 60),
                             settings.SCOPED_TIMEOUT)

            def run_suite() -> TestRunResult:
                if scoped:
                    if not scoped_targets:
                        return TestRunResult(mode=self.runner.mode)
                    return self.runner.run_pytest(iso, baseline.deps_dir, scoped_targets, timeout=budget)
                return self.runner.run_pytest(
                    iso, baseline.deps_dir, ignore=[repro_target] if repro_target else None, timeout=budget)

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
                                 and (run_after.errors > 0 or run_after.exit_code in (2, 4, 5)
                                      or getattr(run_after, "skipped", 0) > 0))   # test sauté : le TEST est invalide, pas le patch

            # --- K3.4 : suite EXISTANTE (sans le test de repro) comparée à la baseline ---
            # Le test de repro est exclu : s'il est défectueux (erreur d'import ou de
            # syntaxe), il ne doit pas casser la collecte et fausser la détection.
            after = run_suite()
            reference = scoped_before if scoped else base_run
            regressed = sorted(set(reference.passed_tests) - set(after.passed_tests))

            # Relance de confirmation : seul un échec REPRODUIT est une régression.
            # Un test qui échoue puis réussit est instable (flaky) et seulement signalé.
            flaky: list[str] = []
            if regressed and not after.timed_out:
                rerun = run_suite()
                if not rerun.timed_out:
                    confirmed = sorted(set(regressed) - set(rerun.passed_tests))
                    flaky = sorted(set(regressed) - set(confirmed))
                    regressed = confirmed
                    after = rerun
            flaky_note = (f" {len(flaky)} test(s) instable(s) ignoré(s) (échec non reproduit) : "
                          f"{', '.join(flaky[:3])}." if flaky else "")

            if scoped:
                flaky_note += (f" Suite complète trop longue : régressions vérifiées sur {len(scoped_targets)} "
                               "fichier(s) de test associé(s) au module modifié." if scoped_targets else
                               " Suite complète trop longue et aucun test associé trouvé : "
                               "régressions NON vérifiées.")

            # --- Décision ---
            if after.timed_out and (scoped_before.timed_out if scoped else base_run.timed_out):
                return result(ValidationVerdict.AUDIT_ONLY,
                              "La suite de tests dépassait déjà le délai AVANT le patch : "
                              "impossible de conclure sur les régressions (revue humaine).",
                              repro_before=repro_before, repro_after=repro_after, after=after, flaky=flaky)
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
                          + (", et les régressions non plus (aucun test d'origine ne passe)." if baseline.environment_broken
                             else ", mais aucune régression détectée." if baseline.has_tests
                             else " et le dépôt n'a pas de tests (mode audit)."))
                return result(ValidationVerdict.AUDIT_ONLY, reason + flaky_note, after=after, flaky=flaky)

            if not repro_after:
                if repro_invalid and not baseline.environment_broken:   # sinon la cause est l'environnement, pas le test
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

            if scoped and not scoped_targets:
                # Aucune régression n'a pu être cherchée : la correction n'est pas PROUVÉE (CdC §1), revue humaine
                scope = "none"
                return result(ValidationVerdict.AUDIT_ONLY,
                              "Test de reproduction ROUGE -> VERT, mais aucune régression n'a pu être vérifiée "
                              "(suite trop longue, aucun test lié au module) : revue humaine." + flaky_note,
                              repro_before=False, repro_after=True, after=after, flaky=flaky)

            if not reference.passed:
                scope = "none"   # preuve L2, pas L3 : il n'y avait rien pour chercher une régression
            return result(ValidationVerdict.ACCEPTED,
                          ("Test de reproduction ROUGE -> VERT et aucune régression." if reference.passed else
                           "Test de reproduction ROUGE -> VERT. Aucun test d'origine ne passait avant le patch : "
                           "régressions non vérifiables." if baseline.has_tests else
                           "Test de reproduction ROUGE -> VERT. Le dépôt n'a aucun test : régressions non vérifiables.") + flaky_note,
                          repro_before=False, repro_after=True, after=after, flaky=flaky)
        finally:
            self.patcher.cleanup(iso)

    def _validate_dependency(self, repo_path: str, patch: RepairPatch, baseline: TestBaseline, result) -> ValidationResult:
        """Nouvelle version d'une bibliothèque : on l'installe vraiment, puis toute la suite doit passer comme avant."""
        def complete(b: TestBaseline) -> bool:   # un cache « partiel » se présente comme une installation réussie
            ok = Path(b.deps_dir or "") / ".ok"
            return b.install_ok and not (ok.is_file() and ok.read_text(encoding="utf-8").startswith("partiel"))

        iso, after = self.patcher.create_isolated_workspace(repo_path), None
        try:
            applied = self.patcher.apply_patch(iso, patch, write_repro_test=False)
            if not applied.success:
                return result(ValidationVerdict.REJECTED, f"Patch inapplicable : {applied.message}")
            after = self.compute_baseline(iso)
            run, before = after.test_run, baseline.test_run
            if complete(baseline) and not complete(after):
                return result(ValidationVerdict.REJECTED, "La nouvelle version ne s'installe pas avec les autres "
                              f"dépendances du dépôt. {after.install_message}", after=run, trace=run.output)
            if before.timed_out or run.timed_out:
                return result(ValidationVerdict.AUDIT_ONLY, "Suite de tests trop longue : régressions non vérifiées.", after=run)
            regressed = set(before.passed_tests) - set(run.passed_tests)
            if regressed:   # seul un échec reproduit est une régression
                run = self.runner.run_pytest(iso, after.deps_dir, timeout=self.suite_budget(before.duration_seconds))
                regressed &= set(before.passed_tests) - set(run.passed_tests)
            if regressed:
                return result(ValidationVerdict.REGRESSION, f"La nouvelle version casse {len(regressed)} test(s) : "
                              "le code doit être adapté.", after=run, regressed=sorted(regressed), trace=run.output)
            if not complete(after):
                note = "installation incomplète (déjà le cas avant) : mise à jour non vérifiée."
            elif before.passed:
                note = f"elle s'installe et les {before.passed} tests du dépôt passent toujours."
            else:
                note = "elle s'installe, mais aucun test ne passe dans ce dépôt : compatibilité non vérifiée."
            return result(ValidationVerdict.AUDIT_ONLY, f"Version sans vulnérabilité connue ; {note}", after=run)
        finally:
            self.release(after)
            self.patcher.cleanup(iso)

    def validate_together(self, repo_path: str, patches: list[RepairPatch], baseline: TestBaseline) -> str | None:
        """Applique toutes les corrections dans UNE copie et relance les tests. None = tout tient ensemble,
        sinon le problème en clair (lignes en conflit, correction ou test d'origine cassé)."""
        if baseline.sandbox_image and self.runner.mode == "docker":
            self.runner.image = baseline.sandbox_image
        iso = self.patcher.create_isolated_workspace(repo_path)
        try:
            repro: list[str] = []
            for i, patch in enumerate(patches):
                applied = self.patcher.apply_patch(iso, patch, write_repro_test=False)
                if not applied.success:
                    return f"{patch.defect_id} touche les mêmes lignes qu'une autre correction"
                target = Path(patch.repro_test_file or "tests/test_repro.py")
                # un fichier par défaut : deux défauts du même module ont le même nom de test
                rel = self._write_test_file(iso, str(target.with_name(f"{target.stem}_{i}.py")), patch.repro_test_code)
                if rel:
                    repro.append(rel)
            run = self.runner.run_pytest(iso, baseline.deps_dir, repro, timeout=settings.SCOPED_TIMEOUT)
            if not run.all_passed:
                return "au moins un test de reproduction échoue (" + ", ".join(run.failed_tests[:3]) + ")"
            base = baseline.test_run
            if base.timed_out or base.duration_seconds > settings.SCOPED_SUITE_THRESHOLD:
                return None   # shortcut: suite trop longue, régressions croisées non cherchées ; à cibler si besoin
            budget = self.suite_budget(base.duration_seconds)
            broken = set(base.passed_tests)
            for _ in range(2):   # seul un échec reproduit compte (tests instables)
                if not broken:
                    break
                broken -= set(self.runner.run_pytest(iso, baseline.deps_dir, ignore=repro, timeout=budget).passed_tests)
            return f"{len(broken)} test(s) d'origine cassé(s) ({', '.join(sorted(broken)[:3])})" if broken else None
        finally:
            self.patcher.cleanup(iso)

    def keep_intact(self, repo_path: str, patches: list[RepairPatch], baseline: TestBaseline,
                    time_left=lambda: 1.0) -> tuple[list[RepairPatch], TestRunResult | None, set[str]]:
        """Plus grand groupe de modifications trouvé qui laisse passer tous les tests d'origine, avec sa dernière exécution
        et les tests cassés par les autres. Un groupe qui casse un test est coupé en deux, jusqu'au fichier fautif."""
        if baseline.sandbox_image and self.runner.mode == "docker":
            self.runner.image = baseline.sandbox_image
        base, last, culprits = set(baseline.test_run.passed_tests), None, set()

        def intact(group: list[RepairPatch]) -> bool:
            nonlocal last
            if time_left() <= 0:
                return False
            iso = self.patcher.create_isolated_workspace(repo_path)
            try:
                if not all(self.patcher.apply_patch(iso, p, write_repro_test=False).success for p in group):
                    return False
                broken = base
                for _ in range(2):   # seul un échec reproduit compte (tests instables)
                    run = self.runner.run_pytest(iso, baseline.deps_dir, timeout=self.suite_budget(baseline.test_run.duration_seconds))
                    broken = broken - set(run.passed_tests)
                    if not broken:
                        last = run
                        return True
                culprits.update(broken)
                return False
            finally:
                self.patcher.cleanup(iso)

        def keep(group: list[RepairPatch]) -> list[RepairPatch]:
            if not group or intact(group):
                return group
            if len(group) == 1:
                return []
            left, right = keep(group[:len(group) // 2]), keep(group[len(group) // 2:])
            return left + right if not left or not right or intact(left + right) else left

        return keep(patches), last, culprits

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------

    @staticmethod
    def _write_repro_test(iso: str, patch: RepairPatch) -> str | None:
        """Écrit le test de repro dans la copie isolée (anti path traversal). Retourne son chemin relatif."""
        return ValidationAgent._write_test_file(iso, patch.repro_test_file, patch.repro_test_code)

    @staticmethod
    def _write_test_file(iso: str, rel_path: str, code: str) -> str | None:
        root = Path(iso).resolve()
        target = (root / rel_path).resolve()
        try:
            rel = target.relative_to(root)
        except ValueError:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding="utf-8", newline="\n")
        return rel.as_posix()
