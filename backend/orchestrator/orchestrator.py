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
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from collections.abc import Callable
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
from orchestrator.evidence import forced_situation
import contextlib

# Callback de progression : (étape, message, pourcentage 0-100) — branché plus tard sur l'API /status
EventCallback = Callable[[str, str, int], None]


def _print_event(stage: str, message: str, progress: int) -> None:
    print(f"[{progress:>3}%] {stage:<10} {message}")


def split_code(code: str, max_chars: int, max_chunks: int = 0) -> list[tuple[int, str]]:
    """Découpe `code` en morceaux de <= max_chars, sur des frontières de lignes.
    Retourne [(décalage de lignes, morceau)] ; max_chunks > 0 borne le nombre de morceaux."""
    if len(code) <= max_chars:
        return [(0, code)]
    chunks, current, size, start = [], [], 0, 0
    for i, line in enumerate(code.splitlines(keepends=True)):
        if current and size + len(line) > max_chars:
            chunks.append((start, "".join(current)))
            current, size, start = [], 0, i
        current.append(line)
        size += len(line)
    if current:
        chunks.append((start, "".join(current)))
    return chunks[:max_chunks] if max_chunks > 0 else chunks


class _BaselineJob:
    """Baseline (dépendances + suite d'origine) calculée en arrière-plan pendant la détection LLM :
    les deux étapes sont indépendantes, on ne paie donc que la plus longue des deux."""

    def __init__(self, validator, repo_path: str):
        self.validator, self.repo_path = validator, repo_path
        self.baseline = None
        self.duration = 0.0
        self._abandoned = False
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._work, name="baseline", daemon=True)
        self.thread.start()

    def _work(self) -> None:
        t0 = time.time()
        try:
            baseline = self.validator.compute_baseline(self.repo_path)
        except Exception as exc:  # K4.4 : mode dégradé (patchs AUDIT_ONLY) plutôt qu'arrêt
            from core.schemas import TestRunResult
            from validation.validation_agent import TestBaseline
            baseline = TestBaseline(test_run=TestRunResult(), install_ok=False,
                                    sandbox_error=f"{type(exc).__name__}: {exc}")
        self.duration = time.time() - t0
        with self._lock:
            self.baseline = baseline
            abandoned = self._abandoned
        if abandoned:   # plus personne n'attend le résultat : on libère ses ressources
            with contextlib.suppress(Exception):
                self.validator.release(baseline)

    def wait(self):
        self.thread.join()
        return self.baseline

    def finish(self, report_errors: list) -> None:
        """Fin de run() : libère la baseline, ou la fait libérer par le thread s'il tourne encore."""
        with self._lock:
            if self.baseline is None:
                self._abandoned = True
                return
            baseline = self.baseline
        try:
            self.validator.release(baseline)
        except Exception as exc:
            report_errors.append(f"nettoyage baseline : {exc}")


class PipelineCancelled(Exception):
    """Annulation demandée pendant une étape longue."""


