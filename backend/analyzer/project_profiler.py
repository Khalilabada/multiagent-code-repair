"""
backend/analyzer/project_profiler.py
Tâche A1.3 : Construction du ProjectProfile Pydantic complet.
Analyse les fichiers sources, extrait les dépendances, et assemble
le profil complet du projet pour les agents suivants.
Responsable : Khalil Ben Abada
"""

import sys
import json
import subprocess
import platform
from pathlib import Path
from datetime import datetime

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import ProjectProfile
from analyzer.preflight_checker import PreflightChecker, PreflightReport
from analyzer.repo_files import IGNORED_DIRS as _SHARED_IGNORED, iter_repo_files
from analyzer.test_profiler import TestProfiler


# =============================================================================
# DOSSIERS À IGNORER LORS DU SCAN
# =============================================================================
IGNORED_DIRS = {
    "venv", ".venv", "env", "__pycache__", ".git",
    "node_modules", "target", "build", "dist", ".cache",
    ".idea", ".vscode", ".pytest_cache", "workspace_temp",
    "coverage", ".coverage", "htmlcov"
}


# =============================================================================
# PROFILER PRINCIPAL
# =============================================================================
class ProjectProfiler:
    """
    Construit le ProjectProfile complet d'un dépôt local.

    Pipeline :
      1. Lancer PreflightChecker → obtenir PreflightReport
      2. Scanner tous les fichiers sources (filtré)
      3. Extraire les dépendances (requirements.txt / package.json / pom.xml / go.mod)
      4. Récupérer le commit hash Git
      5. Récupérer la version Python locale
      6. Assembler et retourner le ProjectProfile Pydantic
    """

    def __init__(self):
        self._checker = PreflightChecker()

    def build(self, repo_url: str, local_path: str) -> ProjectProfile:
        """
        Construit le ProjectProfile complet pour un dépôt.

        Args:
            repo_url  : URL GitHub du dépôt (ex: https://github.com/user/repo)
            local_path: Chemin local du dépôt cloné

        Returns:
            ProjectProfile: Profil complet prêt pour les agents suivants.
        """
        path = Path(local_path)

        # --- Un seul parcours du dépôt, partagé par le préflight, le scan et le profil de tests ---
        files = iter_repo_files(path)

        # --- Étape 1 : Pre-flight check ---
        report: PreflightReport = self._checker.check(local_path, files=files)

        # --- Étape 2 : Scanner les fichiers sources ---
        source_files = self._scan_source_files(path, report.detected_language, files=files)

        # --- Étape 3 : Extraire les dépendances ---
        dependencies = self._extract_dependencies(path, report.detected_language)

        # --- Étape 4 : Commit hash Git ---
        commit_hash = self._get_commit_hash(local_path)

        # --- Étape 5 : Version Python locale ---
        python_version = self._get_python_version()

        # --- Étape 6 : Profilage de la suite de tests (A1.4) ---
        test_profiler = TestProfiler()
        test_profile = test_profiler.profile(local_path, report.detected_language, files=files)

        # --- Étape 7 : Assembler le ProjectProfile ---
        return ProjectProfile(
            repo_url=repo_url,
            local_path=str(path.resolve()),
            commit_hash=commit_hash,
            python_version=python_version,
            preflight_status=report.status,
            preflight_message=report.message,
            detected_language=report.detected_language,
            docker_image=report.docker_image,
            build_file=report.build_file,
            source_files=source_files,
            dependencies=dependencies,
            test_profile=test_profile,
            analysis_timestamp=datetime.now()
        )

    # =========================================================================
    # MÉTHODES PRIVÉES
    # =========================================================================

    def _scan_source_files(self, path: Path, language: str, files: list[Path] | None = None) -> list[str]:
        """Liste tous les fichiers sources du langage détecté."""
        extensions_map = {
            "python":     [".py"],
            "javascript": [".js", ".jsx", ".ts", ".tsx"],
            "java":       [".java"],
            "go":         [".go"],
        }
        extensions = extensions_map.get(language, [".py"])
        source_files = []
        path = path.resolve()
        for file in (iter_repo_files(path) if files is None else files):
            if file.suffix.lower() in extensions and not self._is_ignored(file, root=path):
                source_files.append(file.relative_to(path).as_posix())   # "/" partout : un diff en "\" est refusé par git apply
        return sorted(source_files)

    def _extract_dependencies(self, path: Path, language: str) -> list[str]:
        """Extrait les dépendances selon le langage détecté."""
        deps: list[str] = []
        try:
            if language == "python":
                req_file = path / "requirements.txt"
                if req_file.exists():
                    for line in req_file.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line and not line.startswith("#"):
                            deps.append(line)
                pyproject = path / "pyproject.toml"
                if pyproject.exists():   # dépendances PEP 621 ([project] dependencies), souvent seule source
                    import tomllib
                    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
                    for dep in data.get("project", {}).get("dependencies", []) or []:
                        if dep not in deps:
                            deps.append(dep)

            elif language == "javascript":
                pkg_file = path / "package.json"
                if pkg_file.exists():
                    pkg = json.loads(pkg_file.read_text(encoding="utf-8"))
                    all_deps = {}
                    all_deps.update(pkg.get("dependencies", {}))
                    all_deps.update(pkg.get("devDependencies", {}))
                    deps = [f"{name}@{ver}" for name, ver in all_deps.items()]

            elif language == "java":
                import re
                pom_file = path / "pom.xml"
                if pom_file.exists():
                    content = pom_file.read_text(encoding="utf-8")
                    deps = list(set(re.findall(r"<artifactId>([^<]+)</artifactId>", content)))

            elif language == "go":
                go_mod = path / "go.mod"
                if go_mod.exists():
                    in_require = False
                    for line in go_mod.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line.startswith("require ("):
                            in_require = True
                            continue
                        if in_require:
                            if line == ")":
                                break
                            if line and not line.startswith("//"):
                                deps.append(line.split()[0])

        except Exception as e:
            deps = [f"[Erreur extraction: {e}]"]

        return deps

    def _get_commit_hash(self, local_path: str) -> str:
        """Récupère le hash du dernier commit Git."""
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=local_path,
                capture_output=True,
                text=True,
                timeout=5
            )
            return result.stdout.strip() if result.returncode == 0 else "unknown"
        except Exception:
            return "unknown"

    def _get_python_version(self) -> str:
        """Retourne la version Python du système."""
        return platform.python_version()

    def _is_ignored(self, p: Path, root: Path | None = None) -> bool:
        """Vérifie si le fichier est dans un dossier ignoré à l'intérieur du dépôt."""
        parts_to_check = p.relative_to(root).parts if root else p.parts
        return any(part in IGNORED_DIRS or part in _SHARED_IGNORED for part in parts_to_check)
