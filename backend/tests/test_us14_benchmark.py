"""
Tests du harnais de benchmark (sans LLM ni Docker) : chaque cas doit être VALIDE, sinon les
métriques n'auraient aucun sens (bug réel, oracle discriminant, correctif de référence correct).
Lancer : pytest tests/test_us14_benchmark.py -q
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmark.harness import aggregate, judge, load_cases, selfcheck
from core.schemas import DefectStatus, RepairPatch

CASES = load_cases()


def test_au_moins_sept_cas():
    assert len(CASES) >= 7


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_cas_valide(case, tmp_path):
    assert selfcheck(case, tmp_path) == {
        "existing_pass_buggy": True, "oracle_fails_buggy": True,
        "existing_pass_fixed": True, "oracle_passes_fixed": True,
    }


def _outcome(case, *, status, patch=None, line=None):
    defect = SimpleNamespace(id="DEF-001", file_path=case.file.replace("/", "\\"),
                             line_start=line if line is not None else case.bug_line)
    return SimpleNamespace(defect=defect, status=status, final_patch=patch, reason="")


def _patch(case, search, replace):
    return RepairPatch(defect_id="DEF-001", file_path=case.file, search_block=search,
                       replace_block=replace, explanation="x")


def test_jugement_preuve_vraie_fausse_et_manquee(tmp_path):
    case = CASES[0]
    good = _patch(case, case.search_block, case.replace_block)
    bad = _patch(case, case.search_block, case.search_block + "  # inchangé")
    assert judge(case, [_outcome(case, status=DefectStatus.FIXED, patch=good)], tmp_path / "a")["verdict"] == "PROVEN_FIX"
    assert judge(case, [_outcome(case, status=DefectStatus.FIXED, patch=bad)], tmp_path / "b")["verdict"] == "FALSE_PROOF"
    assert judge(case, [_outcome(case, status=DefectStatus.AUDIT_ONLY, patch=good)], tmp_path / "c")["verdict"] == "UNPROVEN_CORRECT"
    assert judge(case, [_outcome(case, status=DefectStatus.AUDIT_ONLY, patch=bad)], tmp_path / "d")["verdict"] == "UNPROVEN_WRONG"
    assert judge(case, [_outcome(case, status=DefectStatus.FAILED)], tmp_path / "e")["verdict"] == "NO_FIX"
    assert judge(case, [_outcome(case, status=DefectStatus.FIXED, patch=good, line=999)], tmp_path / "f")["verdict"] == "MISSED"


def test_agregation():
    rows = [{"verdict": "PROVEN_FIX", "detected": True, "patch_correct": True, "seconds": 10},
            {"verdict": "FALSE_PROOF", "detected": True, "patch_correct": False, "seconds": 20},
            {"verdict": "MISSED", "detected": False, "patch_correct": None, "seconds": 30}]
    s = aggregate(rows)
    assert s["proven_fix_rate"] == 0.333 and s["false_proofs"] == 1 and s["proof_precision"] == 0.5
    assert s["detection_recall"] == 0.667 and s["avg_seconds"] == 20.0


# ---------------- métriques d'évaluation du CdC §15 : précision, F1, critère naïf contre preuve ----------------

def test_aggregate_precision_f1_et_critere_naif():
    from benchmark.harness import aggregate
    rows = [
        {"verdict": "PROVEN_FIX", "detected": True, "patch_correct": True, "naive_accept": True,
         "naive_false_accept": False, "defects_detected": 2},
        {"verdict": "UNPROVEN_WRONG", "detected": True, "patch_correct": False, "naive_accept": True,
         "naive_false_accept": True, "defects_detected": 2},          # faux patch qu'un critère naïf accepterait
        {"verdict": "MISSED", "detected": False, "patch_correct": None, "defects_detected": 4},
        {"verdict": "NO_FIX", "detected": True, "patch_correct": None, "defects_detected": 2},
    ]
    s = aggregate(rows)
    assert s["detection_recall"] == 0.75
    assert s["detection_precision_lower_bound"] == round(3 / 10, 3)          # 3 vrais positifs / 10 candidats
    assert s["detection_f1"] == round(2 * 0.3 * 0.75 / (0.3 + 0.75), 3)
    assert s["patches_produced"] == 2 and s["wrong_patches"] == 1
    assert s["wrong_patches_accepted_by_naive_criterion"] == 1
    assert s["wrong_patches_blocked_by_proof"] == 1
    assert s["false_proofs"] == 0
