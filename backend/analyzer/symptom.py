"""
backend/analyzer/symptom.py
Départ par symptôme : au lieu de chercher un défaut dans tout le dépôt, on part de ce que l'utilisateur observe.

Symptôme accepté : le code d'un test qui échoue, le chemin d'un test du dépôt, ou un message d'erreur.
Avec un test, on l'exécute dans la sandbox en notant les fonctions du dépôt qu'il traverse : le bug est dans l'une d'elles.
Celles que les tests réussis du même fichier traversent aussi passent après (localisation par spectre).
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from core.schemas import DefectCandidate, DefectType, DetectionSource

TRACE_FILE = ".mcr_trace.json"
SOURCE_BUDGET = 20_000   # caractères de code montrés à l'IA
MAX_HYPOTHESES = 3

# Ajouté à la FIN du test (les numéros de ligne ne bougent pas) : note les fonctions du dépôt appelées par chaque test
TRACER = f'''

import pytest as _mcr_pytest


@_mcr_pytest.fixture(autouse=True)
def _mcr_trace(request):
    import json, os, sys
    root, seen = os.getcwd() + os.sep, {{}}

    def note(frame, event, arg):
        if event == "call" and frame.f_code.co_filename.startswith(root):
            seen.setdefault((frame.f_code.co_filename[len(root):], frame.f_code.co_firstlineno))
    before = sys.getprofile()
    sys.setprofile(note)
    try:
        yield
    finally:
        sys.setprofile(before)
        with open(os.path.join(root, "{TRACE_FILE}"), "a", encoding="utf-8") as out:
            out.write(json.dumps([request.node.name, list(seen)]) + "\\n")
'''

LOCATE_PROMPT = """Tu es un expert en débogage Python. Un défaut est CERTAIN : le symptôme ci-dessous a été observé.
Trouve la cause dans les fonctions du dépôt, exécutées pendant l'échec (les plus suspectes d'abord).

SYMPTÔME :
{symptom}

FONCTIONS (chaque ligne est préfixée de son numéro dans le fichier et de « | ») :
{sources}

