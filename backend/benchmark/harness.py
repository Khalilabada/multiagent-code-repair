"""
backend/benchmark/harness.py
Harnais d'évaluation scientifique (CdC §15) : cas à bug connu + ORACLE indépendant.

Chaque cas contient un dépôt Python avec un bug réaliste, des tests existants qui passent
(ils ne couvrent pas le bug), un test « oracle » CACHÉ qui échoue avant la correction et
passe après, et un correctif de référence. L'oracle sert à vérifier objectivement ce que
le système prétend : une « correction prouvée » dont l'oracle échoue est une FAUSSE PREUVE.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

CASES_DIR = Path(__file__).resolve().parent / "cases"
REAL_CASES_DIR = Path(__file__).resolve().parent / "cases_real"   # vrais bugs extraits de l'historique git (harvest.py)
LINE_TOLERANCE = 4   # un défaut est « localisé » s'il est à +/- 4 lignes du bug


@dataclass
class Case:
    id: str
    root: Path
    file: str
    bug_line: int
    description: str
    search_block: str
    replace_block: str
    expected_type: str = ""      # DefectType attendu (exactitude de classification)

    @property
    def repo(self) -> Path:
        return self.root / "repo"

    @property
    def oracle(self) -> Path:
        return self.root / "oracle" / "test_oracle.py"


def load_cases(only: Optional[list[str]] = None, real: bool = False) -> list[Case]:
    cases = []
    for meta in sorted((REAL_CASES_DIR if real else CASES_DIR).glob("*/case.json")):
        d = json.loads(meta.read_text(encoding="utf-8"))
        if only and not any(d["id"].startswith(o) for o in only):
            continue
        fix = d["reference_fix"]
        cases.append(Case(d["id"], meta.parent, d["file"], d["bug_line"], d["description"],
                          fix["search_block"], fix["replace_block"], d.get("expected_type", "")))
    return cases


def copy_repo(case: Case, dest: Path) -> Path:
    target = dest / case.id
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(case.repo, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    return target


def _pytest(cwd: Path, targets: list[str], timeout: int = 60) -> bool:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(cwd), str(cwd / "src")]), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *targets],
                       cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return r.returncode == 0


def existing_tests_pass(repo: Path) -> bool:
    return _pytest(repo, ["tests"])


def oracle_passes(case: Case, repo: Path) -> bool:
    """Exécute l'oracle caché contre `repo` (copie du dépôt, éventuellement corrigée)."""
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(case.oracle, Path(tmp) / "test_oracle.py")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(repo), str(repo / "src")]), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_oracle.py"],
                           cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
        return r.returncode == 0


def apply_reference_fix(case: Case, repo: Path) -> None:
    f = repo / case.file
    text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert text.count(case.search_block) == 1, case.id
    f.write_text(text.replace(case.search_block, case.replace_block, 1), encoding="utf-8", newline="\n")


def selfcheck(case: Case, workdir: Path) -> dict:
    """Valide le cas lui-même : bug réel, oracle discriminant, correctif de référence correct."""
    buggy = copy_repo(case, workdir / "buggy")
    fixed = copy_repo(case, workdir / "fixed")
    apply_reference_fix(case, fixed)
    return {
        "existing_pass_buggy": existing_tests_pass(buggy),
        "oracle_fails_buggy": not oracle_passes(case, buggy),
        "existing_pass_fixed": existing_tests_pass(fixed),
        "oracle_passes_fixed": oracle_passes(case, fixed),
    }


# ----------------------------------------------------------------------------
# Jugement d'un résultat du pipeline
# ----------------------------------------------------------------------------

