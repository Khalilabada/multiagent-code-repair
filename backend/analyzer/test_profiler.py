"""
backend/analyzer/test_profiler.py
Tâche A1.4 : Détection et profilage de la suite de tests (TestProfile).
Supporte : Python (pytest/unittest), JavaScript (Jest/Mocha), Java (JUnit), Go (testing).
Responsable : Khalil Ben Abada & Azza Jaziri
"""

import re
import sys
from pathlib import Path

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.repo_files import glob_match, iter_repo_files
from core.schemas import TestProfile


class TestProfiler:
    """
    Analyse statique de la suite de tests d'un projet.
    Détecte les fichiers et dénombre les cas de tests selon le langage.
    """

    def profile(self, repo_path: str, language: str, files: list[Path] | None = None) -> TestProfile:
        """
        Construit l'objet TestProfile complet.

        Args:
            repo_path: Racine du projet analysé.
            language : Langage détecté ('python', 'javascript', 'java', 'go').

        Returns:
            TestProfile: Profil contenant has_tests, test_count, test_files.
        """
        path = Path(repo_path).resolve()
        test_files = self._discover_test_files(path, language, files=files)
        test_count = self._count_tests(path, test_files, language)

        has_tests = len(test_files) > 0 and test_count > 0

        return TestProfile(
            has_tests=has_tests,
            test_count=test_count,
            test_files=test_files,
            baseline_passed=0,
            baseline_failed=0
        )

    def _discover_test_files(self, path: Path, language: str, files: list[Path] | None = None) -> list[str]:
        """Découvre les fichiers de tests selon les conventions usuelles du langage."""
        patterns = {
            "python": [
                "**/test_*.py",
                "**/*_test.py",
                "tests/**/*.py",
                "test/**/*.py"
            ],
            "javascript": [
                "**/*.test.js",
                "**/*.spec.js",
                "**/*.test.ts",
                "**/*.spec.ts",
                "**/*.test.jsx",
                "**/*.test.tsx",
                "**/__tests__/**/*.[jt]s"
            ],
            "java": [
                "**/src/test/**/*.java",
                "**/*Test.java",
                "**/*Tests.java",
                "**/*TestCase.java"
            ],
            "go": [
                "**/*_test.go"
            ]
        }

        lang_patterns = patterns.get(language, ["**/test_*.*", "**/*_test.*"])
        discovered = set()

        # Un seul parcours élagué (au lieu d'un glob complet par motif, venv et .git compris)
        for file_path in (iter_repo_files(path) if files is None else files):
            if file_path.name in ("__init__.py", "conftest.py") or self._is_ignored(file_path, root=path):
                continue
            rel = file_path.relative_to(path).as_posix()
            if any(glob_match(rel, pattern) for pattern in lang_patterns):
                discovered.add(str(file_path.relative_to(path)))

        return sorted(list(discovered))

    def _count_tests(self, path: Path, test_files: list[str], language: str) -> int:
        """Compte les méthodes/fonctions de tests dans les fichiers trouvés."""
        total = 0
        for rel_file in test_files:
            file_path = path / rel_file
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")

                if language == "python":
                    # def test_...() ou async def test_...()
                    matches = re.findall(r"^\s*(?:async\s+)?def\s+test_[a-zA-Z0-9_]+", content, re.MULTILINE)
                    total += len(matches)

                elif language == "javascript":
                    # it(..., test(..., describe(...
                    matches = re.findall(r"\b(?:it|test)\s*\(", content)
                    total += len(matches)

                elif language == "java":
                    # @Test
                    matches = re.findall(r"@Test\b", content)
                    total += len(matches)

                elif language == "go":
                    # func TestXxx(t *testing.T)
                    matches = re.findall(r"^\s*func\s+Test[A-Z0-9_]+\s*\(", content, re.MULTILINE)
                    total += len(matches)

            except Exception:
                continue

        return total

    def _is_ignored(self, p: Path, root: Path | None = None) -> bool:
        """Ignore les répertoires parasites internes au projet."""
        ignored = {
            "venv", ".venv", "env", "__pycache__", ".git",
            "node_modules", "target", "build", "dist", ".cache",
            ".idea", ".vscode", ".pytest_cache", "workspace_temp"
        }
        parts_to_check = p.relative_to(root).parts if root else p.parts
        return any(part in ignored for part in parts_to_check)
