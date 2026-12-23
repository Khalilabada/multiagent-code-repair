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
    if code.startswith("\ufeff"):   # BOM : doit rester le tout premier caractère du fichier
        return "\ufeff" + insert_imports(code[1:], imports)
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


# Règles de pure mise en forme : Ruff les corrige sans risque. S'il n'y arrive pas, une IA n'a rien à y gagner.
_TOOL_ONLY = re.compile(r"(E[1-5]|W\d|F401$)")


def is_dependency(candidate) -> bool:
    return (candidate.linter_rule or "").startswith("OSV:")


def is_tool_only(candidate) -> bool:
    return is_dependency(candidate) or (candidate.language.lower() == "python"
            and _TOOL_ONLY.match((candidate.linter_rule or "").upper()) is not None)


def ruff_style_fix(source: str, rule: str, line: int) -> tuple[str, str] | None:
    """(bloc, remplacement) calculé par Ruff pour la ligne signalée, sans IA. None si Ruff ne sait pas la corriger."""
    import difflib
    from analyzer.static_analyzer import StaticAnalyzer
    cmd = StaticAnalyzer._ruff_command()
    if cmd is None:
        return None
    args = (["format", f"--range={line}:1-{line}:2"] if rule.upper().startswith(("E1", "E2", "E3", "E5", "W"))
            else ["check", "--fix-only", "--quiet", f"--select={rule}"])
    try:
        out = subprocess.run([*cmd, *args, "--isolated", "--no-cache", "--stdin-filename", "x.py", "-"],
                             input=source.encode("utf-8"), capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    fixed = out.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if out.returncode != 0 or not fixed.strip():
        return None
    old, new = source.split("\n"), fixed.split("\n")
    for tag, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != "equal" and a < line <= max(b, a + 1):
            search, replace = "\n".join(old[a:b]), "\n".join(new[c:d])
            too_long = rule.upper() == "E501" and any(len(row) > 88 for row in new[c:d])
            return None if too_long or not search.strip() else (search, replace)
    return None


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
    if rule == "S310" and re.search(r"https?\b", "\n".join(set(patched.split("\n")) - set(original.split("\n")))):
        return None   # Ruff signale tout urlopen(variable), même après un contrôle du schéma : au test de juger
    if sum(1 for _, t in after if t == text) >= sum(1 for _, t in before if t == text):
        return (f"Le diagnostic Ruff [{rule}] sur la ligne `{text[:80]}` est toujours présent après le patch : "
                "le défaut annoncé n'est pas corrigé (le patch a modifié autre chose).")
    return None


def broken_by_patch(original: str, patched: str) -> list[str]:
    """Deux erreurs réelles de patchs acceptés à tort : « \\text » du JSON devenu tabulation + « ext », et variable
    toujours affectée avant, mais seulement dans un `if` après, alors que la suite l'utilise encore."""
    issues = []
    for line in set(patched.split("\n")) - set(original.split("\n")):
        if re.search(r"\S.*[\t\b\f\v]\w", re.sub(r"(['\"]).*?\1", "", line.split("#")[0])):
            issues.append(f"Caractère de contrôle au milieu du code (« \\ » mal échappé en JSON ?) : `{line.strip()[:80]}`.")
    try:
        new = sorted(_maybe_unbound(ast.parse(patched)) - _maybe_unbound(ast.parse(original)))
    except SyntaxError:
        return issues
    if new:
        issues.append(f"Variable(s) affectée(s) seulement dans un `if`, puis utilisée(s) après : {', '.join(new)} "
                      "(NameError si la condition est fausse). Traite aussi l'autre cas.")
    return issues


def _maybe_unbound(tree: ast.AST) -> set[str]:
    def names(nodes, ctx) -> list[str]:
        return [n.id for node in nodes for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ctx)]

    total = names([tree], ast.Store)
    params = {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    out: set[str] = set()
    for node in ast.walk(tree):
        for body in (getattr(node, "body", None), getattr(node, "orelse", None)):
            for i, st in enumerate(body if isinstance(body, list) else []):
                if isinstance(st, ast.If) and not st.orelse:
                    inside = names([st], ast.Store)
                    later = names([s for s in body[i + 1:] if not isinstance(s, ast.If)], ast.Load)
                    out |= {n for n in set(inside) & set(later) - params if inside.count(n) == total.count(n)}
    return out


# Modules sans écran ni matériel dans la sandbox, ou d'un autre système : à simuler dans un test
_DESKTOP = {"tkinter", "turtle", "winsound", "msvcrt", "winreg", "curses"}


def script_modules(source: str, file_path: str) -> list[str] | None:
    """
    None si le module s'importe normalement. Sinon (nom impossible comme « source-code.py », code exécuté dès l'import,
    interface graphique) : modules externes que le test devra simuler pour charger le vrai fichier.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module and n.level == 0}
    runs = any(isinstance(n, (ast.While, ast.For)) or (isinstance(n, ast.Expr) and isinstance(n.value, ast.Call))
               or (isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                   and any(isinstance(c, ast.Call) and ast.unparse(c.func) in {"input", "requests.get", "requests.post", "Tk", "tk.Tk"}
                           for c in ast.walk(n.value)))
               for n in tree.body)
    named = all(p.isidentifier() for p in re.sub(r"\.py$", "", file_path.replace("\\", "/")).split("/"))
    desktop = {m.split(".")[0] for m in imported} & _DESKTOP
    if named and not runs and not desktop:
        return None
    return sorted(m for m in imported
                  if m.split(".")[0] in _DESKTOP or m.split(".")[0] not in sys.stdlib_module_names)


def stub_code(source: str, externals: list[str]) -> str:
    """Fonction `simuler(monkeypatch)` prête à coller dans le test. Pour `from X import *`, le module simulé ne donne que
    les noms que X exporte vraiment : un nom réellement absent (pyautogui) lève toujours son NameError."""
    from analyzer.static_analyzer import _stdlib_exports
    tree = ast.parse(source)
    starred = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)}
    lines, done = ["def simuler(monkeypatch):"], set()
    for full in externals:
        parts = full.split(".")
        for i in range(1, len(parts) + 1):
            name = ".".join(parts[:i])
            if name in done:
                continue
            done.add(name)
            if name in starred:
                exports = _stdlib_exports(name)
                used = sorted(undefined_names(source) & exports) if exports is not None else sorted(undefined_names(source))
                lines.append(f"    module = types.ModuleType({name!r})")
                lines += [f"    module.{n} = MagicMock()" for n in used]
            elif i > 1:
                parent = ".".join(parts[:i - 1])
                lines += ["    module = MagicMock()", f"    sys.modules[{parent!r}].{parts[i - 1]} = module"]
            else:
                lines.append("    module = MagicMock()")
            lines.append(f"    monkeypatch.setitem(sys.modules, {name!r}, module)")
    return "\n".join(lines if len(lines) > 1 else lines + ["    pass"])


def check_patch(original: str, patched: str) -> tuple[str, list[str], list[str]]:
    """(code patché avec ses imports manquants, imports ajoutés, problèmes) : mêmes règles pour le pipeline et pour MCP."""
    imports, unresolved = resolve_missing_imports(original, patched)
    if imports:
        patched = insert_imports(patched, imports)
    issues = ([f"Le patch utilise des noms non définis : {', '.join(unresolved)} (importe-les ou définis-les)."]
              if unresolved else [])
    changed = changed_signature(original, patched)
    return patched, imports, issues + ([changed] if changed else []) + broken_by_patch(original, patched)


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
