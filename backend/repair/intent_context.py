"""
backend/repair/intent_context.py
Contexte d'intention pour le réparateur : ce que la fonction DOIT faire, pas seulement ce qu'elle fait.

Mesuré sur le benchmark réel : le seul bug détecté a été mal corrigé, le réparateur ne voyait que
±20 lignes. Ici on lui donne, sans LLM et en temps borné :
  - la fonction entière qui contient le défaut, avec sa docstring (le contrat écrit par l'auteur) ;
  - les appels de cette fonction ailleurs dans le dépôt (comment on s'en sert) ;
  - les lignes des tests existants qui l'utilisent (le comportement attendu, déjà écrit).
Rien n'est spécifique à un projet : uniquement l'AST Python et une recherche de nom.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

_SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "build", "dist", ".tox", ".mypy_cache",
              "site-packages", ".deps_cache"}
MAX_FUNC_LINES = 120     # au-delà, la fonction est déjà couverte par la fenêtre de ±20 lignes
MAX_USES = 6
MAX_FILES = 2000
MAX_FILE_BYTES = 400_000


def enclosing_function(source: str, line: int) -> tuple[str, int, int, str] | None:
    """(nom, première ligne, dernière ligne, docstring) de la fonction la plus interne qui contient la ligne."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            end = getattr(node, "end_lineno", None) or node.lineno
            if start <= line <= end and (best is None or start >= best[1]):
                best = (node.name, start, end, ast.get_docstring(node) or "")
    return best


def _iter_py_files(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            if name.endswith(".py"):
                count += 1
                if count > MAX_FILES:
                    return
                yield Path(dirpath) / name


def _is_test(path: Path) -> bool:
    parts = {p.lower() for p in path.parts}
    return path.name.startswith("test_") or path.name.endswith("_test.py") or "tests" in parts or "test" in parts


def find_uses(repo_root: str, name: str, defect_file: str, func_span: tuple[int, int]) -> tuple[list[str], list[str]]:
    """Appels de `name(` dans le dépôt, hors de la définition elle-même. Retourne (appels, lignes de test)."""
    if not repo_root or not name or name.startswith("__"):
        return [], []
    root = Path(repo_root)
    pattern = re.compile(rf"(?<![\w.]){re.escape(name)}\s*\(|\.{re.escape(name)}\s*\(")
    defect = Path(defect_file).as_posix().lstrip("./")
    calls, tests = [], []
    for path in _iter_py_files(root):
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        for no, text in enumerate(lines, start=1):
            if not pattern.search(text) or re.match(rf"\s*(async\s+)?def\s+{re.escape(name)}\b", text):
                continue
            if rel == defect and func_span[0] <= no <= func_span[1]:
                continue   # appel récursif dans la fonction : déjà visible
            entry = f"{rel}:{no}: {text.strip()[:160]}"
            target = tests if _is_test(path) else calls
            if len(target) < MAX_USES:
                target.append(entry)
        if len(calls) >= MAX_USES and len(tests) >= MAX_USES:
            break
    return calls, tests


def build(source: str, line_start: int, repo_root: str | None, defect_file: str,
          window: tuple[int, int] | None = None) -> str:
    """Section de prompt (vide si rien d'utile) : fonction complète si elle dépasse la fenêtre, docstring, usages."""
    found = enclosing_function(source, line_start)
    if found is None:
        return ""
    name, start, end, doc = found
    parts = []
    if doc:
        parts.append(f"CONTRAT DE LA FONCTION `{name}` (docstring écrite par l'auteur, à respecter) :\n{doc.strip()[:1200]}")
    outside_window = window is None or start < window[0] or end > window[1]
    if outside_window and end - start + 1 <= MAX_FUNC_LINES:
        lines = source.splitlines()[start - 1:end]
        numbered = "\n".join(f"{start + i:>5} | {t}" for i, t in enumerate(lines))
        parts.append(f"FONCTION COMPLÈTE `{name}` (lignes {start} à {end}, pour comprendre son intention) :\n```\n{numbered}\n```")
    try:
        calls, tests = find_uses(repo_root or "", name, defect_file, (start, end))
    except Exception:  # noqa: BLE001 - contexte facultatif : ne bloque jamais la réparation
        calls, tests = [], []
    if calls:
        parts.append(f"APPELS DE `{name}` DANS LE PROJET (le correctif ne doit pas les casser) :\n" + "\n".join(calls))
    if tests:
        parts.append(f"TESTS EXISTANTS QUI UTILISENT `{name}` (comportement attendu) :\n" + "\n".join(tests))
    if not parts:
        return ""
    return "\nCONTEXTE D'INTENTION :\n" + "\n\n".join(parts) + "\n"
