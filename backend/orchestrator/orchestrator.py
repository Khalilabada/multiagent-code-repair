"""
backend/orchestrator/orchestrator.py
US08 — Orchestrateur multi-agent.

  K4.2 : coordonne les agents (US01 -> US07) en faisant circuler les contrats Pydantic.
  K4.3 : boucle de rétroaction bornée : en cas d'échec (revue, test, régression), le binôme
         Analysis/Repair est relancé avec le message d'erreur, au plus MAX_REPAIR_ITERATIONS fois.
  K4.4 : toute défaillance (timeout, réseau, quota LLM, Docker absent, exception d'un agent)
         est interceptée : le pipeline produit TOUJOURS un PipelineReport propre.

Les agents sont injectables (tests sans LLM ni Docker) ; par défaut les vrais agents sont créés.

Responsable : Khalil Ben Abada
"""

import sys
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    DefectOutcome,
    DefectStatus,
    PipelineReport,
    PipelineStage,
    PipelineStatus,
    PreflightStatus,
    RepairAttempt,
    RepairPatch,
    ValidationResult,
    ValidationVerdict,
)
from orchestrator import workflow

# Callback de progression : (étape, message, pourcentage 0-100) — branché plus tard sur l'API /status
EventCallback = Callable[[str, str, int], None]


def _print_event(stage: str, message: str, progress: int) -> None:
    print(f"[{progress:>3}%] {stage:<10} {message}")


class PipelineTimeout(Exception):
    """Budget global PIPELINE_TIMEOUT épuisé."""


