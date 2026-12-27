"""
backend/analyzer/modernize.py
Modernisation d'un dépôt Python par règles fixes (Ruff, corrections « sûres »), sans IA ni quota.
Ce n'est PAS de la réparation de bugs : le comportement doit rester le même, les tests du dépôt le vérifient.
"""

import difflib
import json
import subprocess
from collections import Counter
from pathlib import Path

from analyzer.defect_filter import is_example_file, is_test_file
from analyzer.static_analyzer import StaticAnalyzer
from core.schemas import DefectCandidate, DefectType, DetectionSource, RepairPatch
from validation.python_env import read_python_requirement, to_specifier_sets, version_satisfies

RULE = "MODERN"   # affiché sur la carte ; reconnu par orchestrator/evidence.py
RULES = "UP,C4"   # écriture ancienne seulement : SIM et RET (« else » retirés, conditions fusionnées) sont affaire de goût
VERSIONS = [f"3.{n}" for n in range(7, 15)]   # versions cibles connues de Ruff
UNDECLARED = "3.10"                            # plus ancienne version testée en sandbox
BATCH = 100                                    # Windows limite la longueur d'une ligne de commande


def target_version(repo: str) -> tuple[str | None, str]:
    """(plus ancienne version de Python que le dépôt promet d'accepter, note). None : Python 2 encore accepté."""
    raw, source = read_python_requirement(Path(repo))
    sets = to_specifier_sets(raw) if raw else []
    if not sets:
        return UNDECLARED, f"Version de Python non déclarée par le dépôt : code modernisé pour Python {UNDECLARED} et plus."
    if version_satisfies("2.7", sets):
        return None, f"Le dépôt accepte encore Python 2 ({source}) : le moderniser le casserait pour ces utilisateurs."
    found = next((v for v in VERSIONS if version_satisfies(v, sets)), UNDECLARED)
    note = f"Code modernisé pour Python {found} et plus ({source} : {raw})."
    if any(version_satisfies(f"3.{n}", sets) for n in range(7)):
        note += " Les versions plus anciennes, encore acceptées par le dépôt, ne sont plus garanties."
    return found, note


def modernize(workspace: str, files: list[str], version: str) -> list[tuple[DefectCandidate, RepairPatch]]:
    """Modifie les fichiers de `workspace` (une COPIE du dépôt) et rend une proposition par fichier changé."""
    ruff = StaticAnalyzer._ruff_command()
    if ruff is None:
        raise RuntimeError("Ruff est introuvable : pip install -r requirements.txt")
    root, before = Path(workspace), {}
    for rel in sorted({f.replace("\\", "/") for f in files}):
        if rel.endswith(".py") and not is_test_file(rel) and not is_example_file(rel):
            try:
                before[rel] = (root / rel).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
    names, counts = list(before), {}
    common = [f"--target-version=py{version.replace('.', '')}", "--isolated", "--no-cache"]

    def ruff_check(chosen: list[str], *args: str) -> list[dict]:
        found = []
        for i in range(0, len(chosen), BATCH):
            out = subprocess.run([*ruff, "check", *common, *args, "--", *chosen[i:i + BATCH]], cwd=root,
                                 capture_output=True, timeout=120)
            if out.returncode not in (0, 1):
                raise RuntimeError("Ruff a échoué : " + out.stderr.decode("utf-8", "replace")[-300:])
            if "--output-format=json" in args:
                found += json.loads(out.stdout or b"[]")
        return found

    def rel_of(item: dict) -> str:
        return Path(item["filename"]).resolve().relative_to(root.resolve()).as_posix()

    for item in ruff_check(names, f"--select={RULES}", "--output-format=json"):
        if (item.get("fix") or {}).get("applicability") == "safe":
            counts.setdefault(rel_of(item), Counter())[item["code"]] += 1
    # Un import déjà inutilisé peut être voulu (réexporté) : seuls ceux que la modernisation rend inutiles sont retirés
    unused = {rel_of(i) for i in ruff_check(names, "--select=F401", "--output-format=json")}
    ruff_check(names, f"--select={RULES}", "--fix-only", "--quiet")
    ruff_check([n for n in names if n in counts and n not in unused], "--select=F401", "--fix-only", "--quiet")

    changes = []
    for rel, raw in before.items():
        old = raw.replace("\r\n", "\n")
        new = (root / rel).read_bytes().decode("utf-8").replace("\r\n", "\n")
        if new == old:
            continue
        compile(new, rel, "exec", dont_inherit=True)
        a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
        line = next((i for i, (x, y) in enumerate(zip(a, b, strict=False), 1) if x != y), 1)
        rules = counts.get(rel, Counter())
        what = ", ".join(f"{code} ×{n}" for code, n in rules.most_common())
        ident = f"MOD-{len(changes) + 1:03d}"
        changes.append((
            DefectCandidate(
                id=ident, file_path=rel, line_start=line, line_end=line, code_snippet=a[line - 1] if a else "",
                defect_type=DefectType.STYLE_VIOLATION, linter_rule=RULE, confidence=1.0, detection_source=DetectionSource.LINTER,
                description=f"Code ancien : {sum(rules.values())} écriture(s) à moderniser. Ce n'est pas un bug.", evidence=f"Règles Ruff : {what}"),
            RepairPatch(
                patch_id=f"PATCH-{ident}", defect_id=ident, file_path=rel, line_start=1, line_end=max(1, len(a)),
                search_block=old, replace_block=new, is_syntax_valid=True, confidence=1.0, model_used="Ruff [sans IA]",
                unified_diff="".join(difflib.unified_diff(a, b, f"a/{rel}", f"b/{rel}")),
                explanation=f"Même comportement attendu, écriture plus récente ({what}).")))
    return changes
