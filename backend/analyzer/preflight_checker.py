"""
backend/analyzer/preflight_checker.py
Tâche A1.2 : Détection universelle de technologies et sélection de Sandbox Docker.
Supporte les 4 langages officiels du projet : Python, JavaScript/TypeScript, Java, Go.
Responsable : Azza Jaziri
"""

import sys
from pathlib import Path
from pydantic import BaseModel

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.repo_files import is_generated_file, iter_repo_files
from validation.sandbox_runner import python_root
from core.config import settings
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
        # Maven / Gradle en priorité ; Ant et projets Eclipse acceptés (fréquents
        # dans les projets étudiants), même si la sandbox Docker cible Maven.
        "build_files": ["pom.xml", "build.gradle", "build.gradle.kts", "build.xml", ".classpath"],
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
    build_file         : str | None = None
    test_command       : str
    linter_command     : str
    total_source_files : int = 0
    message            : str | None = None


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

    def check(self, repo_path: str, files: list[Path] | None = None) -> PreflightReport:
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

        # --- 1. Compter les fichiers par langage (un seul parcours, dossiers inutiles jamais ouverts) ---
        path = path.resolve()
        files = iter_repo_files(path) if files is None else files
        counts: dict[str, int] = {lang: 0 for lang in LANGUAGE_CONFIGS}
        total_bytes = 0
        for file in files:
            try:
                total_bytes += file.stat().st_size
            except OSError:
                continue
            if is_generated_file(file.name):     # .min.js, bundles : ne doivent pas faire pencher le langage
                continue
            ext = file.suffix.lower()
            for lang, cfg in LANGUAGE_CONFIGS.items():
                if ext in cfg["extensions"]:
                    counts[lang] += 1

        # --- 1b. Limites de taille : un dépôt démesuré est refusé tout de suite, avec la raison ---
        max_files, max_mb = settings.MAX_REPO_FILES, settings.MAX_REPO_MB
        size_mb = total_bytes / (1024 * 1024)
        if (max_files and len(files) > max_files) or (max_mb and size_mb > max_mb):
            return PreflightReport(
                status=PreflightStatus.REJECTED, is_eligible=False, detected_language="unknown",
                docker_image="", test_command="", linter_command="",
                message=(f"Dépôt trop volumineux : {len(files)} fichiers, {size_mb:.0f} Mo "
                         f"(limites : {max_files} fichiers, {max_mb} Mo ; dossiers venv, node_modules et .git exclus)."),
            )

        # --- 2. Identifier le langage dominant ---
        # Dépôt mélangé : seule la partie Python peut être prouvée, on l'analyse même si elle est minoritaire
        detected_lang = "python" if counts["python"] else max(counts, key=counts.get)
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
        build_file: str | None = None
        base = python_root(path) if detected_lang == "python" else path
        for b_candidate in cfg["build_files"]:
            if (base / b_candidate).is_file():
                build_file = (base / b_candidate).relative_to(path).as_posix()
                break

        if not build_file and detected_lang == "python":
            # Un dépôt Python sans fichier de dépendances reste analysable (bibliothèque standard seule)
            return PreflightReport(
                status=PreflightStatus.ELIGIBLE,
                is_eligible=True,
                detected_language=detected_lang,
                docker_image=cfg["docker_image"],
                build_file=None,
                test_command=cfg["default_test_cmd"],
                linter_command=cfg["default_linter"],
                total_source_files=total_files,
                message=(f"Dépôt PYTHON éligible sans fichier de dépendances ({total_files} fichiers) : "
                         "seule la bibliothèque standard sera disponible pendant les tests."),
            )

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

        # La V1 ne sait PROUVER une correction (pytest en sandbox) qu'en Python : ailleurs, chaque patch finirait
        # « À revoir » après avoir consommé appels LLM et temps Docker (CdC §4.1).
        if detected_lang != "python":
            return PreflightReport(
                status=PreflightStatus.REJECTED,
                is_eligible=False,
                detected_language=detected_lang,
                docker_image=cfg["docker_image"],
                build_file=build_file,
                test_command=cfg["default_test_cmd"],
                linter_command=cfg["default_linter"],
                total_source_files=total_files,
                message=(f"Dépôt {detected_lang.upper()} détecté ({total_files} fichiers) : la V1 ne valide les "
                         "corrections qu'en Python (CdC §4.1)."),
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

    def _is_ignored_path(self, p: Path, root: Path | None = None) -> bool:
        """Ignore les dossiers de dépendances, caches et artéfacts de build."""
        ignored = {
            "venv", ".venv", "env", "__pycache__", ".git",
            "node_modules", "target", "build", "dist", ".cache",
            ".idea", ".vscode", ".pytest_cache", "workspace_temp"
        }
        parts_to_check = p.relative_to(root).parts if root else p.parts
        return any(part in ignored for part in parts_to_check)

