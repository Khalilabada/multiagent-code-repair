"""
backend/tests/test_us01_pipeline.py
Test d'intégration manuel — US01 : Analyse de dépôt (A1.1 + A1.2 + A1.3)

UTILISATION :
    1. Changez REPO_URL ci-dessous avec n'importe quel dépôt GitHub
    2. Lancez : python tests/test_us01_pipeline.py
    3. Le pipeline complet s'exécute automatiquement

EXEMPLES D'URL :
    Python  → https://github.com/realpython/flask-by-example.git
    JS/Node → https://github.com/expressjs/express.git
    Java    → https://github.com/spring-projects/spring-petclinic.git
    Go      → https://github.com/gin-gonic/gin.git
    Votre repo → https://github.com/Khalilabada/syst-me-de-gestion-des-commandes-de-restaurant.git
"""

import sys
from pathlib import Path

# --- Setup du path pour importer les modules backend ---
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from analyzer.repo_loader import RepoLoader, RepoLoaderError
from analyzer.preflight_checker import PreflightChecker
from analyzer.project_profiler import ProjectProfiler


# =============================================================================
# 🔧 CONFIGURATION — CHANGEZ JUSTE CETTE URL
# =============================================================================
REPO_URL = "https://github.com/spring-projects/spring-petclinic.git"
# =============================================================================


def separateur(titre: str = "", largeur: int = 60):
    if titre:
        print(f"\n{'=' * largeur}")
        print(f"  {titre}")
        print(f"{'=' * largeur}")
    else:
        print("-" * largeur)


def test_a11_repo_loader(repo_url: str) -> tuple[str, str]:
    """
    Test A1.1 — RepoLoader : Clone le dépôt et retourne (local_path, commit_hash).
    """
    separateur("TEST A1.1 — REPO LOADER")

    loader = RepoLoader(base_workspace_dir=str(BACKEND_DIR / "workspace_temp"))
    print(f"  🔄 Clonage de : {repo_url}")

    local_path, commit = loader.clone_repository(repo_url)

    print(f"  ✅ Cloné dans  : {local_path}")
    print(f"  ✅ Commit HEAD : {commit[:8]}")
    print(f"  ✅ A1.1 — SUCCÈS")

    return local_path, commit, loader


def test_a12_preflight(local_path: str) -> None:
    """
    Test A1.2 — PreflightChecker : Détecte le langage et sélectionne le sandbox Docker.
    """
    separateur("TEST A1.2 — PRE-FLIGHT CHECKER")

    checker = PreflightChecker()
    report = checker.check(local_path)

    separateur()
    print(f"  Statut           : {report.status.value}")
    print(f"  Éligible         : {report.is_eligible}")
    print(f"  Langage détecté  : {report.detected_language.upper()}")
    print(f"  Sandbox Docker   : {report.docker_image}")
    print(f"  Fichier de Build : {report.build_file}")
    print(f"  Commande Test    : {report.test_command}")
    print(f"  Commande Linter  : {report.linter_command}")
    print(f"  Fichiers Sources : {report.total_source_files}")
    print(f"  Message          : {report.message}")
    separateur()

    if not report.is_eligible:
        print(f"  ⚠️  Dépôt NON ÉLIGIBLE — Pipeline arrêté.")
        return False

    print(f"  ✅ A1.2 — SUCCÈS")
    return True


def test_a13_profiler(repo_url: str, local_path: str) -> None:
    """
    Test A1.3 — ProjectProfiler : Construit le ProjectProfile Pydantic complet.
    """
    separateur("TEST A1.3 — PROJECT PROFILER")

    profiler = ProjectProfiler()
    profile = profiler.build(repo_url=repo_url, local_path=local_path)

    separateur()
    print(f"  Repo URL         : {profile.repo_url}")
    print(f"  Commit Hash      : {profile.commit_hash}")
    print(f"  Statut Preflight : {profile.preflight_status.value}")
    print(f"  Langage détecté  : {profile.detected_language.upper()}")
    print(f"  Docker Image     : {profile.docker_image}")
    print(f"  Build File       : {profile.build_file}")
    print(f"  Python Version   : {profile.python_version}")
    print(f"  Fichiers Sources : {len(profile.source_files)}")
    print(f"  Dépendances      : {len(profile.dependencies)}")
    print(f"  Timestamp        : {profile.analysis_timestamp}")
    separateur()

    print("  🧪 SUITE DE TESTS (A1.4) :")
    print(f"    - Tests présents : {profile.test_profile.has_tests}")
    print(f"    - Nombre estimé  : {profile.test_profile.test_count}")
    print(f"    - Fichiers tests : {len(profile.test_profile.test_files)}")
    if profile.test_profile.test_files:
        for tf in profile.test_profile.test_files[:5]:
            print(f"       * {tf}")
        if len(profile.test_profile.test_files) > 5:
            print(f"       * ... et {len(profile.test_profile.test_files) - 5} autres")
    separateur()

    print("  📦 DÉPENDANCES :")
    if profile.dependencies:
        for dep in profile.dependencies[:8]:
            print(f"    - {dep}")
        if len(profile.dependencies) > 8:
            print(f"    ... et {len(profile.dependencies) - 8} autres")
    else:
        print("    (aucune)")

    print("\n  📄 FICHIERS SOURCES :")
    if profile.source_files:
        for f in profile.source_files[:8]:
            print(f"    - {f}")
        if len(profile.source_files) > 8:
            print(f"    ... et {len(profile.source_files) - 8} autres")
    else:
        print("    (aucun)")

    separateur()
    print(f"  ✅ A1.3 — SUCCÈS")


# =============================================================================
# PIPELINE COMPLET US01
# =============================================================================
def run_pipeline():
    separateur("PIPELINE US01 — ANALYSE DE DÉPÔT", largeur=60)
    print(f"  Dépôt cible : {REPO_URL}")

    loader = None
    local_path = None

    try:
        # --- A1.1 : Clonage ---
        local_path, commit, loader = test_a11_repo_loader(REPO_URL)

        # --- A1.2 : Pre-flight ---
        eligible = test_a12_preflight(local_path)
        if not eligible:
            return

        # --- A1.3 : Profiling ---
        test_a13_profiler(REPO_URL, local_path)

        separateur("✅ PIPELINE US01 TERMINÉ AVEC SUCCÈS", largeur=60)

    except RepoLoaderError as e:
        print(f"\n❌ Erreur RepoLoader : {e}")
    except Exception as e:
        print(f"\n❌ Erreur inattendue : {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Nettoyage automatique
        if loader and local_path:
            loader.cleanup(local_path)
            print("\n  🧹 Dossier temporaire nettoyé.")


if __name__ == "__main__":
    run_pipeline()