NOT_REPRODUCED = ("Défaut non reproduit : les tests écrits pour le montrer passent déjà sur le code d'origine. "
                  "Peut-être un faux défaut ; patch non prouvé, à vérifier avant de l'accepter.")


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
        max_iterations: int | None = None,
        max_defects: int | None = None,
        max_llm_files: int | None = None,
        pipeline_timeout: int | None = None,
        workspace_dir: str | None = None,
        on_event: EventCallback | None = None,
        select_defects: Callable | None = None,
        triager=None,
        symptom: str = "",
        modernize: bool = False,
        failing_tests: bool = False,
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
        self.symptom = symptom.strip()   # test qui échoue ou message d'erreur : le défaut est cherché à partir de lui
        self.modernize = modernize       # règles fixes sans IA, vérifiées par les tests du dépôt
        self.failing_tests = failing_tests   # chaque test du dépôt déjà en échec devient un symptôme
        self.judge_router = None         # relecture des corrections prouvées ; créé avec les vrais agents, injectable (tests)
        self.symptom_router = None       # IA qui le localise ; injectable (tests)
        self._given_test_file = ""       # où l'écrire : à côté du test d'origine (imports relatifs, conftest) ; "" = choix du générateur
        self._given_test = ""            # test du symptôme, vérifié ROUGE : imposé à chaque patch, jamais réécrit
        self.triager = triager   # vérification « vrai bug ? » ; créé à la demande pour une vraie exécution

        # Point de contrôle humain : select_defects(candidats, présélection) -> {id: indication} ou None
        # (None = tout garder). Appel bloquant ; le temps d'attente n'entame pas le budget.
        self.select_defects = select_defects
        self._hints: dict[str, str] = {}
        self._static_rules: dict[str, set[str]] = {}   # fichier -> règles Ruff signalées (recoupement du tri)
        self._static_ok = False
        self.testability: dict[str, int] = {}   # défaut -> nombre de fichiers de test liés (-1 = inconnu)
        self._deadline = 0.0
        self._cancelled = False
        self.strong_detector = None   # relecture par les modèles forts ; créé avec les vrais agents
        self._strong_read: int | None = None   # morceaux relus par un modèle fort ; None = agents injectés (tests)
        self._closed = False   # rapport rendu : une étape abandonnée ne doit plus rien afficher
        self._memory_lock = threading.Lock()
        self._units_total = 0
        self.localization_used = False
        self.localization_embedder = None   # None = embeddings locaux de ChromaDB ; injectable (tests)
        self.detection_coverage = ""
        self.detected: list[DefectCandidate] = []   # tous les défauts détectés, classés (évaluation §15)
        self._emit_lock = threading.Lock()
        self._last_progress = 0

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

        if self.detector is None:
            self._strong_read = 0
        real_run = self.detector is None   # tests : agents injectés, aucun appel LLM supplémentaire
        retriever = None
        if any(a is None for a in (self.detector, self.analyzer, self.generator)):
            retriever = StaticRAGRetriever()
        self.loader = self.loader or RepoLoader(base_workspace_dir=self.workspace_dir)
        self.profiler = self.profiler or ProjectProfiler()
        self.static_analyzer = self.static_analyzer or StaticAnalyzer()
        self.detector = self.detector or LLMDetector(retriever=retriever)
        if real_run and self.detector.use_cloud and settings.DETECT_STRONG_MODELS:
            from llm.llm_router import LLMRouter
            strong = LLMRouter(task="strong_detection")
            if strong.use_cloud:
                self.strong_detector = LLMDetector(retriever=retriever, router=strong)
        if real_run and self.judge_router is None:
            from llm.llm_router import LLMRouter
            self.judge_router = LLMRouter(task="patch")
        self.defect_filter = self.defect_filter or DefectFilter()
        self.analyzer = self.analyzer or DefectAnalyzer(retriever=retriever)
        self.generator = self.generator or PatchGenerator(retriever=retriever)
        self.reviewer = self.reviewer or PatchReviewer()
        if self.triager is None and real_run and settings.TRIAGE_ENABLED:
            from analyzer.defect_triage import DefectTriager
            self.triager = DefectTriager()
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
        self._last_progress = 0
        from llm.usage import get_tracker
        get_tracker().reset()   # l'usage LLM du rapport = celui de CETTE exécution (1 job à la fois par défaut)
        report = PipelineReport(
            run_id=uuid.uuid4().hex[:8],
            repo_url=repo_url,
            status=PipelineStatus.COMPLETED,
            stage_reached=PipelineStage.INGESTION,
            started_at=datetime.now(),
            max_iterations=self.max_iterations,
        )
        local_path: str | None = None
        baseline = None
        baseline_job: _BaselineJob | None = None
        self._hints = {}
        stage = PipelineStage.INGESTION

        try:
            self._ensure_agents()

            # --- INGESTION (US01) ---
            self._emit(stage, f"Clonage et profilage de {repo_url}", 2)
            self.loader.should_stop = lambda: self._cancelled   # une annulation interrompt aussi le clonage
            for agent in (self.detector, self.strong_detector, self.triager, self.analyzer, self.generator):
                if hasattr(getattr(agent, "router", None), "should_stop"):
                    agent.router.should_stop = lambda: self._cancelled   # plus de nouvel appel LLM après annulation
            with self._timed(report, stage):
                local_path, commit = self.loader.clone_repository(repo_url)
                profile = self.profiler.build(repo_url=repo_url, local_path=local_path)
            report.commit_hash, report.language = commit, profile.detected_language
            if profile.preflight_status != PreflightStatus.ELIGIBLE:
                report.status = PipelineStatus.REJECTED
                report.message = f"Dépôt refusé par le préflight : {profile.preflight_message}"
                self._emit(stage, report.message, 100)
                return report

            # Pré-diagnostic : prévient tout de suite des limites de ce dépôt (information, jamais bloquant)
            try:
                from analyzer.repo_diagnostic import diagnose_repo
                report.diagnostics = diagnose_repo(local_path)
            except Exception as exc:
                print(f"⚠️ Pré-diagnostic indisponible : {exc}")

            # La baseline démarre tout de suite, en parallèle de la détection (gain = durée de la plus courte)
            if self.validate_patches:
                baseline_job = _BaselineJob(self.validator, local_path)

            if self.modernize:
                return self._run_modernize(report, local_path, profile, baseline_job)
            if self.failing_tests:
                errors = list(report.errors)
                self._run_failing_tests(report, local_path, profile, baseline_job, repo_url)
                if report.outcomes or self._cancelled:
                    return report
                # Aucun test rouge réparable : les agents de détection prennent le relais (scénario du CdC §5)
                self.failing_tests, self._given_test, self._given_test_file = False, "", ""
                report.status, report.message, report.errors = PipelineStatus.COMPLETED, "", errors
                report.diagnostics.append("Aucune réparation à partir des tests du dépôt : recherche de défauts par les agents.")
                self._emit(PipelineStage.DETECTION, report.diagnostics[-1], 9)
            if self.symptom:
                return self._run_symptom(report, local_path, profile, baseline_job, repo_url)

            # --- DETECTION (US03) ---
            stage = report.stage_reached = workflow.next_stage(stage)
            self._emit(stage, "Analyse statique + détection LLM (baseline Docker en parallèle)", 10)
            for note in report.diagnostics:
                self._emit(stage, f"Diagnostic du dépôt : {note}", 10)
            with self._timed(report, stage):
                self.detection_coverage = ""
                defects = self._abandonable(self._detect, local_path, profile)
            if self.detection_coverage:
                report.diagnostics.append(self.detection_coverage)
                self._emit(stage, self.detection_coverage, 15)
            defects = self._abandonable(self._triage, local_path, defects, stage)
            if self.triager is not None:
                from analyzer.defect_triage import triage_class
                to_judge = [d for d in defects if triage_class(d) != "hygiene"]
                unjudged = sum(d.triage_verdict is None for d in to_judge)
                if unjudged:   # cas réel : Internet coupé pendant le tri, défauts choisis au hasard sans que le rapport le dise
                    report.diagnostics.append(f"Tri par l'IA : {unjudged} défaut(s) sur {len(to_judge)} sans avis (modèles "
                                              "injoignables, quota ou plafond) : leur choix pour la réparation est moins sûr.")
            defects = self._rank_by_testability(local_path, defects)
            report.defects_detected = len(defects)
            self.detected = list(defects)
            # Présélection : si le tri a tourné, seuls les bugs confirmés ou probables (palier 0-1) sont présélectionnés.
            # Bruit, hygiène et avertissements non confirmés restent listés (l'humain peut les cocher) mais ne coûtent
            # pas d'itérations de réparation.
            eligible = defects
            if self.triager is not None:
                from analyzer.defect_triage import triage_tier
                eligible = [d for d in defects if triage_tier(d) <= 1]
            limit = self.max_defects or len(eligible)
            if self.select_defects is not None:
                # Avec un humain dans la boucle : présélection courte (cas réel click : 17 défauts présélectionnés,
                # 25 min, 8 jamais traités). Par défaut 2 lots de réparations parallèles. L'humain peut en cocher d'autres.
                limit = min(limit, settings.PRESELECT_MAX or 2 * max(1, settings.REPAIR_WORKERS))
            preselected = eligible[:limit]
            if self.select_defects is not None and defects:
                defects = self._human_checkpoint(defects, preselected, stage)
            else:
                defects = preselected
            self._emit(stage, f"{report.defects_detected} défaut(s) retenu(s), {len(defects)} à traiter", 25)
            if not defects:
                report.message = ("Aucun défaut sélectionné pour la réparation." if report.defects_detected
                                  else "Aucun défaut retenu au-dessus du seuil de confiance.")
                stage = report.stage_reached = PipelineStage.REPORT
                return report

            # --- BASELINE (US06) ---
            stage = report.stage_reached = workflow.next_stage(stage)
            if self.validate_patches:
                self._emit(stage, "Baseline Docker : dépendances et suite de tests d'origine", 30)
                wait_started = time.time()
                baseline = self._abandonable(baseline_job.wait)
                # L'attente de la baseline (au-delà de la détection) ne consomme pas le budget de réparation
                self._deadline += time.time() - wait_started
                report.stage_durations[stage.value] = round(baseline_job.duration, 2)
                report.python_info = baseline.python_info or ""
                self._report_baseline_health(report, baseline, stage)
                if baseline.test_run.timed_out:
                    run = baseline.test_run
                    seen = (f", interrompue à {run.progress_percent} % : {run.passed} test(s) réussi(s), "
                            f"{run.failed + run.errors} échec(s) observé(s)") if run.progress_percent else ""
                    report.python_info += (f" | Suite d'origine trop longue (> {settings.BASELINE_TIMEOUT} s){seen}. "
                                           "Les correctifs sont validés sur les tests liés au module modifié.")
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
                report.outcomes.extend(self._repair_all(defects, local_path, baseline, repo_url, stage))
                self._check_together(report, local_path, baseline, stage)

            stage = report.stage_reached = workflow.next_stage(stage)   # REPORT
            return report

        except Exception as exc:  # K4.4 : défaillance bloquante -> rapport propre
            if self._cancelled:   # clonage interrompu à la demande : annulation, pas panne
                report.status, report.stage_reached = PipelineStatus.PARTIAL, stage
                return report
            report.status = PipelineStatus.FAILED
            report.stage_reached = stage
            report.errors.append(f"{stage.value} : {type(exc).__name__}: {exc}")
            report.message = f"Pipeline interrompu à l'étape {stage.value}."
            if settings.DEBUG:
                report.errors.append(traceback.format_exc(limit=3))
            return report

        finally:
            if baseline_job is not None:
                baseline_job.finish(report.errors)
            if local_path and self.loader is not None:
                self._safe(report, "nettoyage clone", self.loader.cleanup, local_path)
            self._finalize(report, started)

    def _run_modernize(self, report: PipelineReport, local_path: str, profile, baseline_job) -> PipelineReport:
        """Modernisation : règles Ruff sûres sur une copie, puis les tests d'origine doivent passer comme avant."""
        from analyzer import modernize as mo
        from repair.isolated_patcher import IsolatedPatcher
        stage = report.stage_reached = PipelineStage.DETECTION
        version, note = mo.target_version(local_path)
        report.diagnostics.append(note)
        if version is None:
            report.message = note
            return report
        self._emit(stage, "Recherche du code ancien (règles Ruff, sans IA)", 20)
        patcher = IsolatedPatcher(base_workspace_dir=self.workspace_dir)
        with self._timed(report, stage):
            copy = patcher.create_isolated_workspace(local_path)
            try:
                changes = mo.modernize(copy, profile.source_files, version)
            finally:
                patcher.cleanup(copy)
        report.defects_detected = len(changes)
        self.detected = [d for d, _ in changes]
        if not changes:
            report.message = "Aucun code ancien à moderniser avec des règles sûres."
            report.stage_reached = PipelineStage.REPORT
            return report

        stage = report.stage_reached = PipelineStage.BASELINE
        self._emit(stage, "Tests d'origine, avant modification", 40)
        baseline = self._abandonable(baseline_job.wait) if baseline_job else None
        kept, run, broken, tested = [p for _, p in changes], None, set(), False
        if baseline is not None:
            report.stage_durations[stage.value] = round(baseline_job.duration, 2)
            report.python_info = baseline.python_info or ""
            self._report_baseline_health(report, baseline, stage)
            before = baseline.test_run
            if baseline.sandbox_error:
                report.errors.append(f"Sandbox : {baseline.sandbox_error}")
            else:
                report.baseline_passed, report.baseline_failed = before.passed, before.failed + before.errors
                tested = before.passed > 0 and not before.timed_out
        stage = report.stage_reached = PipelineStage.REPAIR
        if tested:
            self._emit(stage, f"{len(changes)} fichier(s) modernisé(s) : les tests du dépôt sont relancés", 60)
            with self._timed(report, stage):
                kept, run, broken = self._abandonable(self.validator.keep_intact, local_path, kept, baseline, self._time_left)
        out_of_time = self._time_left() <= 0
        names = {p.defect_id for p in kept}
        for defect, patch in changes:
            ok = defect.id in names
            if not tested:
                reason = "Non testé : aucun test du dépôt ne passe, ou suite indisponible ou trop longue. Relisez chaque ligne."
            elif ok:
                reason = (f"Modernisé : les {baseline.test_run.passed} tests du dépôt qui passaient passent toujours. "
                          "Un code que ces tests n'exécutent pas n'est pas vérifié : relisez le diff.")
            else:
                reason = ("Écarté : temps épuisé avant la vérification." if out_of_time else
                          "Écarté : avec ce changement, un test du dépôt ne passe plus. Tests concernés dans cette analyse : "
                          + ", ".join(sorted(broken)[:3]))
            validation = None
            if tested and ok:
                validation = ValidationResult(
                    defect_id=defect.id, patch_id=patch.patch_id, verdict=ValidationVerdict.AUDIT_ONLY, regression_found=False,
                    repro_test_before=False, repro_test_after=False, tests_passed_before=baseline.test_run.passed,
                    tests_failed_before=report.baseline_failed or 0, tests_passed_after=run.passed,
                    tests_failed_after=run.failed + run.errors, duration_seconds=run.duration_seconds,
                    sandbox_mode=run.mode, sandbox_image=baseline.sandbox_image, reason=reason)
            report.outcomes.append(DefectOutcome(
                defect=defect, status=DefectStatus.AUDIT_ONLY if ok else DefectStatus.FAILED,
                final_patch=patch if ok else None, validation=validation, reason=reason))
        report.message = (f"Modernisation sans IA : {len(kept)} fichier(s) sur {len(changes)} "
                          + ("modernisé(s), tests du dépôt intacts." if tested else "modernisé(s), NON testé(s).")
                          + " Ce ne sont pas des bugs corrigés.")
        report.stage_reached = PipelineStage.REPORT
        return report

    def _run_symptom(self, report: PipelineReport, local_path: str, profile, baseline_job, repo_url: str) -> PipelineReport:
        """Départ par symptôme : ni lecture de tout le dépôt ni tri. Le test fourni sert de preuve."""
        baseline = self._symptom_baseline(report, baseline_job)
        self._repair_symptom(report, self.symptom, local_path, profile, baseline, repo_url)
        return report

    def _symptom_baseline(self, report: PipelineReport, baseline_job):
        stage = report.stage_reached = PipelineStage.BASELINE
        self._emit(stage, "Baseline Docker : dépendances et suite de tests d'origine", 10)
        baseline = self._abandonable(baseline_job.wait) if baseline_job else None
        if baseline is not None:
            report.python_info = baseline.python_info or ""
            self._report_baseline_health(report, baseline, stage)
            if baseline.sandbox_error:
                report.errors.append(f"Sandbox : {baseline.sandbox_error}")
            else:
                report.baseline_passed = baseline.test_run.passed
                report.baseline_failed = baseline.test_run.failed + baseline.test_run.errors
        return baseline

    def _run_failing_tests(self, report: PipelineReport, local_path: str, profile, baseline_job, repo_url: str) -> None:
        """Les tests du dépôt déjà en échec désignent les bugs : chacun est réparé comme un symptôme, sans lire tout le dépôt."""
        from analyzer import symptom as sy
        baseline = self._symptom_baseline(report, baseline_job)
        if baseline is None or baseline.environment_broken:
            return
        tests = sy.failing_tests(baseline.test_run.failed_tests, local_path)
        if not tests:
            report.diagnostics.append("Suite de tests trop longue : aucun test en échec identifié." if baseline.test_run.timed_out else
                                      "Aucun test du dépôt n'échoue." if baseline.has_tests else "Le dépôt n'a aucun test.")
            return
        limit = self.max_defects or len(tests)
        if len(tests) > limit:
            report.diagnostics.append(f"{len(tests) - limit} test(s) en échec non traité(s) : limite de {limit} atteinte.")
        proven: list[RepairPatch] = []
        for file, name in tests[:limit]:
            if self._time_left() <= 0:
                report.status = PipelineStatus.PARTIAL
                report.diagnostics.append(f"Temps épuisé avant {file}::{name}.")
                continue
            code = sy.only_failing((Path(local_path) / file).read_text(encoding="utf-8-sig", errors="ignore"), {name})
            self._given_test_file = f"{file.removesuffix('.py').rpartition('/')[0]}/test_repro_{name}.py".lstrip("/")
            if proven:
                run, _ = self._abandonable(self.validator.trace_symptom, local_path, code, baseline, self._given_test_file, proven)
                if run.all_passed:
                    report.diagnostics.append(f"{name} : déjà réparé par une correction précédente.")
                    continue
            part = report.model_copy(update={"outcomes": [], "message": ""})
            # Après le dernier numéro utilisé : une hypothèse écartée laisse un trou, et les décisions sont rangées par numéro
            last = int(report.outcomes[-1].defect.id.removeprefix("DEF-")) if report.outcomes else 0
            self._repair_symptom(part, code, local_path, profile, baseline, repo_url, first=last + 1)
            report.outcomes += part.outcomes
            report.defects_detected += len(part.outcomes)
            proven += [o.final_patch for o in part.outcomes if o.status == DefectStatus.FIXED]
            if part.message:   # aucune cause trouvée, environnement ou modèles indisponibles
                report.diagnostics.append(f"{name} : {part.message}")
        self.detected = [o.defect for o in report.outcomes]
        self._check_together(report, local_path, baseline, PipelineStage.REPAIR)
        report.diagnostics.append(f"{len(tests)} test(s) du dépôt en échec au départ. Un test peut lui-même être dépassé : "
                                  "vérifiez que c'est bien le code, et non le test, qu'il fallait changer.")
        report.stage_reached = PipelineStage.REPORT

    def _repair_symptom(self, report: PipelineReport, symptom: str, local_path: str, profile, baseline, repo_url: str, first: int = 1) -> PipelineReport:
        """Un symptôme : cause cherchée dans le code exécuté, puis réparation. Les défauts sont numérotés à partir de `first`."""
        from analyzer import symptom as sy
        from analyzer.defect_filter import is_test_file
        stage = report.stage_reached = PipelineStage.DETECTION
        # Le test est le juge : le « réparer » le rendrait vert sans corriger le bug
        files = [f for f in profile.source_files if f.endswith(".py") and not is_test_file(f)]
        test, text = sy.read_test(symptom, local_path), symptom
        if test and (baseline is None or baseline.sandbox_error):
            report.status, report.message = PipelineStatus.PARTIAL, "Le test fourni ne peut pas être exécuté : sandbox Docker indisponible."
            return report
        if test:
            self._emit(stage, "Exécution du test fourni sur le code d'origine", 30)
            where = (self._given_test_file,) if self._given_test_file else ()
            run, places = self._abandonable(self.validator.trace_symptom, local_path, test, baseline, *where)
            if run.all_passed:
                report.message = "Le test fourni PASSE déjà : il ne montre aucun défaut. Rien n'a été modifié."
                return report
            cause = sy.environment_cause(run.output or "", local_path) if self.failing_tests else ""
            if cause:
                report.message = f"échec dû à l'environnement ({cause}), pas forcément au code. Non traité."
                return report
            if not run.failed or run.timed_out:
                report.status = PipelineStatus.PARTIAL
                report.message = f"Le test fourni ne s'exécute pas (import, dépendance ou délai) :\n{(run.output or '')[-600:]}"
                return report
            failed = {t.split("::")[-1].split("[")[0] for t in run.failed_tests}
            self._given_test = sy.only_failing(test, failed)
            if run.passed:
                report.diagnostics.append(f"Fichier de test fourni : {run.passed} test(s) déjà réussi(s) mis de côté, {run.failed} en échec gardé(s).")
            text = f"Test qui échoue :\n{self._given_test[-3500:]}\n\nRésultat :\n{(run.output or '')[-2400:]}"
        else:
            places = sy.places_in_text(symptom, local_path, files)
        code = sy.sources(local_path, places, files)
        if not code:
            report.message = "Aucune fonction du dépôt n'est liée à ce symptôme : donnez un test qui échoue ou la trace complète de l'erreur."
            return report
        self._emit(stage, "Recherche de la cause dans les fonctions exécutées", 40)
        if self.symptom_router is None:
            from llm.llm_router import LLMRouter
            self.symptom_router = LLMRouter(task="patch")
        self.symptom_router.should_stop = lambda: self._cancelled
        with self._timed(report, stage):
            found = self._abandonable(sy.locate, self.symptom_router, text, code, files, local_path)
        self.detected = [c.model_copy(update={"id": f"DEF-{first + i:03d}"}) for i, c in enumerate(found)]
        report.defects_detected = len(self.detected)
        if not self.detected:
            report.status, report.message = PipelineStatus.PARTIAL, "L'IA n'a proposé aucune cause (modèles indisponibles ou quota épuisé)."
            return report

        stage = report.stage_reached = PipelineStage.REPAIR
        with self._timed(report, stage):
            # Hypothèses d'UN même défaut, l'une après l'autre : on s'arrête à la première correction prouvée
            for i, candidate in enumerate(self.detected, 1):
                if self._time_left() <= 0:
                    break
                self._emit(stage, f"Hypothèse {i}/{len(self.detected)} : {candidate.file_path}:{candidate.line_start}", 40 + 15 * i)
                outcome = self._abandonable(self._repair_defect, first + i - 1, candidate, local_path, baseline, repo_url, stage, 40 + 15 * i)
                if outcome.status == DefectStatus.FIXED:
                    if report.outcomes:
                        report.diagnostics.append(f"{len(report.outcomes)} hypothèse(s) écartée(s) avant la bonne.")
                    report.outcomes = [outcome]
                    break
                report.outcomes.append(outcome)
        report.stage_reached = PipelineStage.REPORT
        return report

    def _check_together(self, report: PipelineReport, local_path: str, baseline, stage: PipelineStage) -> None:
        """Chaque correction a été prouvée SEULE : on vérifie aussi qu'elles tiennent toutes ensemble."""
        patches = [o.final_patch for o in report.outcomes if o.status == DefectStatus.FIXED and o.final_patch]
        if len(patches) < 2 or self._time_left() <= 0 or not hasattr(self.validator, "validate_together"):
            return
        self._emit(stage, f"Vérification des {len(patches)} corrections appliquées ensemble", 96)
        try:
            problem = self.validator.validate_together(local_path, patches, baseline)
        except Exception as exc:
            problem = f"vérification impossible ({type(exc).__name__}: {exc})"
        note = (f"Corrections appliquées ENSEMBLE : {problem}. Acceptez-les une par une." if problem else
                f"Les {len(patches)} corrections prouvées ont aussi été testées ensemble : aucun conflit.")
        report.diagnostics.append(note)
        self._emit(stage, note, 97)

    def _triage(self, local_path: str, defects: list[DefectCandidate], stage: PipelineStage) -> list[DefectCandidate]:
        """Vérification « est-ce un vrai bug ? » : recoupement déterministe puis avis du LLM (aide : jamais bloquante)."""
        if defects and self._static_ok:
            from analyzer.defect_triage import crosscheck_undefined_names
            defects = crosscheck_undefined_names(local_path, defects, self._static_rules)
        if defects:
            from analyzer.defect_triage import crosscheck_class_members, crosscheck_properties
            defects = crosscheck_properties(local_path, crosscheck_class_members(local_path, defects))
        if self.triager is None or not defects or self._time_left() <= 0:
            return defects
        self._emit(stage, "Vérification des défauts : vrai bug ou bruit ?", 18)
        try:
            return self.triager.triage(local_path, defects)
        except Exception as exc:
            print(f"⚠️ Vérification des défauts indisponible : {exc}")
            return defects

    def _rank_by_testability(self, local_path: str, defects: list[DefectCandidate]) -> list[DefectCandidate]:
        """
        Ordre : bugs confirmés, bugs probables, avertissements à auditer, puis hygiène/bruit ; et, à palier égal, défauts COUVERTS PAR DES TESTS d'abord :
        ce sont ceux dont la correction peut être prouvée. L'ordre relatif du tri d'origine est conservé.
        """
        self.testability = {}
        try:
            from analyzer.defect_triage import triage_tier
            from validation.validation_agent import ValidationAgent
        except Exception:
            return defects
        per_file: dict[str, int] = {}
        for d in defects:
            if d.file_path not in per_file:
                try:
                    per_file[d.file_path] = len(ValidationAgent._related_tests(local_path, d.file_path))
                except Exception:
                    per_file[d.file_path] = -1
            self.testability[d.id] = per_file[d.file_path]
        return sorted(defects, key=lambda d: (triage_tier(d), self.testability[d.id] == 0))

    def _report_baseline_health(self, report: PipelineReport, baseline, stage: PipelineStage) -> None:
        """Dit tout de suite si les corrections pourront être prouvées, et liste les tests DÉJÀ en échec."""
        run = baseline.test_run
        if not baseline.sandbox_error and not run.timed_out:
            report.baseline_failures = list(run.failed_tests)[:20]
            if report.baseline_failures:
                self._emit(stage, f"{len(run.failed_tests)} test(s) déjà en échec avant toute modification", 32)
        if not baseline.sandbox_error and baseline.environment_broken:
            detail = (getattr(baseline, "install_message", "") or "la suite de tests ne s'exécute pas").strip()
            report.errors.append("Environnement de test non fonctionnel : les correctifs ne pourront pas être "
                                 f"prouvés (au mieux « À revoir »). Cause probable : {detail}")
            self._emit(stage, "Environnement de test non fonctionnel : preuve impossible pour ce dépôt", 32)

    def _human_checkpoint(self, defects: list[DefectCandidate], preselected: list[DefectCandidate],
                          stage: PipelineStage) -> list[DefectCandidate]:
        """Human-in-the-loop : l'humain choisit les défauts à réparer (et peut ajouter une indication).
        Une défaillance du point de contrôle ne bloque pas : on retombe sur la présélection automatique."""
        self._emit(stage, f"{len(defects)} défaut(s) détecté(s) : en attente de votre sélection", 20)
        t0 = time.time()
        try:
            chosen = self.select_defects(defects, [d.id for d in preselected])
        except Exception as exc:
            print(f"⚠️ Point de contrôle humain indisponible : {exc}")
            chosen = None
        self._deadline += time.time() - t0   # le temps de réflexion humain n'entame pas le budget
        if chosen is None:
            return preselected
        self._hints = {k: v.strip() for k, v in chosen.items() if isinstance(v, str) and v.strip()}
        return [d for d in defects if d.id in chosen]

    def _with_hint(self, candidate: DefectCandidate, feedback: str) -> str:
        hint = self._hints.get(candidate.id)
        if not hint:
            return feedback
        return f"Indication du relecteur humain (prioritaire) : {hint}\n{feedback}".strip()

    # ------------------------------------------------------------------
    # DETECTION
    # ------------------------------------------------------------------

    def _detect(self, local_path: str, profile) -> list[DefectCandidate]:
        from analyzer.defect_filter import is_example_file, is_test_file

        # L'historique Git se télécharge pendant l'analyse statique ; un chargeur de test peut ne pas le proposer
        from concurrent.futures import ThreadPoolExecutor, wait
        line_dates = getattr(self.loader, "line_dates", None)
        with ThreadPoolExecutor(max_workers=1) as history:
            dating = history.submit(line_dates, local_path, list(profile.source_files)) if line_dates else None
            static = self.static_analyzer.analyze(local_path, language=profile.detected_language)
            dates = dating.result() if dating else {}
        if settings.EXCLUDE_EXAMPLES:
            static = [c for c in static if not is_example_file(c.file_path)]
        # Recoupement du tri : règles Ruff par fichier (utile seulement si Ruff a réellement tourné)
        self._static_rules = {}
        for c in static:
            self._static_rules.setdefault(c.file_path, set()).add((c.linter_rule or "").upper())
        ruff_check = getattr(self.static_analyzer, "_ruff_command", None)
        self._static_ok = (profile.detected_language == "python" and callable(ruff_check)
                           and ruff_check() is not None)

        # Fichiers de production, priorité à ceux signalés par le linter puis aux plus gros
        signals: dict[str, int] = {}
        for c in static:
            signals[c.file_path] = signals.get(c.file_path, 0) + 1
        root = Path(local_path)
        files = [f for f in profile.source_files
                 if not is_test_file(f) and not (settings.EXCLUDE_EXAMPLES and is_example_file(f))
                 and (root / f).is_file() and (root / f).stat().st_size > 0]
        files.sort(key=lambda f: (-signals.get(f, 0), -(root / f).stat().st_size))
        skipped_files = max(0, len(files) - self.max_llm_files) if self.max_llm_files else 0
        if skipped_files:
            files = files[: self.max_llm_files]

        # Un gros fichier est découpé (au lieu d'être tronqué) : aucun défaut au-delà du début n'est ignoré
        import inspect
        from analyzer.defect_triage import file_context
        try:
            takes_context = "file_context" in inspect.signature(self.detector.detect_in_code).parameters
        except (TypeError, ValueError):
            takes_context = False
        # Python : morceaux alignés sur les fonctions ; ailleurs : par lignes. Le budget d'appels va aux morceaux
        # les plus RISQUÉS de tout le dépôt (motifs de bornes/None/comparaisons, et code modifié récemment),
        # pas aux premiers de chaque fichier : un bug ligne 4 000 d'un gros fichier n'est plus jamais ignoré d'office.
        from analyzer.code_units import reading_order, risk_score, split_units
        ranked: list[tuple[float, int, tuple[str, int, str, list, str]]] = []
        for rel in files:
            code = (root / rel).read_text(encoding="utf-8-sig", errors="ignore")
            file_signals = [c for c in static if c.file_path == rel]
            if profile.detected_language == "python" and rel.endswith(".py"):
                chunks = split_units(code, settings.LLM_DETECT_UNIT_CHARS)
            else:
                chunks = split_code(code, settings.LLM_CHUNK_CHARS)
            # Fichier découpé : chaque morceau reçoit les imports/noms définis ailleurs (évite les faux « non défini »)
            ctx = file_context(code) if takes_context and len(chunks) > 1 else ""
            per_file = []
            for offset, chunk in chunks:
                signals_in_chunk = [c for c in file_signals
                                    if offset < c.line_start <= offset + chunk.count("\n") + 1]
                priority = -risk_score(chunk)
                per_file.append((priority, len(ranked) + len(per_file), (rel, offset, chunk, signals_in_chunk, ctx)))
            per_file.sort(key=lambda x: x[0])
            if settings.LLM_MAX_CHUNKS_PER_FILE > 0:
                per_file = per_file[: settings.LLM_MAX_CHUNKS_PER_FILE]
            ranked += per_file
        ranked.sort(key=lambda x: x[0])
        if any(dates.values()):
            newest = [max(dates.get(rel, [])[offset:offset + chunk.count("\n") + 1], default=0)
                      for _, _, (rel, offset, chunk, _, _) in ranked]
            ranked = [ranked[i] for i in reading_order([-item[0] for item in ranked], newest)]
        self._units_total = len(ranked)
        self.localization_used = False
        if settings.LLM_MAX_DETECT_CALLS > 0 and len(ranked) > settings.LLM_MAX_DETECT_CALLS:
            if settings.DETECT_RAG_LOCALIZE:
                ranked = self._rag_rerank(ranked)
            print(f"   Détection LLM : {settings.LLM_MAX_DETECT_CALLS} morceaux les plus risqués sur {len(ranked)}")
            ranked = ranked[: settings.LLM_MAX_DETECT_CALLS]
        sources = getattr(self.detector, "sources", None)
        if sources is not None and hasattr(sources, "clear"):
            sources.clear()

        budget_end = time.time() + settings.DETECT_BUDGET if settings.DETECT_BUDGET > 0 else float("inf")
        unread: list[int] = []   # morceaux non demandés : budget de temps épuisé ou analyse annulée

        def detect_one(item, detector=self.detector, unread=unread) -> list[DefectCandidate]:
            _, position, (rel, offset, chunk, chunk_signals, ctx) = item
            if self._time_left() <= 0 or time.time() > budget_end:
                unread.append(position)
                return []
            try:
                extra = {"file_context": ctx} if ctx else {}
                found = detector.detect_in_code(
                    file_path=rel, code=chunk, language=profile.detected_language,
                    static_signals=chunk_signals, **extra,
                )
                return [c.model_copy(update={"line_start": c.line_start + offset,
                                             "line_end": c.line_end + offset}) if offset else c
                        for c in found]
            except Exception as exc:   # un morceau qui échoue n'arrête pas la détection
                print(f"⚠️ Détection LLM impossible sur {rel} : {exc}")
                return []

        # Les appels LLM sont dominés par la latence réseau : on les parallélise (borné pour les quotas gratuits)
        # Les morceaux les plus risqués partent d'abord : si le temps manque, ce sont les moins suspects qui restent
        workers = max(1, min(settings.LLM_DETECT_WORKERS, len(ranked) or 1))
        strong = self.strong_detector
        strong_end = time.monotonic() + settings.STRONG_BUDGET
        if hasattr(strong, "router"):
            strong.router.deadline = strong_end
        strong_pool = ThreadPoolExecutor(max_workers=8)
        # Trois refus et aucune réponse : quota du jour épuisé, inutile d'insister sur les autres morceaux
        rereads = [strong_pool.submit(lambda item: [] if set(strong.sources) - {"cache"} == {"aucune réponse"}
                                      and strong.sources["aucune réponse"] >= 3 else detect_one(item, strong, []), item)
                   for item in ranked] if strong else []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            answers = list(pool.map(detect_one, ranked))
        wait(rereads, timeout=max(0.0, strong_end - time.monotonic()))
        second = [f.result() if f.done() else [] for f in rereads]
        # Un appel abandonné finit seul : sa réponse ira dans le cache, pour l'analyse suivante
        strong_pool.shutdown(wait=False, cancel_futures=True)
        # Ordre du dépôt : résultats stables. Les doublons des deux lectures sont fusionnés par le filtre.
        in_repo_order = sorted([*zip(ranked, answers), *zip(ranked, second)], key=lambda pair: pair[0][1])
        llm = [c for _, found in in_repo_order for c in found]

        self.detection_coverage = self._coverage_note(len(ranked) - len(unread), self._units_total, sources,
                                                      self.localization_used, late=len(unread),
                                                      recent=any(dates.values()))
        if strong:
            replies = dict(strong.sources)   # copie : un appel abandonné peut encore y écrire
            read = sum(n for name, n in replies.items() if name != "aucune réponse")
            self._strong_read = None if self._strong_read is None else read
            self.detection_coverage += (f" Relecture par un modèle fort : {read} morceau(x), les plus risqués d'abord"
                                        f" ({', '.join(sorted(n for n in replies if n != 'aucune réponse')) or 'aucune réponse, quota sans doute épuisé'}).")
        self.detection_coverage = f"{self.detection_coverage} {getattr(self.static_analyzer, 'dependency_note', '')}".strip()
        if skipped_files:
            self.detection_coverage += (f" Attention : {skipped_files} fichier(s) NON lus par l'IA "
                                        f"(réglage MAX_LLM_FILES={self.max_llm_files} ; 0 = tous).")
        return self.defect_filter.filter_and_score(candidates=[], static_candidates=static, llm_candidates=llm)

    def _rag_rerank(self, ranked: list) -> list:
        """
        RAG de localisation : budget insuffisant pour tout lire, on combine (par les RANGS, méthode de Borda)
        le score de risque lexical et la similarité avec des motifs de bugs logiques. Échec (embeddings indisponibles) : ordre inchangé.
        """
        try:
            from rag.localizer import similarity_scores
            sem = similarity_scores([task[2] for _, _, task in ranked], embed=self.localization_embedder)
        except Exception as exc:
            print(f"⚠️ RAG de localisation indisponible ({type(exc).__name__}) : ordre par risque seul")
            return ranked
        def ranks(values: list[float]) -> list[int]:
            # Rang « de compétition » : des valeurs égales partagent le même rang (sinon l'ordre du fichier départage)
            return [sum(1 for w in values if w > v) for v in values]

        risk = ranks([-item[0] for item in ranked])      # item[0] = -risque
        similarity = ranks(sem)
        order = sorted(range(len(ranked)), key=lambda i: risk[i] + similarity[i])
        self.localization_used = True
        return [ranked[i] for i in order]

    @staticmethod
    def _coverage_note(asked: int, total: int, sources, localized: bool = False, late: int = 0,
                       recent: bool = False) -> str:
        """Une ligne honnête pour le rapport : combien de morceaux de code l'IA a lus, et QUI a répondu."""
        if not total:
            return ""
        silent = (sources or {}).get("aucune réponse", 0)
        note = f"Détection IA : {max(0, asked - silent)} morceau(x) de code lu(s) sur {total}"
        capped = total - asked - late
        if capped > 0:
            how = "risque + RAG de localisation" if localized else "risque + code récent" if recent else "risque"
            note += (f" (budget LLM_MAX_DETECT_CALLS atteint : choix par {how}, "
                     f"les {capped} jugés les moins suspects n'ont pas été lus)")
        if late:
            note += f". {late} non lu(s) faute de temps (DETECT_BUDGET={settings.DETECT_BUDGET} s)"
        if silent:
            note += f". {silent} sans réponse : modèles IA indisponibles ou quotas épuisés"
        if sources:
            parts = ", ".join(f"{name} {n}" for name, n in sorted(sources.items(), key=lambda kv: -kv[1])
                              if name != "aucune réponse")
            note += f". Réponses : {parts}" if parts else ""
        return note + "."

    # ------------------------------------------------------------------
    # REPAIR — boucle de rétroaction bornée (K4.3)
    # ------------------------------------------------------------------

    def _repair_all(self, defects: list[DefectCandidate], local_path: str, baseline,
                    repo_url: str, stage: PipelineStage) -> list[DefectOutcome]:
        """
        Répare les défauts, plusieurs à la fois (REPAIR_WORKERS). Sans risque : le dépôt cloné n'est jamais modifié,
        chaque test et chaque patch est validé dans sa PROPRE copie isolée, exactement comme en séquentiel.
        Le temps est dominé par l'attente (LLM, Docker) : 3 défauts en parallèle vont ~3x plus vite.
        Les résultats gardent l'ordre de priorité des défauts.
        """
        total = len(defects)

        def one(item: tuple[int, DefectCandidate]) -> DefectOutcome:
            idx, candidate = item
            progress = 35 + int(60 * (idx - 1) / total)
            if self._time_left() <= 0:
                return DefectOutcome(
                    defect=candidate, status=DefectStatus.SKIPPED,
                    reason=("Analyse annulée." if self._cancelled
                            else f"Budget global PIPELINE_TIMEOUT ({self.pipeline_timeout}s) épuisé."),
                )
            self._emit(stage, f"[{idx}/{total}] {candidate.id} {candidate.defect_type.value} "
                              f"{candidate.file_path}:{candidate.line_start}", progress)
            try:
                return self._repair_defect(idx, candidate, local_path, baseline, repo_url, stage, progress)
            except Exception as exc:   # K4.4 : un défaut qui plante ne fait pas perdre les autres
                return DefectOutcome(defect=candidate, status=DefectStatus.FAILED,
                                     reason=f"Erreur {type(exc).__name__} : {exc}")

        items = list(enumerate(defects, start=1))
        workers = max(1, min(settings.REPAIR_WORKERS, total or 1))
        if workers > 1:
            self._emit(stage, f"Réparation de {total} défaut(s), {workers} à la fois", 35)
        from concurrent.futures import ThreadPoolExecutor, wait
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="repair")
        futures = [pool.submit(one, item) for item in items]   # ordre de priorité conservé
        while wait(futures, timeout=0.2).not_done and not self._cancelled:
            pass
        pool.shutdown(wait=False, cancel_futures=True)
        # Annulation : les réparations déjà finies sont gardées, celles en cours sont abandonnées
        return [f.result() if f.done() and not f.cancelled() else
                DefectOutcome(defect=d, status=DefectStatus.SKIPPED, reason="Analyse annulée.")
                for f, d in zip(futures, defects)]

    def _repair_defect(self, idx: int, candidate: DefectCandidate, local_path: str, baseline,
                       repo_url: str, stage: PipelineStage, progress: int) -> DefectOutcome:
        outcome = DefectOutcome(defect=candidate, status=DefectStatus.FAILED)
        tried: list[tuple[RepairPatch, ValidationResult | None]] = []
        rejected: list[tuple[RepairPatch, str]] = []   # corrections refusées (revue ou tests) -> mémoire négative
        environment_ok = baseline is not None and not baseline.sandbox_error and not baseline.environment_broken
        feedback = self._with_hint(candidate, "")
        if self.generator is not None and getattr(self.generator, "repo_root", "absent") is None:
            self.generator.repo_root = local_path   # même dépôt pour tous les défauts : appels et tests existants

        try:
            source = (Path(local_path) / candidate.file_path).read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            outcome.status, outcome.reason = DefectStatus.SKIPPED, f"Fichier illisible : {exc}"
            return outcome

        from repair.patch_guards import is_dependency, is_tool_only
        started, style = time.time(), is_tool_only(candidate)
        # Mise en forme : aucun comportement à tester, Ruff répond toujours pareil -> ni test rouge ni 2e essai
        if self._given_test:
            fixed_test, pre_analysis, red_output = self._given_test, None, candidate.evidence
        else:
            fixed_test, pre_analysis, red_output = ("", None, "") if style else self._prepare_red_test(
                candidate, source, local_path, baseline, stage, progress)

        # Doute choisi automatiquement : un seul essai. Mesuré sur 28 doutes réparés : 1 seul corrigé
        doubtful = candidate.triage_verdict == "UNSURE" and self.select_defects is None
        max_iterations = 1 if style or doubtful else self.max_iterations
        for iteration in range(1, max_iterations + 1):
            if iteration > 1 and 0 < settings.REPAIR_DEFECT_BUDGET < time.time() - started:
                break   # l'issue des essais précédents reste la bonne explication
            if self._time_left() <= 0:
                outcome.reason = f"Budget global épuisé après {iteration - 1} itération(s)."
                break
            t0 = time.time()
            attempt = RepairAttempt(iteration=iteration, outcome="")
            try:
                # ANALYZE (US04) — réanalyse avec le retour d'échec à partir de l'itération 2
                analysis: DefectAnalysis = (pre_analysis if iteration == 1 and pre_analysis is not None
                                            else self.analyzer.analyze(candidate, feedback=feedback))
                outcome.analysis = analysis

                # REPAIR (US05)
                extra = {} if fixed_test is None else {"fixed_test": fixed_test}
                patch = self.generator.generate(candidate=candidate, analysis=analysis,
                                                source_code=source, patch_index=idx, feedback=feedback, **extra)
                if patch is None:
                    attempt.retryable, attempt.feedback = workflow.feedback_no_patch()
                    attempt.outcome = ("Aucune version corrigée utilisable : à traiter à la main." if is_dependency(candidate)
                                       else "Mise en forme que Ruff ne sait pas corriger seul : à faire à la main (aucun appel IA)."
                                       if style else "Aucun patch exploitable généré.")
                else:
                    patch = patch.model_copy(update={"patch_id": f"PATCH-{idx:03d}.{iteration}"})
                    if self._given_test_file:
                        patch = patch.model_copy(update={"repro_test_file": self._given_test_file})
                    attempt.patch_id, attempt.model_used = patch.patch_id, patch.model_used

                    # REVIEW (US05)
                    review = self.reviewer.review(patch=patch, analysis=analysis, candidate=candidate)
                    attempt.review_status = review.status.value
                    if not workflow.review_ok(review):
                        attempt.retryable, attempt.feedback = workflow.feedback_review(patch, review)
                        attempt.outcome = f"Revue {review.status.value} : {review.summary}"
                        rejected.append((patch, attempt.feedback.split("Patch précédent")[0].strip() or attempt.outcome))
                    elif not self.validate_patches:
                        tried.append((patch, None))
                        attempt.outcome = "Revue APPROVED ; validation désactivée."
                    else:
                        # VALIDATE (US06)
                        self._emit(stage, f"   itération {iteration} : validation de {patch.patch_id}", progress)
                        validation = self.validator.validate(local_path, patch, baseline, iteration=iteration)
                        forced = (forced_situation(patch.repro_test_code, patch.search_block, patch.replace_block)
                                  if validation.verdict == ValidationVerdict.ACCEPTED and not self._given_test else "")
                        if forced:   # ni « prouvé » ni mémorisé : la situation testée n'existe peut-être jamais
                            validation = validation.model_copy(update={"verdict": ValidationVerdict.AUDIT_ONLY, "reason": (
                                f"Protection, pas un bug prouvé : le test passe de rouge à vert, mais il {forced}. "
                                "Un utilisateur peut-il vraiment rencontrer ce cas ?")})
                        refused = ""
                        if validation.verdict == ValidationVerdict.ACCEPTED and self.judge_router and not self._given_test:
                            from repair.patch_judge import refusal
                            self.judge_router.should_stop = lambda: self._cancelled
                            refused = refusal(self.judge_router, candidate, patch, source)
                        if refused:
                            validation = validation.model_copy(update={"verdict": ValidationVerdict.AUDIT_ONLY, "reason": (
                                f"Test rouge puis vert, mais la relecture par une autre IA refuse le patch : {refused}")})
                        attempt.verdict = validation.verdict
                        tried.append((patch, validation))
                        if validation.verdict == ValidationVerdict.ACCEPTED:
                            attempt.outcome = validation.reason
                            outcome.status, outcome.final_patch, outcome.validation = (
                                DefectStatus.FIXED, patch, validation)
                            outcome.reason = f"Corrigé et prouvé à l'itération {iteration}."
                            # MEMORIZE (US07)
                            outcome.experience_id = self._memorize(candidate, analysis, patch, validation, repo_url)
                            self._memorize_rejections(candidate, analysis, rejected, repo_url)
                            attempt.duration_seconds = round(time.time() - t0, 2)
                            outcome.attempts.append(attempt)
                            return outcome
                        attempt.retryable, attempt.feedback = workflow.classify_validation(
                            validation, patch, environment_ok,
                            install_ok=getattr(baseline, "install_ok", True))
                        if forced:   # test imposé : une version réaliste a déjà été demandée avant le patch
                            attempt.retryable, attempt.feedback = fixed_test is None, self._ask_public_api(forced)
                        if refused:
                            attempt.retryable = True
                            attempt.feedback = (f"Un relecteur refuse ce patch : {refused}\nCorrige le défaut sans casser ce comportement.\n"
                                                f"Patch refusé :\n{patch.replace_block}")
                        attempt.outcome = f"{validation.verdict.value} : {validation.reason}"
                        new_test = ""
                        others = [v for p, v in tried[:-1] if p.replace_block != patch.replace_block]
                        unexpected = workflow.unexpected_exception(fixed_test or "", patch, validation)
                        if fixed_test and not self._given_test and iteration < max_iterations and (
                                unexpected or workflow.test_at_fault(red_output, validation, others)):
                            # Le nouveau test est lui aussi vérifié ROUGE sur le code d'origine : la preuve reste entière
                            new_test, _, new_red = self._prepare_red_test(
                                candidate, source, local_path, baseline, stage, progress, analysis=analysis,
                                feedback=(f"Le correctif refuse le cas avec {unexpected}, une exception que le projet utilise ; ton test en attend "
                                          f"une autre. Si ce refus est le bon comportement, attends {unexpected}.\nTest refusé :\n{fixed_test}\n"
                                          if unexpected else
                                          "Ton test est défectueux : après une correction, il échoue comme avant ou sur une AUTRE erreur. "
                                          f"Il n'atteint sans doute pas la ligne {candidate.line_start}. Suis le chemin d'un utilisateur, "
                                          "par les fonctions publiques, jusqu'à cette ligne, avec des objets complets.\n"
                                          f"Trace :\n{(validation.error_output or '')[-1200:]}\nTest refusé :\n{fixed_test}\n"))
                        if new_test and new_test != fixed_test:
                            fixed_test, red_output = new_test, new_red
                            attempt.outcome += " Test de reproduction défectueux, réécrit."
                            # Refusés par un test défectueux : ces patchs ne sont pas des exemples de mauvaise correction
                            rejected = [(p, why) for p, why in rejected if not why.startswith(ValidationVerdict.REJECTED.value)]
                            attempt.feedback = workflow.feedback_test_rewritten(patch)
                        elif validation.verdict in (ValidationVerdict.REJECTED, ValidationVerdict.REGRESSION):
                            rejected.append((patch, attempt.outcome))
                            if fixed_test and forced_situation(fixed_test):   # au mieux une « protection » : pas de 2e essai payant
                                attempt.retryable = False
                                outcome.reason = (f"Défaut douteux : le seul test trouvé {forced_situation(fixed_test)}, "
                                                  f"et le correctif est refusé. {attempt.outcome}")

            except Exception as exc:  # K4.4 : un agent qui plante n'arrête pas le pipeline
                attempt.outcome = f"Erreur {type(exc).__name__} : {exc}"
                attempt.retryable = True
                attempt.feedback = ""

            attempt.duration_seconds = round(time.time() - t0, 2)
            outcome.attempts.append(attempt)
            feedback = self._with_hint(candidate, attempt.feedback)
            nxt = workflow.after_failure(iteration, max_iterations, attempt.retryable)
            if nxt == workflow.RepairStep.STOP:
                break
            self._emit(stage, f"   itération {iteration} échouée -> nouvel essai avec retour d'échec", progress)

        self._memorize_rejections(candidate, outcome.analysis, rejected, repo_url)

        # Aucun patch prouvé : proposer le meilleur patch non prouvé en revue humaine
        patch, validation = workflow.best_unproven(tried)
        last = outcome.attempts[-1].outcome if outcome.attempts else ""
        if patch is not None:
            outcome.status, outcome.final_patch, outcome.validation = DefectStatus.AUDIT_ONLY, patch, validation
            if red_output == NOT_REPRODUCED:
                outcome.reason = outcome.reason or NOT_REPRODUCED
            outcome.reason = outcome.reason or f"Patch non prouvé, revue humaine nécessaire. {last}"
        else:
            outcome.status = DefectStatus.FAILED
            outcome.validation = tried[-1][1] if tried else None
            outcome.reason = (outcome.reason or workflow.intended_behaviour([v for _, v in tried])
                              or f"Échec après {len(outcome.attempts)} itération(s). {last}")
        return outcome

    def _prepare_red_test(self, candidate: DefectCandidate, source: str, local_path: str, baseline,
                          stage: PipelineStage, progress: int, analysis: DefectAnalysis | None = None,
                          feedback: str = "") -> tuple[str | None, DefectAnalysis | None, str]:
        """
        TDD d'abord : obtient un test de reproduction VÉRIFIÉ ROUGE sur le code d'origine avant de
        générer le patch. Retourne le test (imposé au patch), "" (défaut non testable : pas de test),
        ou None (fonction désactivée ou indisponible : le LLM écrit lui-même le test, comportement d'avant).
        Retourne aussi l'analyse déjà calculée (réutilisée à l'itération 1) et la trace du test rouge.
        """
        if not (settings.TDD_FIRST and self.validate_patches and baseline is not None
                and candidate.language.lower() == "python"
                and hasattr(self.generator, "generate_repro_test")
                and hasattr(self.validator, "check_repro_red")
                and not getattr(baseline, "sandbox_error", None)
                and not getattr(baseline, "environment_broken", False)):   # inutile de payer des appels LLM si rien ne peut tourner
            return None, None, ""
        not_reproduced = False
        spare = None   # test rouge mais forcé : gardé si l'IA n'en trouve pas de réaliste
        for attempt in range(1, max(1, settings.TDD_MAX_TEST_TRIES) + 1):
            if self._time_left() <= 0:
                return spare or (None, analysis, "")
            try:
                if analysis is None:
                    analysis = self.analyzer.analyze(candidate, feedback=self._with_hint(candidate, ""))
                made = self.generator.generate_repro_test(candidate, analysis, source, feedback=feedback)
                if made is None and spare:
                    return spare
                if made is None and attempt == 1 and settings.TDD_MAX_TEST_TRIES > 1:
                    # Réponse vide, illisible ou quota : une seule réponse ne suffit pas pour déclarer un défaut non testable
                    feedback = ("Ta réponse précédente ne contenait aucun test exploitable. Écris un test simple si le défaut a "
                                "un effet observable (exception, valeur fausse) ; sinon confirme avec une chaîne vide.")
                    continue
                if made is None:
                    self._emit(stage, f"   {candidate.id} : défaut non testable, patch proposé sans preuve", progress)
                    return "", analysis, ""
                code, path = made
                status, detail = self.validator.check_repro_red(local_path, code, path, baseline, defect=candidate)
            except Exception as exc:   # K4.4 : une défaillance ici ne bloque pas la réparation
                print(f"⚠️ Test d'abord indisponible pour {candidate.id} : {exc}")
                return spare or (None, analysis, "")
            forced = forced_situation(code) if status == "RED" else ""
            if forced and spare is None and attempt < settings.TDD_MAX_TEST_TRIES:
                spare = code, analysis, detail
                feedback = f"{self._ask_public_api(forced)}\nTest refusé :\n{code}\n"
                continue
            if spare and (status != "RED" or forced):
                return spare
            if status == "RED":
                self._emit(stage, f"   {candidate.id} : test de reproduction vérifié ROUGE", progress)
                return code, analysis, detail
            # Un test à l'envers (pytest.raises) ou un nom absent confirmé par Ruff : pas un indice de faux défaut
            not_reproduced = (status == "GREEN" and "pytest.raises" not in code
                              and (candidate.linter_rule or "").upper() not in {"F821", "F822", "F823"})
            if status == "SKIPPED":
                return None, analysis, ""
            feedback = (f"Ton test (essai {attempt}) est inutilisable ({status}) : {detail}\n"
                        f"Test refusé :\n{code}\n"
                        "Exécute le vrai module testé, ne le remplace jamais dans sys.modules ; vérifie un comportement observable.")
        self._emit(stage, f"   {candidate.id} : aucun test rouge valide, patch proposé sans preuve", progress)
        return "", analysis, NOT_REPRODUCED if not_reproduced else ""

    @staticmethod
    def _ask_public_api(forced: str) -> str:
        return (f"Ton test {forced} : il fabrique une situation que le programme ne produit peut-être jamais. Provoque le défaut "
                "comme un utilisateur, par les fonctions publiques du module, sans modifier d'attribut ni appeler de nom en « _ ». "
                "Si c'est impossible, renvoie une chaîne vide.")

    def _memorize_rejections(self, candidate, analysis, rejected, repo_url) -> None:
        """CdC §7.2 : les corrections rejetées sont mémorisées comme telles (jamais comme corrections validées)."""
        if not rejected or self.memory is None or not hasattr(self.memory, "record_rejection"):
            return
        for patch, reason in rejected:
            try:
                with self._memory_lock:
                    self.memory.record_rejection(candidate, analysis, patch, reason, repo_url=repo_url)
            except Exception as exc:
                print(f"⚠️ Mémorisation du rejet impossible : {exc}")

    def _memorize(self, candidate, analysis, patch, validation, repo_url) -> str | None:
        if self.memory is None:
            return None
        try:
            with self._memory_lock:   # réparations parallèles : une seule écriture à la fois dans ChromaDB
                experience, _ = self.memory.record(candidate, analysis, patch, validation, repo_url=repo_url)
            return experience.experience_id if experience else None
        except Exception as exc:
            print(f"⚠️ Mémorisation impossible : {exc}")
            return None

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------

    def cancel(self) -> None:
        """Demande l'arrêt : l'étape en cours est abandonnée, les suivantes ignorées, le rapport partiel reste produit."""
        self._cancelled = True

    def _abandonable(self, fn, *args):
        """Exécute une étape longue sans rester bloqué dessus : l'annulation rend la main en moins d'une seconde.
        shortcut: un appel LLM ou Docker déjà parti finit seul en arrière-plan, le tuer si cela gêne l'analyse suivante."""
        box: dict = {}

        def work() -> None:
            try:
                box["result"] = fn(*args)
            except BaseException as exc:
                box["error"] = exc

        thread = threading.Thread(target=work, name="etape", daemon=True)
        thread.start()
        while thread.is_alive():
            if self._cancelled:
                raise PipelineCancelled
            thread.join(0.2)
        if "error" in box:
            raise box["error"]
        return box["result"]

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _time_left(self) -> float:
        return 0.0 if self._cancelled else self._deadline - time.time()

    def _emit(self, stage: PipelineStage, message: str, progress: int) -> None:
        if self._closed:
            return
        try:
            with self._emit_lock:   # réparations parallèles : la progression affichée ne recule jamais
                self._last_progress = max(self._last_progress, max(0, min(100, progress)))
                self.on_event(stage.value, message, self._last_progress)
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
        try:
            from llm.usage import get_tracker
            report.llm_usage = {**get_tracker().breakdown(), "by_tier": get_tracker().summary()}
        except Exception:   # la mesure ne doit jamais casser le rapport
            pass
        if self._cancelled and report.status in (PipelineStatus.COMPLETED, PipelineStatus.PARTIAL):
            report.status = PipelineStatus.PARTIAL
            report.message = "Analyse annulée par l'utilisateur : résultats partiels."
        elif report.status == PipelineStatus.COMPLETED and report.count(DefectStatus.SKIPPED):
            report.status = PipelineStatus.PARTIAL
            report.message = report.message or "Budget de temps épuisé : certains défauts n'ont pas été traités."
        if report.status in (PipelineStatus.COMPLETED, PipelineStatus.PARTIAL) and not report.message:
            from orchestrator.evidence import tool_checked
            checked = sum(tool_checked(o) for o in report.outcomes)
            note = f" (dont {checked} contrôlé(s) par outil, tests du dépôt intacts)" if checked else ""
            guards = sum(o.status == DefectStatus.AUDIT_ONLY and o.validation is not None
                         and o.validation.reason.startswith("Protection") for o in report.outcomes)
            note += f" (dont {guards} protection(s) : test rouge puis vert, mais situation forcée par le test)" if guards else ""
            report.message = (f"{report.count(DefectStatus.FIXED)} corrigé(s) et prouvé(s), "
                              f"{report.count(DefectStatus.AUDIT_ONLY)} à revoir{note}, "
                              f"{report.count(DefectStatus.FAILED)} en échec.")
        if self._strong_read is not None and self._strong_read < self._units_total and report.status != PipelineStatus.FAILED:
            report.message += (f" Analyse partielle : {self._strong_read} morceau(x) de code sur {self._units_total} relu(s) par un "
                               "modèle fort (quota, service saturé ou clé absente), de vrais bugs ont pu être manqués.")
        if report.status != PipelineStatus.FAILED and report.stage_reached == PipelineStage.REPORT:
            report.stage_reached = PipelineStage.DONE
        self._emit(report.stage_reached, report.message, 100)
        self._closed = True
