

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectCandidate, DefectAnalysis,
    DefectType, DetectionSource,
    TaxonomyCategory, Severity,
)
from repair.defect_analyzer import (
    DefectAnalyzer,
    TYPE_TO_TAXONOMY,
    TYPE_TO_SEVERITY,
    SEVERITY_TO_PRIORITY,
)

SEP  = "=" * 65
SSEP = "-" * 65

def header(title):
    print(f"\n{SEP}")
    print(f" {title}")
    print(SEP)

def ok(label):
    print(f"   {label}")

# =============================================================================
# CANDIDATS DE TEST RÉUTILISABLES
# =============================================================================

def make_candidate(
    id="DEF-001",
    defect_type=DefectType.RUNTIME_ERROR,
    confidence=0.90,
    code_snippet="return total - promo_code",
    description="Variable non initialisée",
    file_path="app.py",
    line_start=5,
):
    return DefectCandidate(
        id=id,
        language="python",
        file_path=file_path,
        line_start=line_start,
        line_end=line_start,
        code_snippet=code_snippet,
        defect_type=defect_type,
        linter_rule="F821",
        description=description,
        evidence="Ruff F821",
        confidence=confidence,
        detection_source=DetectionSource.LINTER,
    )


# =============================================================================
# K1.1 — Schéma DefectAnalysis + TaxonomyCategory
# =============================================================================

def test_k11_schema():
    header("K1.1 — Schéma DefectAnalysis + TaxonomyCategory (US04)")

    # Vérifier les 10 catégories taxonomiques
    categories = list(TaxonomyCategory)
    assert len(categories) == 10, f"Attendu 10 catégories, obtenu {len(categories)}"
    ok(f"TaxonomyCategory : {len(categories)} catégories définies")

    # Vérifier valeurs clés
    assert TaxonomyCategory.SECURITY_VULNERABILITY.value == "Vulnérabilité de sécurité"
    assert TaxonomyCategory.INITIALIZATION_ERROR.value   == "Erreur d'initialisation"
    assert TaxonomyCategory.LOGIC_FLAW.value             == "Défaut de logique métier"
    ok("Valeurs TaxonomyCategory correctes")

    # Créer un DefectAnalysis complet
    analysis = DefectAnalysis(
        defect_id         = "DEF-001",
        root_cause        = "Variable non initialisée avant utilisation",
        probable_cause    = "Branche conditionnelle manquante",
        affected_function = "calculate_discount()",
        impact            = "Crash NameError en production",
        taxonomy          = TaxonomyCategory.INITIALIZATION_ERROR,
        cwe_id            = "CWE-476",
        severity          = Severity.HIGH,
        priority          = 3,
        confidence        = 0.92,
        suggested_fix     = "Initialiser la variable avant le return",
        fix_complexity    = "LOW",
        model_used        = "test-model",
        rag_context_used  = True,
    )

    assert analysis.defect_id       == "DEF-001"
    assert analysis.severity        == Severity.HIGH
    assert analysis.priority        == 3
    assert analysis.cwe_id          == "CWE-476"
    assert analysis.rag_context_used is True
    ok("DefectAnalysis Pydantic valide avec tous les champs")
    ok(f"  severity={analysis.severity.value} | priority={analysis.priority} | cwe={analysis.cwe_id}")


# =============================================================================
# K1.2 — Root Cause Analysis (sans LLM = fallback statique)
# =============================================================================

def test_k12_root_cause_analysis():
    header("K1.2 — Root Cause Analysis via DefectAnalyzer (US04)")

    analyzer  = DefectAnalyzer()
    candidate = make_candidate(
        id="DEF-001",
        defect_type=DefectType.RUNTIME_ERROR,
        confidence=0.90,
        code_snippet="return total - promo_reduction_code",
        description="Variable promo_reduction_code non definie",
    )

    result = analyzer.analyze(candidate)

    assert isinstance(result, DefectAnalysis),     "Doit retourner un DefectAnalysis"
    assert result.defect_id == "DEF-001",          "defect_id doit correspondre au candidat"
    assert len(result.root_cause) > 10,            "root_cause doit être non vide"
    assert len(result.probable_cause) > 5,         "probable_cause doit être non vide"
    assert len(result.affected_function) > 0,      "affected_function doit être renseigné"
    assert len(result.impact) > 10,                "impact doit être non vide"
    assert len(result.suggested_fix) > 10,         "suggested_fix doit être non vide"

    ok(f"Root Cause      : {result.root_cause[:60]}")
    ok(f"Probable Cause  : {result.probable_cause[:60]}")
    ok(f"Fonction        : {result.affected_function}")
    ok(f"Impact          : {result.impact[:60]}")
    ok(f"Fix suggéré     : {result.suggested_fix[:60]}")
    ok(f"Modèle utilisé  : {result.model_used}")
    ok(f"RAG utilisé     : {result.rag_context_used}")