Suis l'exécution pas à pas jusqu'à la première valeur fausse. Écris d'abord ce raisonnement, brièvement, puis sous le titre JSON
un tableau de 1 à {limit} hypothèses, la plus probable d'abord. La ligne est celle qu'il faut CORRIGER, pas celle où l'erreur apparaît.
[{{"file": "<chemin exact>", "line": <int>, "defect_type": "LOGIC_ERROR|RUNTIME_ERROR|TYPE_ERROR|RESOURCE_LEAK|SECURITY",
"description": "<ce que le code fait, et ce qu'il devrait faire>"}}]
"""


def read_test(symptom: str, repo: str) -> str:
    """Code du test si le symptôme en est un (code collé, ou chemin d'un test du dépôt) ; "" pour un message d'erreur."""
    text = symptom.strip()
    if "\n" not in text and text.endswith(".py"):
        root = Path(repo).resolve()
        path = (root / text).resolve()
        if path.is_relative_to(root) and path.is_file():
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return ""
    has_test = any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test") for n in ast.walk(tree))
    return text + "\n" if has_test else ""


def _start(node) -> int:
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])


def only_failing(code: str, failed: set[str]) -> str:
    """Le même fichier sans ses tests réussis : l'IA et la preuve ne portent que sur le symptôme."""
    drop: set[int] = set()

    def visit(body) -> None:
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test") and n.name not in failed:
                drop.update(range(_start(n), n.end_lineno + 1))
            elif isinstance(n, ast.ClassDef) and any(getattr(m, "name", "").startswith("test") for m in n.body):
                if any(getattr(m, "name", "") in failed for m in n.body):
                    visit(n.body)
                else:
                    drop.update(range(_start(n), n.end_lineno + 1))
    visit(ast.parse(code).body)
    return "".join(line for i, line in enumerate(code.splitlines(keepends=True), 1) if i not in drop)


def failing_tests(test_ids: list[str], repo: str) -> list[tuple[str, str]]:
    """Noms pytest (« tests.test_a.TestX::test_b[1] ») -> (fichier, fonction), sans doublon. Un nom sans fichier du dépôt est ignoré."""
    found = {}
    for test_id in test_ids:
        module, _, name = test_id.partition("::")
        parts = module.split(".")
        for i in range(len(parts), 0, -1):
            rel = "/".join(parts[:i]) + ".py"
            if name and (Path(repo) / rel).is_file():
                found[(rel, name.split("[")[0])] = None
                break
    return list(found)


def environment_cause(output: str, repo: str) -> str:
    """Pourquoi ce test échoue à cause de la sandbox (écran, réseau, bibliothèque absente) et non du code ; "" sinon."""
    errors = "\n".join(line for line in output.splitlines() if line.startswith("E "))   # lignes d'erreur de pytest, pas le code affiché
    if re.search(r"cannot open shared object file|no display name|couldn't connect to display|TclError", errors):
        return "écran ou bibliothèque système absents de la sandbox"
    if re.search(r"gaierror|Name or service not known|Temporary failure in name resolution|Network is unreachable", errors):
        return "le test a besoin d'Internet, coupé dans la sandbox"
    missing = re.search(r"No module named '(\w+)", errors)
    if missing and not any(Path(repo).rglob(f"{missing[1]}.py")) and not any(p.is_dir() for p in Path(repo).rglob(missing[1])):
        return f"bibliothèque « {missing[1]} » non installée"
    return ""


def read_trace(path: Path, failed: set[str]) -> list[tuple[str, int]]:
    """(fichier, ligne) des fonctions traversées par les tests en échec, les plus suspectes d'abord.
    Le fichier est écrit par du code non fiable : taille bornée, tout contenu inattendu est ignoré."""
    calls: dict[tuple[str, int], None] = {}
    passing: dict[tuple[str, int], int] = {}
    try:
        if path.is_symlink() or path.stat().st_size > 20_000_000:
            return []
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            name, seen = json.loads(line)
            places = [(str(f).replace("\\", "/"), int(n)) for f, n in seen]
        except (ValueError, TypeError):
            continue
        if str(name).split("[")[0] in failed:
            calls.update(dict.fromkeys(places))
        else:
            for p in places:
                passing[p] = passing.get(p, 0) + 1
    return sorted(calls, key=lambda p: passing.get(p, 0))   # tri stable : à égalité, l'ordre d'appel


def places_in_text(text: str, repo: str, files: list[str]) -> list[tuple[str, int]]:
    """Message d'erreur : lignes citées par la trace, sinon fonctions du dépôt nommées dans le texte."""
    known = {f.replace("\\", "/") for f in files}
    found = []
    for path, line in re.findall(r'([\w./\\:-]+\.py)"?(?:, line |:)(\d+)', text):
        path = path.replace("\\", "/")
        match = max((f for f in known if path == f or path.endswith("/" + f)), key=len, default=None)
        if match:
            found.append((match, int(line)))
    if found:
        return list(dict.fromkeys(reversed(found)))   # la dernière ligne d'une trace est la plus proche de l'erreur
    words = set(re.findall(r"[A-Za-z_]\w{2,}", text))
    for rel in sorted(known):
        try:
            tree = ast.parse((Path(repo) / rel).read_text(encoding="utf-8-sig", errors="ignore"))
        except (OSError, SyntaxError, ValueError):
            continue
        found += [(rel, n.lineno) for n in ast.walk(tree)
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in words]
    return found


def sources(repo: str, places: list[tuple[str, int]], files: list[str], budget: int = SOURCE_BUDGET) -> str:
    """Code numéroté des fonctions qui contiennent ces lignes, dans l'ordre reçu, sans dépasser le budget."""
    known, blocks, shown, parsed = {f.replace("\\", "/") for f in files}, [], set(), {}
    for rel, line in places:
        if rel not in known:
            continue
        if rel not in parsed:
            try:
                text = (Path(repo) / rel).read_text(encoding="utf-8-sig", errors="ignore")
                parsed[rel] = text.splitlines(), [
                    n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            except (OSError, SyntaxError, ValueError):
                parsed[rel] = [], []
        lines, functions = parsed[rel]
        around = [(_start(n), n.end_lineno) for n in functions if _start(n) <= line <= n.end_lineno]
        if not around:
            continue
        first, last = min(around, key=lambda s: s[1] - s[0])
        block = f"### {rel}\n" + "\n".join(f"{i:>5} | {lines[i - 1]}" for i in range(first, last + 1))
        if (rel, first) in shown or len(block) > budget:
            continue
        shown.add((rel, first))
        budget -= len(block)
        blocks.append(block)
    return "\n\n".join(blocks)


def locate(router, symptom: str, code: str, files: list[str], repo: str) -> list[DefectCandidate]:
    """Hypothèses de l'IA sur la ligne à corriger. Réponse inutilisable (raisonnement coupé avant le JSON) : un 2e modèle est essayé."""
    source = ""
    for _ in range(2):
        raw, source = router.chat(prompt=LOCATE_PROMPT.format(symptom=symptom[-6000:], sources=code, limit=MAX_HYPOTHESES),
                                  system_prompt="Tu es un relecteur de code rigoureux.", avoid=source)
        found = _hypotheses(raw, symptom, files, repo)
        if found or not raw:
            break
    return found


def _hypotheses(raw: str | None, symptom: str, files: list[str], repo: str) -> list[DefectCandidate]:
    """Une ligne hors du dépôt est ignorée."""
    from llm.json_reply import parse_json_objects
    answer = re.split(r"(?mi)^[ \t#*`\d.]*JSON[ \t:*`]*(?=\[|$)", raw or "")[-1]
    known, found = {f.replace("\\", "/"): f for f in files}, []
    for item in parse_json_objects(answer):
        rel = str(item.get("file", "")).replace("\\", "/")
        try:
            line, lines = int(item.get("line", 0)), (Path(repo) / known[rel]).read_text(encoding="utf-8-sig", errors="ignore").splitlines()
            snippet = lines[line - 1] if line >= 1 else ""
        except (KeyError, ValueError, TypeError, IndexError, OSError):
            continue
        kind = str(item.get("defect_type"))
        if snippet and (rel, line) not in {(c.file_path.replace("\\", "/"), c.line_start) for c in found}:
            found.append(DefectCandidate(
                id=f"DEF-{len(found) + 1:03d}", file_path=known[rel], line_start=line, line_end=line, code_snippet=snippet,
                defect_type=DefectType(kind) if kind in {t.value for t in DefectType} else DefectType.LOGIC_ERROR,
                linter_rule="SYMPTOM", description=str(item.get("description") or "Cause du symptôme"),
                evidence=f"Symptôme observé :\n{symptom[-1500:]}", confidence=0.9, detection_source=DetectionSource.LLM))
    return found[:MAX_HYPOTHESES]
