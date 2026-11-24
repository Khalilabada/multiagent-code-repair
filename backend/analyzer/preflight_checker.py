"""
backend/analyzer/preflight_checker.py
Tâche A1.2 : Détection universelle de technologies et sélection de Sandbox Docker.
Supporte les 4 langages officiels du projet : Python, JavaScript/TypeScript, Java, Go.
Responsable : Azza Jaziri
"""

import os
import sys
from pathlib import Path
from typing import Optional
from pydantic import BaseModel

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import PreflightStatus


# =============================================================================
# CONFIGURATION DES 4 LANGAGES SUPPORTÉS + LEURS SANDBOXES DOCKER
# =============================================================================
LANGUAGE_CONFIGS: dict[str, dict] = {
    "python": {
        "extensions": [".py"],
        "build_files": ["requirements.txt", "pyproject.toml", "setup.py", "Pipfile"],
        "docker_image": "sandbox-python:latest",   # Notre image custom (Dockerfile.python)
        "default_test_cmd": "pytest --timeout=30",
        "default_linter": "ruff check ."
    },
    "javascript": {
        "extensions": [".js", ".jsx", ".ts", ".tsx"],
        "build_files": ["package.json"],
        "docker_image": "sandbox-node:latest",     # Notre image custom (Dockerfile.node)
        "default_test_cmd": "npm test",
        "default_linter": "npx eslint ."
    },
    "java": {
        "extensions": [".java"],
        "build_files": ["pom.xml", "build.gradle"],
        "docker_image": "sandbox-java:latest",     # Notre image custom (Dockerfile.java)
        "default_test_cmd": "mvn test",
        "default_linter": "mvn checkstyle:check"
    },
    "go": {
        "extensions": [".go"],
        "build_files": ["go.mod"],
        "docker_image": "sandbox-go:latest",       # Notre image custom (Dockerfile.go)
        "default_test_cmd": "go test ./...",
        "default_linter": "golangci-lint run"
    },
}


# =============================================================================
# MODÈLE DE RÉSULTAT DU PRE-FLIGHT CHECK
# =============================================================================
class PreflightReport(BaseModel):
    """
    Résultat complet du pré-flight check.
    Contient toutes les infos nécessaires pour lancer le bon sandbox Docker.
    """
    status             : PreflightStatus
    is_eligible        : bool
    detected_language  : str
    docker_image       : str
    build_file         : Optional[str] = None
    test_command       : str
    linter_command     : str
    total_source_files : int = 0
    message            : Optional[str] = None


# =============================================================================
# CHECKER PRINCIPAL
# =============================================================================
class PreflightChecker:
    """
    Vérifie l'éligibilité du dépôt et prépare l'environnement Docker sandbox adéquat.

    Pipeline :
      1. Compter les fichiers sources par langage (en ignorant venv, node_modules, etc.)
      2. Identifier le langage dominant (le plus de fichiers)
      3. Vérifier la présence d'un fichier de build/dépendances
      4. Retourner le rapport PreflightReport avec le bon docker_image
    """

    def check(self, repo_path: str) -> PreflightReport:
        """
        Lance le pré-flight check complet sur un dépôt local.

        Args:
            repo_path: Chemin absolu ou relatif vers le dépôt cloné.

        Returns:
            PreflightReport: Rapport complet avec statut ELIGIBLE ou REJECTED.
        """
        path = Path(repo_path)

        # --- Vérification basique du chemin ---
        if not path.exists() or not path.is_dir():
            return PreflightReport(
                status=PreflightStatus.REJECTED,
                is_eligible=False,
                detected_language="unknown",
                docker_image="",
                test_command="",
                linter_command="",
                message=f"Le répertoire '{repo_path}' est introuvable."
            )

        # --- 1. Compter les fichiers par langage ---
        counts: dict[str, int] = {lang: 0 for lang in LANGUAGE_CONFIGS}
        for file in path.rglob("*"):
            if file.is_file() and not self._is_ignored_path(file):
                ext = file.suffix.lower()
                for lang, cfg in LANGUAGE_CONFIGS.items():
                    if ext in cfg["extensions"]:
                        counts[lang] += 1

        # --- 2. Identifier le langage dominant ---
        detected_lang = max(counts, key=counts.get)
        total_files = counts[detected_lang]

        if total_files == 0:
            return PreflightReport(
                status=PreflightStatus.REJECTED,
                is_eligible=False,
                detected_language="none",
                docker_image="",
                test_command="",
                linter_command="",
                message=(
                    "Aucun fichier source supporté détecté dans ce dépôt. "
                    f"Langages supportés : {', '.join(LANGUAGE_CONFIGS.keys()).upper()}"
                )
            )

        # --- 3. Vérifier la présence d'un fichier de build/dépendances ---
        cfg = LANGUAGE_CONFIGS[detected_lang]
        build_file: Optional[str] = None
        for b_candidate in cfg["build_files"]:
            if (path / b_candidate).is_file():
                build_file = b_candidate
                break

        if not build_file:
            return PreflightReport(
                status=PreflightStatus.REJECTED,
                is_eligible=False,
                detected_language=detected_lang,
                docker_image=cfg["docker_image"],
                test_command=cfg["default_test_cmd"],
                linter_command=cfg["default_linter"],
                total_source_files=total_files,
                message=(
                    f"Dépôt {detected_lang.upper()} détecté ({total_files} fichiers) "
                    f"mais aucun fichier de build trouvé "
                    f"({', '.join(cfg['build_files'])})."
                )
            )

        # --- 4. Dépôt parfaitement éligible ! ---
        return PreflightReport(
            status=PreflightStatus.ELIGIBLE,
            is_eligible=True,
            detected_language=detected_lang,
            docker_image=cfg["docker_image"],
            build_file=build_file,
            test_command=cfg["default_test_cmd"],
            linter_command=cfg["default_linter"],
            total_source_files=total_files,
            message=(
                f"Dépôt {detected_lang.upper()} éligible. "
                f"Sandbox Docker : '{cfg['docker_image']}'. "
                f"Build : '{build_file}'. "
                f"Fichiers : {total_files}."
            )
        )

    def _is_ignored_path(self, p: Path) -> bool:
        """Ignore les dossiers de dépendances, caches et artéfacts de build."""
        ignored = {
            "venv", ".venv", "env", "__pycache__", ".git",
            "node_modules", "target", "build", "dist", ".cache",
            ".idea", ".vscode", "workspace_temp", "sandbox_"
        }
        return any(part in ignored for part in p.parts)


# =============================================================================
# POINT D'ENTRÉE POUR TEST DIRECT
# =============================================================================
if __name__ == "__main__":
    checker = PreflightChecker()
    # Par défaut : on teste le dépôt backend lui-même (parent de analyzer/)
    current_backend = Path(__file__).resolve().parent.parent
    report = checker.check(str(current_backend))

    print("=" * 55)
    print("  RAPPORT PRÉ-FLIGHT — MULTI-LANGAGES (4 Sandboxes)")
    print("=" * 55)
    print(f"  Statut             : {report.status.value}")
    print(f"  Éligible           : {report.is_eligible}")
    print(f"  Langage détecté    : {report.detected_language.upper()}")
    print(f"  Sandbox Docker     : {report.docker_image}")
    print(f"  Fichier de Build   : {report.build_file}")
    print(f"  Commande de Test   : {report.test_command}")
    print(f"  Commande Linter    : {report.linter_command}")
    print(f"  Fichiers Sources   : {report.total_source_files}")
    print(f"  Message            : {report.message}")
    print("=" * 55)