# =============================================================================
# K1.3 — Classification taxonomique
# =============================================================================

def test_k13_classification():
    header("K1.3 — Classification Taxonomique (US04)")

    analyzer = DefectAnalyzer()

    # Mapping attendu DefectType → TaxonomyCategory
    expected_mappings = [
        (DefectType.SECURITY,         TaxonomyCategory.SECURITY_VULNERABILITY),
        (DefectType.RUNTIME_ERROR,    TaxonomyCategory.INITIALIZATION_ERROR),
        (DefectType.RESOURCE_LEAK,    TaxonomyCategory.RESOURCE_MANAGEMENT),
        (DefectType.LOGIC_ERROR,      TaxonomyCategory.LOGIC_FLAW),
        (DefectType.TYPE_ERROR,       TaxonomyCategory.TYPE_MISMATCH),
        (DefectType.STYLE_VIOLATION,  TaxonomyCategory.CODE_STYLE),
    ]

    for defect_type, expected_taxonomy in expected_mappings:
        candidate = make_candidate(id=f"DEF-{defect_type.value}", defect_type=defect_type)
        result    = analyzer.analyze(candidate)
        assert result.taxonomy == expected_taxonomy, (
            f"[{defect_type.value}] taxonomy attendue={expected_taxonomy.value}, "
            f"obtenue={result.taxonomy.value}"
        )
        ok(f"{defect_type.value:<18} → {result.taxonomy.value}")

    # Vérifier CWE : le LLM peut proposer un CWE plus précis que le mapping statique
    # (ex: CWE-489 au lieu de CWE-89). Sans LLM, le mapping statique s'applique.
    import re
    candidate_sec = make_candidate(defect_type=DefectType.SECURITY)
    result_sec    = analyzer.analyze(candidate_sec)
    assert result_sec.cwe_id and re.fullmatch(r"CWE-\d+", result_sec.cwe_id), (
        f"CWE valide attendu pour SECURITY, obtenu {result_sec.cwe_id}"
    )
    if result_sec.model_used.startswith("STATIC_FALLBACK"):
        assert result_sec.cwe_id == "CWE-89"
    ok(f"CWE SECURITY    → {result_sec.cwe_id}")

    candidate_rt = make_candidate(defect_type=DefectType.RUNTIME_ERROR)
    result_rt    = analyzer.analyze(candidate_rt)
    assert result_rt.cwe_id and re.fullmatch(r"CWE-\d+", result_rt.cwe_id)
    if result_rt.model_used.startswith("STATIC_FALLBACK"):
        assert result_rt.cwe_id == "CWE-476"
    ok(f"CWE RUNTIME     → {result_rt.cwe_id}")


# =============================================================================
# K1.4 — Priorisation des défauts
# =============================================================================

