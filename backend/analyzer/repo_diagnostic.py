"""
backend/analyzer/repo_diagnostic.py
Pré-diagnostic d'un dépôt AVANT l'analyse : dit en quelques secondes si le dépôt est favorable à une correction PROUVÉE,
et signale les pièges connus (environnement virtuel commité, aucun test...). Purement informatif : ne bloque jamais.
"""

import os
from pathlib import Path

from analyzer.preflight_checker import LANGUAGE_CONFIGS
from analyzer.repo_files import is_generated_file
from validation.sandbox_runner import python_root

_SKIP = {".git", "node_modules", "__pycache__", ".tox", ".mypy_cache", ".ruff_cache"}


def diagnose_repo(repo_path: str, max_files: int = 20000) -> list[str]:
    """Retourne des constats lisibles (liste vide = rien à signaler)."""
    root = Path(repo_path)
    test_files = 0
    py_files = 0
    venvs: list[str] = []
    scanned = 0
    others: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if "pyvenv.cfg" in filenames:
            venvs.append(str(rel) or ".")
            dirnames[:] = []                      # on ne descend pas dans un environnement virtuel
            continue
        dirnames[:] = [d for d in dirnames if d not in _SKIP]
        for name in filenames:
            scanned += 1
            lang = next((k for k, cfg in LANGUAGE_CONFIGS.items() if Path(name).suffix.lower() in cfg["extensions"]), None)
            if lang and lang != "python" and not is_generated_file(name):
                others[lang] = others.get(lang, 0) + 1
            if name.endswith(".py"):
                py_files += 1
                if name.startswith("test_") or name.endswith("_test.py"):
                    test_files += 1
        if scanned > max_files:
            break

    notes: list[str] = []
    if py_files and others:
        listed = ", ".join(f"{n} fichier(s) {lang}" for lang, n in sorted(others.items(), key=lambda kv: -kv[1]))
        notes.append(f"Dépôt mélangé : seule la partie Python ({py_files} fichiers) est analysée. NON analysé : {listed}.")
    if test_files == 0:
        notes.append("Aucun fichier de test trouvé : les correctifs pourront être proposés mais pas prouvés (mode audit).")
    elif py_files and test_files / py_files < 0.1:
        notes.append(f"Peu de tests ({test_files} fichier(s) pour {py_files} fichiers Python) : la preuve sera souvent partielle.")
    for v in venvs[:3]:
        notes.append(f"Environnement virtuel commité dans le dépôt ({v}/) : ignoré par l'analyse. "
                     "Retirez-le du dépôt (git rm -r --cached) et ajoutez-le à .gitignore.")
    if not any((python_root(root) / f).is_file() for f in ("requirements.txt", "pyproject.toml", "setup.py", "Pipfile")):
        notes.append("Aucun fichier de dépendances : l'installation dans la sandbox peut échouer.")
    return notes
