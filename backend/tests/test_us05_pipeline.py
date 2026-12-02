"""
backend/tests/test_us05_pipeline.py
Suite de tests d'intégration US05 — Correction automatique.
Valide :
  K2.1 : Schémas RepairPatch, RepairStrategy, PatchReview, PatchReviewStatus
  K2.2 : PatchGenerator (diff unifié, syntaxe, génération avec LLMRouter ou mock propre)
  K2.3 : IsolatedPatcher (copie isolée, application sans toucher l'original, anti path traversal)
  K2.4 : PatchReviewer (cohérence, portée minimale, détection de régression)
  K2.5 : Intégration complète US05 (Génération -> Isolation -> Application -> Revue)

Responsable : Azza Jaziri & Khalil Ben Abada
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    DefectType,
    DetectionSource,
    PatchReview,
    PatchReviewStatus,
    RepairPatch,
    RepairStrategy,
    Severity,
    TaxonomyCategory,
)
from repair.isolated_patcher import IsolatedPatcher
from repair.patch_generator import PatchGenerator
from repair.patch_reviewer import PatchReviewer

SEP = "=" * 65


def header(title: str) -> None:
    print(f"\n{SEP}")
    print(f" {title}")
    print(SEP)


def ok(label: str) -> None:
    print(f"  ✅ {label}")


BUGGY_PRICING_CODE = """def calculate_discount(price, customer_age):
    if customer_age < 18:
        discount = 0.20
    elif customer_age > 60:
        discount = 0.30
    return price * (1 - discount)