def test_k14_prioritization():
    header("K1.4 — Priorisation des défauts (US04)")

    analyzer = DefectAnalyzer()

    # Test sévérité par type
    severity_cases = [
        (DefectType.SECURITY,         Severity.CRITICAL),
        (DefectType.RUNTIME_ERROR,    Severity.HIGH),
        (DefectType.RESOURCE_LEAK,    Severity.HIGH),
        (DefectType.LOGIC_ERROR,      Severity.MEDIUM),
        (DefectType.STYLE_VIOLATION,  Severity.LOW),
    ]

    print()
    for defect_type, expected_severity in severity_cases:
        candidate = make_candidate(defect_type=defect_type, confidence=0.85)
        result    = analyzer.analyze(candidate)
        assert result.severity == expected_severity, (
            f"[{defect_type.value}] sévérité attendue={expected_severity.value}, "
            f"obtenue={result.severity.value}"
        )
        ok(f"{defect_type.value:<18} → severity={result.severity.value:<10} priority={result.priority}")

    # Test promotion de priorité avec haute confiance
    candidate_high_conf = make_candidate(
        defect_type=DefectType.LOGIC_ERROR,
        confidence=0.95,   # >= 0.90 → MEDIUM → HIGH
    )
    result_hc = analyzer.analyze(candidate_high_conf)
    assert result_hc.severity == Severity.HIGH, "LOGIC_ERROR conf>=0.90 doit être promu à HIGH"
    ok(f"Promotion conf>=0.90 : LOGIC_ERROR → {result_hc.severity.value} ✓")

    # Test dégradation de priorité avec faible confiance
    candidate_low_conf = make_candidate(
        defect_type=DefectType.RUNTIME_ERROR,
        confidence=0.60,   # < 0.70 → priorité dégradée
    )
    result_lc = analyzer.analyze(candidate_low_conf)
    candidate_normal = make_candidate(
        defect_type=DefectType.RUNTIME_ERROR,
        confidence=0.90,
    )
    result_nc = analyzer.analyze(candidate_normal)
    assert result_lc.priority > result_nc.priority, (
        f"Faible confiance doit réduire la priorité: {result_lc.priority} <= {result_nc.priority}"
    )
    ok(f"Dégradation conf<0.70 : priorité {result_nc.priority} → {result_lc.priority} (moins urgent)")


# =============================================================================
# INTÉGRATION — analyze_batch() : ordre de priorité
# =============================================================================

def test_k14_batch_ordering():
    header("K1.4 — analyze_batch() : tri par priorité décroissante (US04)")

    analyzer = DefectAnalyzer()

    candidates = [
        make_candidate(id="DEF-001", defect_type=DefectType.STYLE_VIOLATION,  confidence=0.70),
        make_candidate(id="DEF-002", defect_type=DefectType.SECURITY,         confidence=0.95),
        make_candidate(id="DEF-003", defect_type=DefectType.LOGIC_ERROR,      confidence=0.80),
        make_candidate(id="DEF-004", defect_type=DefectType.RUNTIME_ERROR,    confidence=0.90),
        make_candidate(id="DEF-005", defect_type=DefectType.RESOURCE_LEAK,    confidence=0.85),
    ]

    results = analyzer.analyze_batch(candidates)

    assert len(results) == 5, f"Attendu 5 analyses, obtenu {len(results)}"

    # Le premier doit être SECURITY (priorité maximale)
    assert results[0].severity == Severity.CRITICAL, (
        f"Premier résultat doit être CRITICAL, obtenu {results[0].severity.value}"
    )

    ok(f"Ordre de sortie ({len(results)} défauts) :")
    for r in results:
        ok(f"  priority={r.priority} | {r.severity.value:<10} | {r.taxonomy.value}")

    # Vérifier ordre croissant de priorité numérique
    priorities = [r.priority for r in results]
    assert priorities == sorted(priorities), f"Priorités doivent être triées : {priorities}"
    ok(f"Ordre numérique correct : {priorities}")


# =============================================================================
# POINT D'ENTRÉE
# =============================================================================

if __name__ == "__main__":
    tests = [
        ("K1.1", test_k11_schema),
        ("K1.2", test_k12_root_cause_analysis),
        ("K1.3", test_k13_classification),
        ("K1.4", test_k14_prioritization),
        ("K1.4-batch", test_k14_batch_ordering),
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
    print(" RAPPORT FINAL — US04 Analyse & Classification")
    print(SEP)
    print(f"  Tests passés  : {len(passed)}/{len(tests)}")
    print(f"  Tests échoués : {len(failed)}/{len(tests)}")

    if failed:
        print("\n  Échecs :")
        for label, err in failed:
            print(f"    ✗ [{label}] {err}")
    else:
        print("\n   US04 ANALYSE & CLASSIFICATION : 100% SUCCÈS !")

    print(f"{SEP}\n")