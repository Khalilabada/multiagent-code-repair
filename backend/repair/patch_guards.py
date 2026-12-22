"""
backend/repair/patch_guards.py
Garde-fous déterministes contre les patchs « plausibles mais faux » (hallucinations) :

  - imports manquants : un patch qui utilise `secrets` sans l'importer plante à l'exécution ;
  - mauvaise localisation : le patch ne touche pas les lignes du défaut annoncé ;
  - test tautologique : un test qui lit le TEXTE du code source « prouve » n'importe quel patch
    contenant la bonne chaîne, même mal placé, au lieu de vérifier un comportement.

Aucun appel LLM : rapide, gratuit, reproductible.
"""

import ast
import builtins
import json
import re
import subprocess
import sys

_BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__path__", "__class__"}

# Un test qui inspecte le texte du code source ne vérifie aucun comportement
_TAUTOLOGY = re.compile(
    r"inspect\.getsource|getsourcelines|getsourcefile|\.read_text\(|open\([^)]*\.py|ast\.parse\(|"
    r"pytest\.skip\(|pytest\.importorskip\(|pytest\.xfail\(|@pytest\.mark\.(skip|xfail)",   # un test sauté ne prouve rien
)


def _bound_names(tree: ast.AST) -> set[str]:
    """Noms liés quelque part dans le module (approximation volontairement permissive :
    mieux vaut rater un cas que bloquer un bon patch)."""
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound.update((a.asname or a.name.split(".")[0]) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            bound.update((a.asname or a.name) for a in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.alias):
            bound.add(node.asname or node.name.split(".")[0])
        elif hasattr(ast, "MatchAs") and isinstance(node, ast.MatchAs) and node.name:
            bound.add(node.name)
    return bound


def undefined_names(code: str) -> set[str]:
    """Noms lus mais jamais définis ni importés dans `code` (hors builtins)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    bound = _bound_names(tree)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return used - bound - _BUILTINS


def new_undefined_names(original: str, patched: str) -> list[str]:
    """Noms introduits par le patch et indéfinis (absents du fichier d'origine)."""
    return sorted(undefined_names(patched) - undefined_names(original))


def insert_imports(code: str, imports: list[str]) -> str:
    """Insère les lignes d'import manquantes après le dernier import de tête de module
    (ou après la docstring). Idempotent."""
    present = {l.strip() for l in code.splitlines()}
    todo = [i for i in imports if i.strip() not in present]
    if not todo:
        return code
    lines = code.split("\n")
    insert_at = 0
    try:
        tree = ast.parse(code)
        body = tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            insert_at = body[0].end_lineno or 0
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                insert_at = node.end_lineno or insert_at
    except SyntaxError:
        pass
    return "\n".join(lines[:insert_at] + todo + lines[insert_at:])


def resolve_missing_imports(original: str, patched: str) -> tuple[list[str], list[str]]:
    """Retourne (imports à ajouter, noms indéfinis non résolubles).
    Seuls les modules et noms courants de la bibliothèque standard sont ajoutés automatiquement."""
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    add, unresolved = [], []
    for name in new_undefined_names(original, patched):
        if name in stdlib and name not in STDLIB_SYMBOLS:
            add.append(f"import {name}")
        elif name in STDLIB_SYMBOLS:      # Any, Path, defaultdict...
            add.append(f"from {STDLIB_SYMBOLS[name]} import {name}")
        else:
            unresolved.append(name)
    return add, unresolved


# Noms courants de la bibliothèque standard : s'ils sont utilisés sans être définis ni importés (F821),
# le correctif est connu d'avance — inutile (et risqué) de le demander à un LLM.
STDLIB_SYMBOLS = {
    "datetime": "datetime", "date": "datetime", "timedelta": "datetime", "timezone": "datetime",
    "Path": "pathlib", "defaultdict": "collections", "Counter": "collections", "deque": "collections",
    "OrderedDict": "collections", "namedtuple": "collections", "dataclass": "dataclasses",
    "Optional": "typing", "List": "typing", "Dict": "typing", "Any": "typing", "Tuple": "typing",
    "Union": "typing", "Callable": "typing", "partial": "functools", "wraps": "functools",
    "lru_cache": "functools", "reduce": "functools", "Decimal": "decimal", "Enum": "enum",
    "abstractmethod": "abc", "contextmanager": "contextlib", "chain": "itertools", "islice": "itertools",
    "StringIO": "io", "BytesIO": "io",
}


def stdlib_import_fix(source: str, snippet: str) -> tuple[str, str, list[str]] | None:
    """Correctif déterministe d'un nom courant de la stdlib non importé : (search_block, replace_block, noms).
    Étend la ligne `from <module> import ...` existante, sinon ajoute l'import après le dernier import de tête.
    None si le cas n'est pas clair (le LLM prend alors le relais) : aucun import en tête, ligne multiple, etc."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    missing = [n for n in sorted(undefined_names(source))
               if n in STDLIB_SYMBOLS and re.search(rf"\b{re.escape(n)}\b", snippet or "")]
    if not missing:
        return None
    lines = source.split("\n")
    top_imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if not top_imports:
        return None
    by_module: dict[str, list[str]] = {}
    for n in missing:
        by_module.setdefault(STDLIB_SYMBOLS[n], []).append(n)

    # 1. Un `from module import ...` d'une seule ligne existe déjà : on lui ajoute les noms
    for module, names in list(by_module.items()):
        for node in top_imports:
            if isinstance(node, ast.ImportFrom) and node.module == module and node.level == 0 \
                    and node.lineno == node.end_lineno and all(a.name != "*" for a in node.names):
                line = lines[node.lineno - 1]
                if "#" in line or "(" in line or source.count(line) != 1:
                    continue
                return line, line.rstrip() + ", " + ", ".join(names), missing
    # 2. Sinon : un nouvel import, juste après le dernier import de tête
    last = top_imports[-1]
    if last.lineno != last.end_lineno:
        return None
    anchor = lines[last.lineno - 1]
    if source.count(anchor) != 1:
        return None
    new = "\n".join(f"from {m} import {', '.join(ns)}" for m, ns in by_module.items())
    return anchor, anchor + "\n" + new, missing


def changed_signature(original: str, patched: str) -> str | None:
    """Message si le patch casse les appelants : paramètre supprimé/renommé, ou nouveau paramètre obligatoire.
    Changer une valeur par défaut (`x=[]` -> `x=None`) ou ajouter self/cls reste permis."""
    def params(code: str) -> dict[str, tuple[list[str], set[str]]]:
        out = {}

        def visit(node, prefix):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    a = child.args
                    pos = [p.arg for p in a.posonlyargs + a.args]
                    required = pos[: len(pos) - len(a.defaults)] + [
                        p.arg for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
                    names = pos + [p.arg for p in a.kwonlyargs] + [v.arg for v in (a.vararg, a.kwarg) if v]
                    out[prefix + child.name] = (names, set(required))
                named = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                visit(child, f"{prefix}{child.name}." if named else prefix)
        visit(ast.parse(code), "")
        return out

    try:
        before, after = params(original), params(patched)
    except SyntaxError:
        return None
    for name, (old, old_required) in before.items():
        if name not in after:
            continue
        new, required = after[name]
        removed = [p for p in old if p not in new and p not in ("self", "cls")]
        added = sorted(required - old_required - {"self", "cls"})
        if removed or added:
            return (f"Le patch change les paramètres de `{name}` (supprimés : {removed or 'aucun'}, devenus "
                    f"obligatoires : {added or 'aucun'}) : les appels existants casseraient. Garde la signature.")
    return None


def _flagged_lines(code: str, rule: str) -> list[tuple[int, str]] | None:
    """[(ligne, texte de la ligne)] signalés par Ruff pour `rule` ; None si Ruff est indisponible."""
    from analyzer.static_analyzer import StaticAnalyzer
    cmd = StaticAnalyzer._ruff_command()
    if cmd is None:
        return None
    try:
        r = subprocess.run(
            [*cmd, "check", "--select", rule, "--isolated", "--output-format", "json",
             "--no-cache", "--stdin-filename", "patched.py", "-"],
            input=code, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        items = json.loads(r.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    lines = code.split("\n")
    out = []
    for it in items:
        row = int(it.get("location", {}).get("row", 0))
        if 1 <= row <= len(lines):
            out.append((row, lines[row - 1].strip()))
    return out


def unresolved_linter_defect(original: str, patched: str, rule: str, line: int) -> str | None:
    """Message si le diagnostic Ruff exact (même règle, même texte de ligne) est toujours présent
    après le patch : le défaut annoncé n'est PAS corrigé (ex. le patch a modifié une autre ligne).
    None si corrigé, ou si la vérification est impossible (Ruff absent, ligne non signalée)."""
    if not rule:
        return None
    before = _flagged_lines(original, rule)
    if not before:
        return None
    text = next((t for r, t in before if r == line), None)
    if text is None:
        return None
    after = _flagged_lines(patched, rule)
    if after is None:
        return None
    if sum(1 for _, t in after if t == text) >= sum(1 for _, t in before if t == text):
        return (f"Le diagnostic Ruff [{rule}] sur la ligne `{text[:80]}` est toujours présent après le patch : "
                "le défaut annoncé n'est pas corrigé (le patch a modifié autre chose).")
    return None


def is_tautological_test(test_code: str) -> bool:
    return bool(test_code and _TAUTOLOGY.search(test_code))


def real_symbols(source: str, line: int) -> str:
    """
    Noms RÉELS autour du défaut (via ast) : imports du module, classe et fonction qui contiennent la ligne, avec
    leurs signatures (dont __init__). Évite que l'IA invente des noms de méthode ou des arguments dans le test de
    reproduction (cas réel : test écrit avec « generate_batch » deviné, puis sauté).
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return ""

    def sig(fn) -> str:
        args = ast.unparse(fn.args) if hasattr(ast, "unparse") else "..."
        return f"{fn.name}({args})"

    imports = []
    for node in tree.body:
        if isinstance(node, ast.Import) or isinstance(node, ast.ImportFrom):
            imports += [(a.asname or a.name) for a in node.names]
    lines = []
    if imports:
        lines.append("Noms importés dans le module : " + ", ".join(dict.fromkeys(imports)))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.lineno <= line <= (node.end_lineno or node.lineno):
            lines.append(f"Classe contenante : {node.name}")
            init = next((n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
            if init is not None:
                lines.append(f"  constructeur : {node.name}.{sig(init)}")
            lines.append("  méthodes : " + ", ".join(n.name for n in node.body
                                                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))))
    inner = None
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.lineno <= line <= (node.end_lineno or node.lineno)
                and (inner is None or node.lineno >= inner.lineno)):
            inner = node
    if inner is not None:
        lines.append(f"Fonction contenante : {sig(inner)}")
    return "\n".join(lines)