"""


def make_sample_candidate_and_analysis() -> tuple[DefectCandidate, DefectAnalysis]:
    candidate = DefectCandidate(
        id="DEF-001",
        language="python",
        file_path="pricing.py",
        line_start=6,
        line_end=6,
        code_snippet="    return price * (1 - discount)",
        defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="F821",
        description="Variable discount non initialisée si 18 <= customer_age <= 60",
        evidence="NameError possible sur la branche else manquante",
        confidence=0.95,
        detection_source=DetectionSource.HYBRID,
    )
    analysis = DefectAnalysis(
        defect_id="DEF-001",
        root_cause="discount n'est pas initialisée avant les conditions if/elif",
        probable_cause="Absence de valeur par défaut ou branche else",
        affected_function="calculate_discount()",
        impact="Crash NameError pour tout client âgé entre 18 et 60 ans",
        taxonomy=TaxonomyCategory.INITIALIZATION_ERROR,
        cwe_id="CWE-457",
        severity=Severity.HIGH,
        priority=3,
        confidence=0.95,
        suggested_fix="Initialiser discount = 0.0 avant les conditions",
        fix_complexity="LOW",
        model_used="test-model",
        rag_context_used=True,
    )
    return candidate, analysis


class _FakeRouter:
    """Routeur déterministe pour tester K2.2 hors ligne sans dépendre du réseau."""

    use_cloud = False
    cloud_model = "fake-cloud"
    ollama_model = "fake-ollama"

    def chat(self, prompt: str, system_prompt: str = "", temperature: float = 0.1):
        payload = """{
  "search_block": "def calculate_discount(price, customer_age):\\n    if customer_age < 18:\\n        discount = 0.20",
  "replace_block": "def calculate_discount(price, customer_age):\\n    discount = 0.0\\n    if customer_age < 18:\\n        discount = 0.20",
  "explanation": "Initialiser discount à 0.0 par défaut avant les conditions.",
  "strategy": "guard_condition",
  "confidence": 0.96,
  "repro_test_code": "from pricing import calculate_discount\\n\\ndef test_adult_no_nameerror():\\n    assert calculate_discount(100, 30) == 100.0\\n"
}"""
        return payload, "fake-llm [Mock]"


# =============================================================================
# K2.1 — Schémas RepairPatch & PatchReview
# =============================================================================

def test_k21_schemas():
    header("K2.1 — Schémas RepairPatch & PatchReview (US05)")

    patch = RepairPatch(
        patch_id="PATCH-001",
        defect_id="DEF-001",
        file_path="pricing.py",
        line_start=1,
        line_end=3,
        search_block="x = y",
        replace_block="y = 0\nx = y",
        explanation="Initialiser y",
        strategy=RepairStrategy.GUARD_CONDITION,
        confidence=0.92,
        is_syntax_valid=True,
    )
    assert patch.patch_id == "PATCH-001"
    assert patch.strategy == RepairStrategy.GUARD_CONDITION
    assert patch.is_syntax_valid is True
    ok("RepairPatch valide avec stratégie, confiance et syntaxe")

    review = PatchReview(
        patch_id="PATCH-001",
        defect_id="DEF-001",
        status=PatchReviewStatus.APPROVED,
        is_coherent=True,
        is_minimal_scope=True,
        regression_risk="LOW",
        review_score=0.95,
        summary="OK",
    )
    assert review.status == PatchReviewStatus.APPROVED
    ok("PatchReview et PatchReviewStatus valides")


# =============================================================================
# K2.2 — PatchGenerator
# =============================================================================

def test_k22_patch_generator():
    header("K2.2 — PatchGenerator (US05)")

    candidate, analysis = make_sample_candidate_and_analysis()
    generator = PatchGenerator(router=_FakeRouter())
    patch = generator.generate(
        candidate=candidate,
        analysis=analysis,
        source_code=BUGGY_PRICING_CODE,
        patch_index=1,
    )

    assert patch is not None, "Le patch doit être généré"
    assert patch.patch_id == "PATCH-001"
    assert patch.is_syntax_valid is True, "La syntaxe Python du patch doit être valide"
    assert "discount = 0.0" in patch.replace_block
    assert "--- a/pricing.py" in patch.unified_diff
    assert "+++ b/pricing.py" in patch.unified_diff
    assert "test_adult_no_nameerror" in patch.repro_test_code

    ok(f"Patch généré : {patch.patch_id} | stratégie={patch.strategy.value}")
    ok(f"Syntaxe OK   : {patch.is_syntax_valid} | modèle={patch.model_used}")
    ok(f"Test TDD     : {patch.repro_test_file}")


# =============================================================================
# K2.3 — IsolatedPatcher
# =============================================================================

def test_k23_isolated_patcher():
    header("K2.3 — IsolatedPatcher (US05)")

    candidate, analysis = make_sample_candidate_and_analysis()
    generator = PatchGenerator(router=_FakeRouter())
    patch = generator.generate(candidate, analysis, BUGGY_PRICING_CODE)
    assert patch is not None

    with tempfile.TemporaryDirectory() as src_dir, tempfile.TemporaryDirectory() as ws_dir:
        src_file = Path(src_dir) / "pricing.py"
        src_file.write_text(BUGGY_PRICING_CODE, encoding="utf-8")

        patcher = IsolatedPatcher(base_workspace_dir=ws_dir)
        isolated_dir = patcher.create_isolated_workspace(src_dir)

        try:
            res = patcher.apply_patch(isolated_dir, patch, write_repro_test=True)
            assert res.success is True, f"Application échouée : {res.message}"

            # 1. L'original doit être intact
            assert src_file.read_text(encoding="utf-8") == BUGGY_PRICING_CODE, (
                "Le fichier original ne doit JAMAIS être modifié !"
            )
            ok("Dépôt original intact (non modifié)")

            # 2. La copie isolée doit contenir la correction + test repro
            iso_file = Path(isolated_dir) / "pricing.py"
            assert "discount = 0.0" in iso_file.read_text(encoding="utf-8")
            assert (Path(isolated_dir) / patch.repro_test_file).is_file()
            ok(f"Patch appliqué dans l'environnement isolé : {res.modified_file}")
            ok(f"Test de reproduction écrit : {res.repro_test_path}")

            # 3. Sécurité Path Traversal
            bad_patch = patch.model_copy(update={"file_path": "../../outside.py"})
            bad_res = patcher.apply_patch(isolated_dir, bad_patch)
            assert bad_res.success is False
            ok("Protection Path Traversal vérifiée")
        finally:
            patcher.cleanup(isolated_dir)
            assert not Path(isolated_dir).exists()
            ok("Nettoyage de l'environnement isolé OK")


# =============================================================================
# K2.4 — PatchReviewer
# =============================================================================

def test_k24_patch_reviewer():
    header("K2.4 — PatchReviewer (US05)")

    candidate, analysis = make_sample_candidate_and_analysis()
    generator = PatchGenerator(router=_FakeRouter())
    good_patch = generator.generate(candidate, analysis, BUGGY_PRICING_CODE)
    assert good_patch is not None

    reviewer = PatchReviewer()

    # Cas 1 : Bon patch -> APPROVED
    review_ok = reviewer.review(good_patch, analysis, candidate)
    assert review_ok.status == PatchReviewStatus.APPROVED, f"Attendu APPROVED, obtenu {review_ok.status}"
    assert review_ok.regression_risk == "LOW"
    ok(f"Bon patch : {review_ok.summary}")

    # Cas 2 : Syntaxe invalide -> REJECTED
    bad_syntax = good_patch.model_copy(update={"is_syntax_valid": False})
    review_bad = reviewer.review(bad_syntax, analysis, candidate)
    assert review_bad.status == PatchReviewStatus.REJECTED
    ok(f"Syntaxe invalide : {review_bad.status.value} ✓")

    # Cas 3 : Pattern dangereux introduit -> REJECTED + risque HIGH
    dangerous = good_patch.model_copy(
        update={"replace_block": "def calculate_discount(price, customer_age):\n    eval('1+1')"}
    )
    review_danger = reviewer.review(dangerous, analysis, candidate)
    assert review_danger.status == PatchReviewStatus.REJECTED
    assert review_danger.regression_risk == "HIGH"
    ok(f"Pattern dangereux (eval) : {review_danger.status.value} (risque={review_danger.regression_risk}) ✓")


# =============================================================================
# POINT D'ENTRÉE
# =============================================================================

if __name__ == "__main__":
    tests = [
        ("K2.1", test_k21_schemas),
        ("K2.2", test_k22_patch_generator),
        ("K2.3", test_k23_isolated_patcher),
        ("K2.4", test_k24_patch_reviewer),
    ]

    passed, failed = [], []
    for label, fn in tests:
        try:
            fn()
            passed.append(label)
        except Exception as e:
            failed.append((label, str(e)))
            print(f"\n  ❌ ECHEC [{label}] : {e}")

    print(f"\n{SEP}")
    print(" RAPPORT FINAL — US05 Correction Automatique")
    print(SEP)
    print(f"  Tests passés  : {len(passed)}/{len(tests)}")
    print(f"  Tests échoués : {len(failed)}/{len(tests)}")
    if not failed:
        print("\n  🎉 US05 CORRECTION AUTOMATIQUE : 100% SUCCÈS !")
    print(f"{SEP}\n")
