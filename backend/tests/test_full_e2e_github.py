"""
backend/tests/test_full_e2e_github.py
Test complet bout-en-bout du pipeline actuel : US01 -> US02 -> US03 -> US04
Permet à l'utilisateur de choisir librement l'URL GitHub cible.

Usage :
  python tests/test_full_e2e_github.py
  python tests/test_full_e2e_github.py --url https://github.com/realpython/flask-by-example.git
"""

import argparse
import sys
from pathlib import Path

# Ajouter backend/ au PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import PreflightStatus
from analyzer.repo_loader import RepoLoader
from analyzer.project_profiler import ProjectProfiler
from analyzer.static_analyzer import StaticAnalyzer
from analyzer.llm_detector import LLMDetector
from analyzer.defect_filter import DefectFilter
from rag.corpus_loader import CorpusLoader
from rag.retriever import StaticRAGRetriever
from repair.defect_analyzer import DefectAnalyzer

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


def run_full_pipeline(repo_url: str, max_llm_files: int = 2, max_rca: int = 5) -> None:
    """Exécute US01 -> US02 -> US03 -> US04 sur un dépôt GitHub."""
    loader = RepoLoader(base_workspace_dir="workspace_temp")
    local_path = None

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

        # A3.3 — Détection LLM + RAG (limitée à max_llm_files pour éviter quota 429)
        detector = LLMDetector(retriever=retriever)
        mode = f"Cloud ({detector.model})" if detector.use_cloud else f"Ollama ({detector.model})"
        print(f" 🤖 [A3.3] Détection LLM ({mode}) sur max {max_llm_files} fichier(s)...")

        llm_candidates = []
        for rel_file in profile.source_files[:max_llm_files]:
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

        print(f"\n {SUB}")
        print(" Top défauts détectés (avant RCA) :")
        for c in filtered_defects[:max_rca]:
            print(f"   • {c.id} | {c.defect_type.value:<16} | conf={c.confidence:.0%} "
                  f"| src={c.detection_source.value:<6} | {c.file_path}:{c.line_start}")

        # =====================================================================
        # US04 — ANALYSE DE CAUSE RACINE, CLASSIFICATION & PRIORISATION
        # =====================================================================
        print(f"\n{SEP}")
        print(f" [US04] ANALYSE RCA, CLASSIFICATION & PRIORISATION (Top {max_rca})")
        print(SEP)

        defect_analyzer = DefectAnalyzer(retriever=retriever)
        analyses = defect_analyzer.analyze_batch(filtered_defects[:max_rca])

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
        # RÉCAPITULATIF FINAL
        # =====================================================================
        print(f"\n{SEP}")
        print("  PIPELINE COMPLET US01 -> US02 -> US03 -> US04 TERMINÉ")
        print(SEP)
        print(f"  Dépôt analysé    : {repo_url}")
        print(f"  Langage / Docker : {profile.detected_language} / {profile.docker_image}")
        print(f"  Défauts bruts    : {len(static_candidates)} (statique) + {len(llm_candidates)} (LLM)")
        print(f"  Défauts filtrés  : {len(filtered_defects)}")
        print(f"  Défauts analysés : {len(analyses)} (triés par priorité)")
        print(f"{SEP}\n")

    finally:
        if local_path:
            loader.cleanup(local_path)
            print(f" 🧹 Dossier temporaire nettoyé : {local_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Test complet bout-en-bout US01 -> US04 sur une URL GitHub au choix"
    )
    parser.add_argument("--url", type=str, default=None, help="URL du dépôt GitHub")
    parser.add_argument("--max-llm-files", type=int, default=2, help="Max fichiers envoyés au LLM (US03)")
    parser.add_argument("--max-rca", type=int, default=5, help="Max défauts analysés en RCA (US04)")
    args = parser.parse_args()

    target_url = choose_github_url(args.url)
    run_full_pipeline(
        repo_url=target_url,
        max_llm_files=args.max_llm_files,
        max_rca=args.max_rca,
    )