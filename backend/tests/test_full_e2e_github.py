"""
backend/tests/test_full_e2e_github.py
Test complet bout-en-bout du pipeline actuel : US01 -> US02 -> US03 -> US04 -> US05 -> US06
Permet à l'utilisateur de choisir librement l'URL GitHub cible.

Usage :
  python tests/test_full_e2e_github.py
  python tests/test_full_e2e_github.py --url https://github.com/realpython/flask-by-example.git
  python tests/test_full_e2e_github.py --url <URL> --skip-validation   # sans US06 (Docker)
"""

import argparse
import sys
from pathlib import Path
from typing import Optional

# Ajouter backend/ au PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import PatchReviewStatus, PreflightStatus
from analyzer.repo_loader import RepoLoader
from analyzer.project_profiler import ProjectProfiler
from analyzer.static_analyzer import StaticAnalyzer
from analyzer.llm_detector import LLMDetector
from analyzer.defect_filter import DefectFilter, is_test_file
from rag.corpus_loader import CorpusLoader
from rag.retriever import StaticRAGRetriever
from repair.defect_analyzer import DefectAnalyzer
from repair.patch_generator import PatchGenerator
from repair.isolated_patcher import IsolatedPatcher
from repair.patch_reviewer import PatchReviewer
from validation.validation_agent import ValidationAgent
from rag.dynamic_memory import DynamicRepairMemory

SEP = "=" * 70
SUB = "-" * 70

SUGGESTED_REPOS = [
    ("Python",  "https://github.com/realpython/flask-by-example.git"),
    ("JS/Node", "https://github.com/expressjs/express.git"),
    ("Java",    "https://github.com/spring-projects/spring-petclinic.git"),
    ("Go",      "https://github.com/gin-gonic/gin.git"),
    ("Votre repo", "https://github.com/Khalilabada/syst-me-de-gestion-des-commandes-de-restaurant.git"),
]