class RepairOrchestrator:
    """Coordonne Repository Analyzer, Detection, Analysis, Repair, Validation et RAG dynamique."""

    def __init__(
        self,
        *,
        loader=None,
        profiler=None,
        static_analyzer=None,
        detector=None,
        defect_filter=None,
        analyzer=None,
        generator=None,
        reviewer=None,
        validator=None,
        memory=None,
        validate: bool = True,
        max_iterations: Optional[int] = None,
        max_defects: Optional[int] = None,
        max_llm_files: Optional[int] = None,
        pipeline_timeout: Optional[int] = None,
        workspace_dir: Optional[str] = None,
        on_event: Optional[EventCallback] = None,
    ):
        self.workspace_dir = workspace_dir or settings.WORKSPACE_DIR
        self.validate_patches = validate
        self.max_iterations = max(1, max_iterations or settings.MAX_REPAIR_ITERATIONS)
        self.max_defects = settings.MAX_DEFECTS if max_defects is None else max_defects
        self.max_llm_files = settings.MAX_LLM_FILES if max_llm_files is None else max_llm_files
        self.pipeline_timeout = pipeline_timeout or settings.PIPELINE_TIMEOUT
        self.on_event = on_event or _print_event

        # Agents injectés (ou créés à la demande dans _ensure_agents)
        self.loader, self.profiler = loader, profiler
        self.static_analyzer, self.detector, self.defect_filter = static_analyzer, detector, defect_filter
        self.analyzer, self.generator, self.reviewer = analyzer, generator, reviewer
        self.validator, self.memory = validator, memory

        self._deadline = 0.0

    # ------------------------------------------------------------------
    # Construction paresseuse des vrais agents
    # ------------------------------------------------------------------

    def _ensure_agents(self) -> None:
        from analyzer.defect_filter import DefectFilter
        from analyzer.llm_detector import LLMDetector
        from analyzer.project_profiler import ProjectProfiler
        from analyzer.repo_loader import RepoLoader
        from analyzer.static_analyzer import StaticAnalyzer
        from rag.retriever import StaticRAGRetriever
        from repair.defect_analyzer import DefectAnalyzer
        from repair.patch_generator import PatchGenerator
        from repair.patch_reviewer import PatchReviewer

        retriever = None
        if any(a is None for a in (self.detector, self.analyzer, self.generator)):
            retriever = StaticRAGRetriever()
        self.loader = self.loader or RepoLoader(base_workspace_dir=self.workspace_dir)
        self.profiler = self.profiler or ProjectProfiler()
        self.static_analyzer = self.static_analyzer or StaticAnalyzer()
        self.detector = self.detector or LLMDetector(retriever=retriever)
        self.defect_filter = self.defect_filter or DefectFilter()
        self.analyzer = self.analyzer or DefectAnalyzer(retriever=retriever)
        self.generator = self.generator or PatchGenerator(retriever=retriever)
        self.reviewer = self.reviewer or PatchReviewer()
        if self.memory is None:
            self.memory = getattr(self.generator, "memory", None)
        if self.validate_patches and self.validator is None:
            from validation.validation_agent import ValidationAgent
            self.validator = ValidationAgent(workspace_dir=self.workspace_dir)

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def run(self, repo_url: str) -> PipelineReport:
        """Exécute le pipeline complet. Ne lève jamais : toute erreur finit dans le rapport."""
        started = time.time()
        self._deadline = started + self.pipeline_timeout
        report = PipelineReport(
            run_id=uuid.uuid4().hex[:8],
            repo_url=repo_url,
            status=PipelineStatus.COMPLETED,
            stage_reached=PipelineStage.INGESTION,
            started_at=datetime.now(),
            max_iterations=self.max_iterations,
        )
        local_path: Optional[str] = None
        baseline = None
        stage = PipelineStage.INGESTION

        try:
            self._ensure_agents()

            # --- INGESTION (US01) ---
            self._emit(stage, f"Clonage et profilage de {repo_url}", 2)
            with self._timed(report, stage):
                local_path, commit = self.loader.clone_repository(repo_url)
                profile = self.profiler.build(repo_url=repo_url, local_path=local_path)
            report.commit_hash, report.language = commit, profile.detected_language
            if profile.preflight_status != PreflightStatus.ELIGIBLE:
                report.status = PipelineStatus.REJECTED
                report.message = f"Dépôt refusé par le préflight : {profile.preflight_message}"
                self._emit(stage, report.message, 100)
                return report

            # --- DETECTION (US03) ---
            stage = report.stage_reached = workflow.next_stage(stage)
            self._emit(stage, "Analyse statique + détection LLM", 10)
            with self._timed(report, stage):
                defects = self._detect(local_path, profile)
            report.defects_detected = len(defects)
            if self.max_defects:
                defects = defects[: self.max_defects]
            self._emit(stage, f"{report.defects_detected} défaut(s) retenu(s), {len(defects)} à traiter", 25)
            if not defects:
                report.message = "Aucun défaut retenu au-dessus du seuil de confiance."
                stage = report.stage_reached = PipelineStage.REPORT
                return report

            # --- BASELINE (US06) ---
            stage = report.stage_reached = workflow.next_stage(stage)
            if self.validate_patches:
                self._emit(stage, "Installation des dépendances et suite de tests d'origine", 30)
                with self._timed(report, stage):
                    try:
                        baseline = self.validator.compute_baseline(local_path)
                    except Exception as exc:  # K4.4 : mode dégradé (patchs AUDIT_ONLY) plutôt qu'arrêt
                        from core.schemas import TestRunResult
                        from validation.validation_agent import TestBaseline
                        baseline = TestBaseline(test_run=TestRunResult(), install_ok=False,
                                                sandbox_error=f"{type(exc).__name__}: {exc}")
                report.python_info = baseline.python_info or ""
                if baseline.sandbox_error:
                    report.errors.append(f"Sandbox : {baseline.sandbox_error}")
                else:
                    report.baseline_passed = baseline.test_run.passed
                    report.baseline_failed = baseline.test_run.failed + baseline.test_run.errors
            else:
                self._emit(stage, "Validation désactivée : les patchs ne seront pas prouvés", 30)

            # --- REPAIR : boucle bornée par défaut (US04 -> US07) ---
            stage = report.stage_reached = workflow.next_stage(stage)
            with self._timed(report, stage):
                for idx, candidate in enumerate(defects, start=1):
                    progress = 35 + int(60 * (idx - 1) / len(defects))
                    if self._time_left() <= 0:
                        report.outcomes.append(DefectOutcome(
                            defect=candidate, status=DefectStatus.SKIPPED,
                            reason=f"Budget global PIPELINE_TIMEOUT ({self.pipeline_timeout}s) épuisé.",
                        ))
                        continue
                    self._emit(stage, f"[{idx}/{len(defects)}] {candidate.id} {candidate.defect_type.value} "
                                      f"{candidate.file_path}:{candidate.line_start}", progress)
                    report.outcomes.append(
                        self._repair_defect(idx, candidate, local_path, baseline, repo_url, stage, progress)
                    )

            stage = report.stage_reached = workflow.next_stage(stage)   # REPORT
            return report

        except Exception as exc:  # K4.4 : défaillance bloquante -> rapport propre
            report.status = PipelineStatus.FAILED
            report.stage_reached = stage
            report.errors.append(f"{stage.value} : {type(exc).__name__}: {exc}")
            report.message = f"Pipeline interrompu à l'étape {stage.value}."
            if settings.DEBUG:
                report.errors.append(traceback.format_exc(limit=3))
            return report

        finally:
            if self.validator is not None and baseline is not None:
                self._safe(report, "nettoyage baseline", self.validator.release, baseline)
            if local_path and self.loader is not None:
                self._safe(report, "nettoyage clone", self.loader.cleanup, local_path)
            self._finalize(report, started)

    # ------------------------------------------------------------------
    # DETECTION
    # ------------------------------------------------------------------

    def _detect(self, local_path: str, profile) -> list[DefectCandidate]:
        from analyzer.defect_filter import is_test_file

        static = self.static_analyzer.analyze(local_path, language=profile.detected_language)

        # Fichiers de production, priorité à ceux signalés par le linter puis aux plus gros
        signals: dict[str, int] = {}
        for c in static:
            signals[c.file_path] = signals.get(c.file_path, 0) + 1
        root = Path(local_path)
        files = [f for f in profile.source_files
                 if not is_test_file(f) and (root / f).is_file() and (root / f).stat().st_size > 0]
        files.sort(key=lambda f: (-signals.get(f, 0), -(root / f).stat().st_size))
        if self.max_llm_files:
            files = files[: self.max_llm_files]

        llm: list[DefectCandidate] = []
        for rel in files:
            if self._time_left() <= 0:
                break
            code = (root / rel).read_text(encoding="utf-8", errors="ignore")
            try:
                llm.extend(self.detector.detect_in_code(
                    file_path=rel, code=code[:6000], language=profile.detected_language,
                    static_signals=[c for c in static if c.file_path == rel],
                ))
            except Exception as exc:   # un fichier qui échoue n'arrête pas la détection
                print(f"⚠️ Détection LLM impossible sur {rel} : {exc}")

        return self.defect_filter.filter_and_score(candidates=[], static_candidates=static, llm_candidates=llm)

    # ------------------------------------------------------------------
    # REPAIR — boucle de rétroaction bornée (K4.3)
    # ------------------------------------------------------------------

    def _repair_defect(self, idx: int, candidate: DefectCandidate, local_path: str, baseline,
                       repo_url: str, stage: PipelineStage, progress: int) -> DefectOutcome:
        outcome = DefectOutcome(defect=candidate, status=DefectStatus.FAILED)
        tried: list[tuple[RepairPatch, Optional[ValidationResult]]] = []
        environment_ok = baseline is not None and not baseline.sandbox_error and not baseline.environment_broken
        feedback = ""

        try:
            source = (Path(local_path) / candidate.file_path).read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            outcome.status, outcome.reason = DefectStatus.SKIPPED, f"Fichier illisible : {exc}"
            return outcome

        for iteration in range(1, self.max_iterations + 1):
            if self._time_left() <= 0:
                outcome.reason = f"Budget global épuisé après {iteration - 1} itération(s)."
                break
            t0 = time.time()
            attempt = RepairAttempt(iteration=iteration, outcome="")
            try:
                # ANALYZE (US04) — réanalyse avec le retour d'échec à partir de l'itération 2
                analysis: DefectAnalysis = self.analyzer.analyze(candidate, feedback=feedback)
                outcome.analysis = analysis

                # REPAIR (US05)
                patch = self.generator.generate(candidate=candidate, analysis=analysis,
                                                source_code=source, patch_index=idx, feedback=feedback)
                if patch is None:
                    attempt.retryable, attempt.feedback = workflow.feedback_no_patch()
                    attempt.outcome = "Aucun patch exploitable généré."
                else:
                    patch = patch.model_copy(update={"patch_id": f"PATCH-{idx:03d}.{iteration}"})
                    attempt.patch_id, attempt.model_used = patch.patch_id, patch.model_used

                    # REVIEW (US05)
                    review = self.reviewer.review(patch=patch, analysis=analysis, candidate=candidate)
                    attempt.review_status = review.status.value
                    if not workflow.review_ok(review):
                        attempt.retryable, attempt.feedback = workflow.feedback_review(patch, review)
                        attempt.outcome = f"Revue {review.status.value} : {review.summary}"
                    elif not self.validate_patches:
                        tried.append((patch, None))
                        attempt.outcome = "Revue APPROVED ; validation désactivée."
                    else:
                        # VALIDATE (US06)
                        self._emit(stage, f"   itération {iteration} : validation de {patch.patch_id}", progress)
                        validation = self.validator.validate(local_path, patch, baseline, iteration=iteration)
                        attempt.verdict = validation.verdict
                        tried.append((patch, validation))
                        if validation.verdict == ValidationVerdict.ACCEPTED:
                            attempt.outcome = validation.reason
                            outcome.status, outcome.final_patch, outcome.validation = (
                                DefectStatus.FIXED, patch, validation)
                            outcome.reason = f"Corrigé et prouvé à l'itération {iteration}."
                            # MEMORIZE (US07)
                            outcome.experience_id = self._memorize(candidate, analysis, patch, validation, repo_url)
                            attempt.duration_seconds = round(time.time() - t0, 2)
                            outcome.attempts.append(attempt)
                            return outcome
                        attempt.retryable, attempt.feedback = workflow.classify_validation(
                            validation, patch, environment_ok)
                        attempt.outcome = f"{validation.verdict.value} : {validation.reason}"

            except Exception as exc:  # K4.4 : un agent qui plante n'arrête pas le pipeline
                attempt.outcome = f"Erreur {type(exc).__name__} : {exc}"
                attempt.retryable = True
                attempt.feedback = ""

            attempt.duration_seconds = round(time.time() - t0, 2)
            outcome.attempts.append(attempt)
            feedback = attempt.feedback
            nxt = workflow.after_failure(iteration, self.max_iterations, attempt.retryable)
            if nxt == workflow.RepairStep.STOP:
                break
            self._emit(stage, f"   itération {iteration} échouée -> nouvel essai avec retour d'échec", progress)

        # Aucun patch prouvé : proposer le meilleur patch non prouvé en revue humaine
        patch, validation = workflow.best_unproven(tried)
        last = outcome.attempts[-1].outcome if outcome.attempts else ""
        if patch is not None:
            outcome.status, outcome.final_patch, outcome.validation = DefectStatus.AUDIT_ONLY, patch, validation
            outcome.reason = outcome.reason or f"Patch non prouvé, revue humaine nécessaire. {last}"
        else:
            outcome.status = DefectStatus.FAILED
            outcome.validation = tried[-1][1] if tried else None
            outcome.reason = outcome.reason or f"Échec après {len(outcome.attempts)} itération(s). {last}"
        return outcome

    def _memorize(self, candidate, analysis, patch, validation, repo_url) -> Optional[str]:
        if self.memory is None:
            return None
        try:
            experience, _ = self.memory.record(candidate, analysis, patch, validation, repo_url=repo_url)
            return experience.experience_id if experience else None
        except Exception as exc:
            print(f"⚠️ Mémorisation impossible : {exc}")
            return None

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------

    def _time_left(self) -> float:
        return self._deadline - time.time()

    def _emit(self, stage: PipelineStage, message: str, progress: int) -> None:
        try:
            self.on_event(stage.value, message, max(0, min(100, progress)))
        except Exception:
            pass   # un callback défaillant (UI) ne doit jamais casser le pipeline

    class _Timer:
        def __init__(self, report: PipelineReport, stage: PipelineStage):
            self.report, self.stage = report, stage

        def __enter__(self):
            self.t0 = time.time()

        def __exit__(self, *exc):
            key = self.stage.value
            self.report.stage_durations[key] = round(
                self.report.stage_durations.get(key, 0.0) + time.time() - self.t0, 2)
            return False

    def _timed(self, report: PipelineReport, stage: PipelineStage) -> "_Timer":
        return self._Timer(report, stage)

    @staticmethod
    def _safe(report: PipelineReport, label: str, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            report.errors.append(f"{label} : {exc}")

    def _finalize(self, report: PipelineReport, started: float) -> None:
        report.finished_at = datetime.now()
        report.duration_seconds = round(time.time() - started, 2)
        if report.status == PipelineStatus.COMPLETED and report.count(DefectStatus.SKIPPED):
            report.status = PipelineStatus.PARTIAL
            report.message = report.message or "Budget de temps épuisé : certains défauts n'ont pas été traités."
        if report.status in (PipelineStatus.COMPLETED, PipelineStatus.PARTIAL) and not report.message:
            report.message = (f"{report.count(DefectStatus.FIXED)} corrigé(s) et prouvé(s), "
                              f"{report.count(DefectStatus.AUDIT_ONLY)} à revoir, "
                              f"{report.count(DefectStatus.FAILED)} en échec.")
        if report.status != PipelineStatus.FAILED and report.stage_reached == PipelineStage.REPORT:
            report.stage_reached = PipelineStage.DONE
        self._emit(report.stage_reached, report.message, 100)