def _norm(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def _matches(case: Case, defect) -> bool:
    return _norm(defect.file_path) == _norm(case.file) and abs(defect.line_start - case.bug_line) <= LINE_TOLERANCE


def judge_detection(case: Case, detected: list) -> dict:
    """Détection, localisation et classification, mesurées sur TOUS les défauts détectés (pas seulement les traités)."""
    hits = [(rank, d) for rank, d in enumerate(detected, 1) if _matches(case, d)]
    if not hits:
        return {"detected": False, "detection_rank": None, "line_distance": None, "type_correct": None}
    rank, first = hits[0]     # le mieux classé : c'est lui que le pipeline (ou l'humain) voit en premier
    predicted = getattr(getattr(first, "defect_type", None), "value", None)
    return {"detected": True, "detection_rank": rank, "line_distance": abs(first.line_start - case.bug_line),
            "type_correct": predicted == case.expected_type if case.expected_type and predicted else None}


def judge(case: Case, outcomes: list, workdir: Path, detected: Optional[list] = None,
          any_line: bool = False) -> dict:
    """
    Compare le résultat du pipeline à la vérité terrain.
    Verdicts : PROVEN_FIX (prouvé ET oracle OK) | FALSE_PROOF (prouvé mais oracle KO) |
               UNPROVEN_CORRECT / UNPROVEN_WRONG (non prouvé, oracle OK / KO) | NO_FIX |
               NOT_TREATED (détecté mais classé trop bas pour être réparé) | MISSED (jamais détecté).
    """
    found = judge_detection(case, [o.defect for o in outcomes] if detected is None else detected)
    target = next((o for o in outcomes if _matches(case, o.defect)), None)
    if any_line:   # symptôme fourni : un correctif prouvé ailleurs que la ligne de l'auteur compte aussi
        target = next((o for o in outcomes if o.status.value == "FIXED"), target or (outcomes[0] if outcomes else None))
    if target is None:
        return {**found, "verdict": "NOT_TREATED" if found["detected"] else "MISSED", "treated": False,
                "status": None, "patch_correct": None, "extra_defects": len(outcomes)}

    from repair.isolated_patcher import IsolatedPatcher
    result = {**found, "treated": True, "status": target.status.value, "defect_id": target.defect.id,
              "extra_defects": len(outcomes) - 1, "patch_correct": None, "reason": target.reason}
    patch = target.final_patch
    if patch is None:
        result["verdict"] = "NO_FIX"
        return result
    repo = copy_repo(case, workdir / "judged")
    applied = IsolatedPatcher(base_workspace_dir=str(workdir / "ws")).apply_patch(
        str(repo), patch, write_repro_test=False)
    # Critère NAÏF (celui d'un outil sans preuve) : le patch s'applique et les tests existants passent.
    naive = bool(applied.success) and existing_tests_pass(repo)
    correct = naive and oracle_passes(case, repo)
    result["patch_correct"] = correct
    result["naive_accept"] = naive
    result["naive_false_accept"] = naive and not correct   # patch faux qu'un critère naïf aurait accepté
    proven = target.status.value == "FIXED"
    result["verdict"] = ("PROVEN_FIX" if correct else "FALSE_PROOF") if proven else \
                        ("UNPROVEN_CORRECT" if correct else "UNPROVEN_WRONG")
    return result


def aggregate(rows: list[dict]) -> dict:
    n = len(rows) or 1
    count = lambda v: sum(1 for r in rows if r["verdict"] == v)
    proven = count("PROVEN_FIX") + count("FALSE_PROOF")
    tp = sum(1 for r in rows if r.get("detected"))
    candidates = sum(int(r.get("defects_detected") or 0) for r in rows)
    recall = tp / n
    # Précision de détection : borne BASSE (chaque cas ne déclare qu'un bug ; un autre candidat peut être un vrai bug non étiqueté)
    precision = (tp / candidates) if candidates else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and (precision + recall) else None
    patches = [r for r in rows if r.get("patch_correct") is not None]
    ranks = [r["detection_rank"] for r in rows if r.get("detection_rank")]
    distances = [r["line_distance"] for r in rows if r.get("line_distance") is not None]
    typed = [r["type_correct"] for r in rows if r.get("type_correct") is not None]
    return {
        "treated_rate": round(sum(1 for r in rows if r.get("treated")) / n, 3),
        "mean_detection_rank": round(sum(ranks) / len(ranks), 1) if ranks else None,
        "localization_exact_rate": round(distances.count(0) / len(distances), 3) if distances else None,
        "mean_line_distance": round(sum(distances) / len(distances), 2) if distances else None,
        "classification_accuracy": round(sum(typed) / len(typed), 3) if typed else None,
        "detection_precision_lower_bound": round(precision, 3) if precision is not None else None,
        "detection_f1": round(f1, 3) if f1 is not None else None,
        "patches_produced": len(patches),
        "wrong_patches": sum(1 for r in patches if not r["patch_correct"]),
        "wrong_patches_accepted_by_naive_criterion": sum(1 for r in patches if r.get("naive_false_accept")),
        "wrong_patches_blocked_by_proof": sum(1 for r in rows if r["verdict"] == "UNPROVEN_WRONG"),
        "cases": len(rows),
        "detection_recall": round(sum(1 for r in rows if r["detected"]) / n, 3),
        "proven_fix_rate": round(count("PROVEN_FIX") / n, 3),
        "false_proofs": count("FALSE_PROOF"),
        "proof_precision": round(count("PROVEN_FIX") / proven, 3) if proven else None,
        "correct_patch_rate": round(sum(1 for r in rows if r.get("patch_correct")) / n, 3),
        "unproven_correct": count("UNPROVEN_CORRECT"),
        "missed": count("MISSED"),
        "detected_not_treated": count("NOT_TREATED"),
        "avg_seconds": round(sum(r.get("seconds", 0) for r in rows) / n, 1),
        "avg_extra_defects": round(sum(r.get("extra_defects", 0) for r in rows) / n, 1),
    }