def choose_github_url(cli_url: str | None) -> str:
    """Demande à l'utilisateur l'URL GitHub si non fournie en argument."""
    if cli_url:
        return cli_url.strip()

    print(f"\n{SEP}")
    print(" TEST COMPLET DU PIPELINE (US01 -> US02 -> US03 -> US04)")
    print(SEP)
    print(" Exemples de dépôts :")
    for idx, (lang, url) in enumerate(SUGGESTED_REPOS, start=1):
        print(f"   [{idx}] ({lang:<10}) {url}")
    print()

    choice = input(" Entrez votre URL GitHub (ou 1-5 pour un exemple) : ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(SUGGESTED_REPOS):
        return SUGGESTED_REPOS[int(choice) - 1][1]
    if not choice:
        print(" ⚠️ Aucune URL saisie, utilisation de l'exemple Python par défaut.")
        return SUGGESTED_REPOS[0][1]
    return choice


def run_full_pipeline(
    repo_url: str,
    max_llm_files: Optional[int] = 2,
    max_rca: Optional[int] = 5,
    max_patches: Optional[int] = 2,
    validate: bool = True,
) -> None:
    """Exécute US01 -> US02 -> US03 -> US04 -> US05 -> US06 sur un dépôt GitHub."""
    loader = RepoLoader(base_workspace_dir="workspace_temp")
    local_path = None
    isolated_repair_dir = None
    patcher = IsolatedPatcher(base_workspace_dir="workspace_temp")

    try:
        # =====================================================================
        # US01 — INGESTION & PROFILAGE DU DÉPÔT
        # =====================================================================
        print(f"\n{SEP}")
        print(" [US01] INGESTION & PROFILAGE DU DÉPÔT")
        print(SEP)
        print(f" 🌐 Clonage de : {repo_url}")

        local_path, commit_hash = loader.clone_repository(repo_url)
        print(f" ✅ Cloné dans : {local_path} (commit: {commit_hash[:8]})")

        profiler = ProjectProfiler()
        profile = profiler.build(repo_url=repo_url, local_path=local_path)

        print(f" 📋 Statut Preflight : {profile.preflight_status.value}")
        print(f" 💻 Langage détecté  : {profile.detected_language.upper()}")
        print(f" 🐳 Sandbox Docker   : {profile.docker_image}")
        print(f" 📦 Fichier build    : {profile.build_file or 'Aucun'}")
        print(f" 📁 Fichiers sources : {len(profile.source_files)}")
        print(f" 🧩 Dépendances      : {len(profile.dependencies)}")
        print(f" 🧪 Tests détectés   : {profile.test_profile.test_count} "
              f"(has_tests={profile.test_profile.has_tests})")

        if profile.preflight_status != PreflightStatus.ELIGIBLE:
            print(f"\n ❌ Dépôt REJETÉ par Preflight : {profile.preflight_message}")
            return

        # =====================================================================
        # US02 — BASE DE CONNAISSANCES & RAG STATIQUE
        # =====================================================================
        print(f"\n{SEP}")
        print(" [US02] CHARGEMENT RAG STATIQUE")
        print(SEP)
        corpus = CorpusLoader()
        kb_docs = corpus.get_by_language(profile.detected_language)
        retriever = StaticRAGRetriever()
        print(f" 📚 Fiches KB ({profile.detected_language} + universal) : {len(kb_docs)}")

        # =====================================================================
        # US03 — DÉTECTION DE DÉFAUTS (STATIQUE + LLM + FILTRE)
        # =====================================================================
        print(f"\n{SEP}")
        print(" [US03] DÉTECTION DE DÉFAUTS")
        print(SEP)

        # A3.2 — Analyse statique
        static_analyzer = StaticAnalyzer()
        static_candidates = static_analyzer.analyze(
            local_path, language=profile.detected_language
        )
        print(f" 🛠️  [A3.2] Analyseur statique : {len(static_candidates)} défaut(s)")

        # A3.3 — Détection LLM + RAG (tout le repo si max_llm_files is None)
        detector = LLMDetector(retriever=retriever)
        mode = f"Cloud ({detector.model})" if detector.use_cloud else f"Ollama ({detector.model})"
        # Fichiers de production uniquement (les tests jugent les patchs, on ne les répare pas).
        # Priorité aux fichiers déjà signalés par le linter, puis aux plus gros (plus de code à auditer).
        signal_count = {}
        for c in static_candidates:
            signal_count[c.file_path] = signal_count.get(c.file_path, 0) + 1
        prod_files = [f for f in profile.source_files if not is_test_file(f)
                      and (Path(local_path) / f).is_file() and (Path(local_path) / f).stat().st_size > 0]
        prod_files.sort(key=lambda f: (-signal_count.get(f, 0), -(Path(local_path) / f).stat().st_size))
        target_files = prod_files if max_llm_files is None else prod_files[:max_llm_files]
        scope_label = f"TOUS les {len(target_files)} fichier(s)" if max_llm_files is None else f"max {max_llm_files} fichier(s)"
        print(f" 🤖 [A3.3] Détection LLM ({mode}) sur {scope_label}...")

        llm_candidates = []
        for rel_file in target_files:
            file_abs = Path(local_path) / rel_file
            if not file_abs.is_file():
                continue
            code = file_abs.read_text(encoding="utf-8", errors="ignore")
            if not code.strip():
                continue
            file_signals = [c for c in static_candidates if c.file_path == rel_file]
            found = detector.detect_in_code(
                file_path=rel_file,
                code=code[:6000],  # Limite taille prompt
                language=profile.detected_language,
                static_signals=file_signals,
            )
            llm_candidates.extend(found)
        print(f" 🤖 [A3.3] Défauts LLM        : {len(llm_candidates)} défaut(s)")

        # A3.4 — Filtrage, déduplication & scoring
        defect_filter = DefectFilter(confidence_threshold=0.55)
        filtered_defects = defect_filter.filter_and_score(
            candidates=[],
            static_candidates=static_candidates,
            llm_candidates=llm_candidates,
        )
        print(f" 🎯 [A3.4] Après filtrage     : {len(filtered_defects)} défaut(s) retenu(s)")

        if not filtered_defects:
            print("\n 🎉 Aucun défaut retenu au-dessus du seuil. Pipeline terminé !")
            return

        defects_to_analyze = filtered_defects if max_rca is None else filtered_defects[:max_rca]
        print(f"\n {SUB}")
        print(" Top défauts détectés (avant RCA) :")
        for c in defects_to_analyze:
            print(f"   • {c.id} | {c.defect_type.value:<16} | conf={c.confidence:.0%} "
                  f"| src={c.detection_source.value:<6} | {c.file_path}:{c.line_start}")

        # =====================================================================
        # US04 — ANALYSE DE CAUSE RACINE, CLASSIFICATION & PRIORISATION
        # =====================================================================
        print(f"\n{SEP}")
        print(f" [US04] ANALYSE RCA, CLASSIFICATION & PRIORISATION ({len(defects_to_analyze)} défauts)")
        print(SEP)

        defect_analyzer = DefectAnalyzer(retriever=retriever)
        analyses = defect_analyzer.analyze_batch(defects_to_analyze)

        for a in analyses:
            print(f"\n {SUB}")
            print(f"  📌 {a.defect_id} | Priorité={a.priority}/10 | Sévérité={a.severity.value} "
                  f"| CWE={a.cwe_id or 'N/A'}")
            print(f"  🏷️  Taxonomie  : {a.taxonomy.value}")
            print(f"  🔧 Fonction   : {a.affected_function}")
            print(f"  🔍 Cause      : {a.root_cause}")
            print(f"  💥 Impact     : {a.impact}")
            print(f"  💡 Fix suggéré: {a.suggested_fix}")
            print(f"  ⚙️  Modèle/RAG : {a.model_used} | RAG={a.rag_context_used}")

        # =====================================================================
        # US05 — GÉNÉRATION DE PATCHS, APPLICATION ISOLÉE & REVUE AUTOMATIQUE
        # =====================================================================
        analyses_to_patch = analyses if max_patches is None else analyses[:max_patches]
        print(f"\n{SEP}")
        print(f" [US05] CORRECTION AUTOMATIQUE ({len(analyses_to_patch)} défauts)")
        print(SEP)

        candidate_by_id = {c.id: c for c in filtered_defects}
        repair_pairs = [
            (candidate_by_id[a.defect_id], a)
            for a in analyses_to_patch
            if a.defect_id in candidate_by_id
        ]

        patch_gen = PatchGenerator(retriever=retriever)
        reviewer = PatchReviewer()

        patches = patch_gen.generate_batch(repair_pairs, repo_path=local_path)
        print(f" 🛠️  [K2.2] Patchs générés  : {len(patches)}/{len(repair_pairs)}")

        applied_count = 0
        approved_count = 0
        approved_patches = []
        if patches:
            isolated_repair_dir = patcher.create_isolated_workspace(local_path)
            print(f" 🧪 [K2.3] Sandbox isolé   : {isolated_repair_dir}")

            for p in patches:
                c = candidate_by_id[p.defect_id]
                a = next(x for x in analyses if x.defect_id == p.defect_id)

                review = reviewer.review(patch=p, analysis=a, candidate=c)
                is_approved = review.status == PatchReviewStatus.APPROVED

                # Seuls les patchs APPROUVÉS par la revue K2.4 sont appliqués (CdC §8)
                if is_approved:
                    approved_count += 1
                    approved_patches.append(p)
                    app_res = patcher.apply_patch(isolated_repair_dir, p, write_repro_test=True)
                    if app_res.success:
                        applied_count += 1
                    applied_label = f"{app_res.success} ({app_res.message})"
                else:
                    applied_label = f"False (non appliqué : revue {review.status.value})"

                print(f"\n {SUB}")
                print(f"  🩹 {p.patch_id} -> {p.defect_id} ({p.file_path}) | Modèle: {p.model_used}")
                print(f"  🎯 Stratégie : {p.strategy.value} | Syntaxe valide={p.is_syntax_valid}")
                if p.experiences_used:
                    print(f"  🧠 Guidé par : {', '.join(p.experiences_used)} (RAG dynamique)")
                print(f"  🔍 Revue K2.4: {review.summary}")
                if review.issues_found:
                    for issue in review.issues_found:
                        print(f"     ⚠️ {issue}")
                print(f"  📂 Appliqué  : {applied_label}")
                if p.unified_diff:
                    diff_preview = "\n".join(p.unified_diff.splitlines()[:12])
                    print(f"  📄 Aperçu diff :\n{diff_preview}")

        # =====================================================================
        # US06 — VALIDATION PAR LES TESTS EN SANDBOX DOCKER
        # =====================================================================
        verdicts: dict[str, int] = {}
        memorized = 0
        if approved_patches and validate:
            print(f"\n{SEP}")
            print(f" [US06] VALIDATION EN SANDBOX ({len(approved_patches)} patch(s) approuvé(s))")
            print(SEP)
            validator = ValidationAgent(workspace_dir="workspace_temp")
            baseline = None
            try:
                print(" ⏳ [K3.2] Baseline : installation des dépendances + suite de tests d'origine...")
                baseline = validator.compute_baseline(local_path)
                print(f" 🐍 Python      : {baseline.python_info}")
                if baseline.sandbox_error:
                    print(f" ⚠️ {baseline.sandbox_error}")
                else:
                    b = baseline.test_run
                    print(f" 📦 Dépendances : {baseline.install_message}")
                    print(f" 🧪 Baseline    : {b.passed} réussi(s), {b.failed + b.errors} en échec, "
                          f"{b.skipped} ignoré(s) | mode={b.mode} | {b.duration_seconds}s")

                for p in approved_patches:
                    v = validator.validate(local_path, p, baseline)
                    verdicts[v.verdict.value] = verdicts.get(v.verdict.value, 0) + 1
                    icon = {"ACCEPTED": "✅", "REJECTED": "❌", "REGRESSION": "🔻"}.get(v.verdict.value, "🟡")
                    print(f"\n {SUB}")
                    print(f"  {icon} {p.patch_id} -> {v.verdict.value}  ({v.duration_seconds}s)")
                    print(f"  🧪 Repro avant/après : {'VERT' if v.repro_test_before else 'ROUGE'} -> "
                          f"{'VERT' if v.repro_test_after else 'ROUGE'}")
                    print(f"  📊 Tests : {v.tests_passed_before} -> {v.tests_passed_after} réussi(s)")
                    print(f"  💬 {v.reason}")
                    if v.regressed_tests:
                        print(f"  🔻 Régressions : {', '.join(v.regressed_tests[:5])}")
                    if v.flaky_tests:
                        print(f"  🎲 Tests instables (ignorés) : {', '.join(v.flaky_tests[:5])}")

                    # US07 (A4.2) : seule une correction certifiée devient une expérience
                    if patch_gen.memory is not None:
                        c = candidate_by_id[p.defect_id]
                        a = next(x for x in analyses if x.defect_id == p.defect_id)
                        exp, msg = patch_gen.memory.record(c, a, p, v, repo_url=repo_url)
                        if exp:
                            memorized += 1
                        print(f"  🧠 RAG dynamique : {msg}")
            finally:
                validator.release(baseline)
        elif approved_patches:
            print("\n ⏭️  [US06] Validation sautée (--skip-validation).")

        # =====================================================================
        # RÉCAPITULATIF FINAL
        # =====================================================================
        print(f"\n{SEP}")
        print(" ✅ PIPELINE COMPLET US01 -> US07 TERMINÉ")
        print(SEP)
        print(f"  Dépôt analysé    : {repo_url}")
        print(f"  Langage / Docker : {profile.detected_language} / {profile.docker_image}")
        print(f"  Défauts bruts    : {len(static_candidates)} (statique) + {len(llm_candidates)} (LLM)")
        print(f"  Défauts filtrés  : {len(filtered_defects)}")
        print(f"  Défauts analysés : {len(analyses)} (triés par priorité)")
        print(f"  Patchs générés   : {len(patches)} | Approuvés={approved_count} | Appliqués={applied_count}")
        if verdicts:
            print(f"  Validation US06  : " + " | ".join(f"{k}={n}" for k, n in sorted(verdicts.items())))
        if patch_gen is not None and patch_gen.memory is not None:
            used = sum(1 for p in patches if p.experiences_used)
            print(f"  RAG dynamique    : {used} patch(s) guidé(s) par une expérience | "
                  f"{memorized} nouvelle(s) mémorisée(s) | mémoire={patch_gen.memory.count()}")
        print(f"{SEP}\n")

    finally:
        if isolated_repair_dir:
            patcher.cleanup(isolated_repair_dir)
            print(f" 🧹 Environnement de réparation nettoyé : {isolated_repair_dir}")
        if local_path:
            loader.cleanup(local_path)
            print(f" 🧹 Dossier temporaire nettoyé : {local_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Test complet bout-en-bout US01 -> US06 sur une URL GitHub au choix"
    )
    parser.add_argument("--url", type=str, default=None, help="URL du dépôt GitHub")
    parser.add_argument("--all", action="store_true", help="Analyser 100%% du repo (tous fichiers, RCA, patchs)")
    parser.add_argument("--max-llm-files", type=int, default=2, help="Max fichiers envoyés au LLM (US03)")
    parser.add_argument("--max-rca", type=int, default=5, help="Max défauts analysés en RCA (US04)")
    parser.add_argument("--max-patches", type=int, default=2, help="Max patchs générés (US05)")
    parser.add_argument("--skip-validation", action="store_true", help="Ne pas lancer la validation Docker (US06)")
    args = parser.parse_args()

    target_url = choose_github_url(args.url)
    run_full_pipeline(
        repo_url=target_url,
        max_llm_files=None if args.all else args.max_llm_files,
        max_rca=None if args.all else args.max_rca,
        max_patches=None if args.all else args.max_patches,
        validate=not args.skip_validation,
    )