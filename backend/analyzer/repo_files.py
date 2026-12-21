"""
backend/analyzer/repo_files.py
Parcours unique et élagué des fichiers d'un dépôt.

Avant : le préflight, le profil et le profil de tests parcouraient chacun TOUT le dépôt (rglob/glob),
y compris venv/, node_modules/ et .git/, puis filtraient. Cas réel : un venv commité de 11 660 fichiers
traversé à chaque passage. Ici, les dossiers inutiles ne sont jamais ouverts.
"""

import os
import re
from functools import lru_cache
from pathlib import Path

# Dépendances, caches, artefacts de build, outils : jamais du code du projet
IGNORED_DIRS = frozenset({
    "venv", ".venv", "env", "__pycache__", ".git", ".hg", ".svn",
    "node_modules", "bower_components", "site-packages", "vendor", "third_party",
    "target", "build", "dist", ".cache", ".tox", ".nox", ".eggs",
    ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "workspace_temp", "coverage", ".coverage", "htmlcov",
})

# Fichiers générés : ils ne doivent pas faire pencher la détection du langage
_GENERATED = re.compile(r"\.min\.(js|css)$|\.bundle\.js$|-bundle\.js$", re.IGNORECASE)


def is_ignored_dir(name: str, full_path: str) -> bool:
    """Dossier à ne pas parcourir : nom connu, métadonnées de paquet, ou environnement virtuel au nom libre."""
    if name in IGNORED_DIRS or name.endswith(".egg-info"):
        return True
    return os.path.isfile(os.path.join(full_path, "pyvenv.cfg"))


def is_generated_file(name: str) -> bool:
    return bool(_GENERATED.search(name))


def iter_repo_files(root: str | Path) -> list[Path]:
    """Tous les fichiers du dépôt hors dossiers ignorés, en un seul parcours (ordre stable)."""
    root = Path(root).resolve()
    out: list[Path] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not is_ignored_dir(d, os.path.join(current, d)))
        for f in sorted(files):
            out.append(Path(current) / f)
    return out


@lru_cache(maxsize=256)
def _glob_regex(pattern: str) -> re.Pattern:
    """Motif glob avec ** (comme Path.glob) vers regex, sur un chemin relatif en '/'.
    Path.full_match n'existe qu'à partir de Python 3.13 : le CI tourne en 3.12."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        elif pattern[i] == "[":
            j = pattern.find("]", i)
            if j == -1:
                out.append(re.escape(pattern[i]))
                i += 1
            else:
                out.append(pattern[i:j + 1])
                i = j + 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def glob_match(rel_posix_path: str, pattern: str) -> bool:
    return bool(_glob_regex(pattern).match(rel_posix_path))
