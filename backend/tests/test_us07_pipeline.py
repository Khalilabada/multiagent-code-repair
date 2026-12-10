"""
backend/tests/test_us07_pipeline.py
Suite de tests d'intégration US07 — RAG dynamique (mémoire des corrections validées).
Valide :
  A4.1 : Schéma RepairExperience (texte RAG, ID déterministe)
  A4.2 : Stockage ChromaDB UNIQUEMENT des corrections certifiées (Anti-Piège 3)
  A4.3 : Retriever d'expériences (similarité, filtre langage, seuil) + injection
         dans le prompt du PatchGenerator
  Chaîne réelle : US05 patch -> US06 validation ACCEPTED -> US07 mémorisation -> réutilisation

ChromaDB est créé dans un dossier temporaire (la vraie mémoire .chroma n'est pas touchée).
Aucun appel LLM : un routeur factice capture le prompt.

Responsable : Azza Jaziri
"""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    DefectType,
    DetectionSource,
    RepairExperience,
    RepairPatch,
    RepairStrategy,
    Severity,
    TaxonomyCategory,
    ValidationResult,
    ValidationVerdict,
)
from rag.dynamic_memory import DynamicRepairMemory, certification_issue
from rag.retriever import StaticRAGRetriever
from repair.patch_generator import PatchGenerator

SEP = "=" * 65
TMP_DIRS: list[str] = []


def header(title: str) -> None:
    print(f"\n{SEP}\n {title}\n{SEP}")


def ok(label: str) -> None:
    print(f"  ✅ {label}")


def new_memory() -> DynamicRepairMemory:
    tmp = tempfile.mkdtemp(prefix="us07_chroma_")
    TMP_DIRS.append(tmp)
    return DynamicRepairMemory(persist_dir=tmp)


# -----------------------------------------------------------------------------
# Jeux de données
# -----------------------------------------------------------------------------

def make_candidate(
    defect_id="DEF-001", language="python", file_path="pricing.py",
    snippet="    return price * (1 - discount)", defect_type=DefectType.RUNTIME_ERROR,
    rule="F821", description="Variable discount non initialisée si 18 <= customer_age <= 60",
) -> DefectCandidate:
    return DefectCandidate(
        id=defect_id, language=language, file_path=file_path, line_start=6, line_end=6,
        code_snippet=snippet, defect_type=defect_type, linter_rule=rule,
        description=description, evidence="test", confidence=0.9,
        detection_source=DetectionSource.HYBRID,
    )


def make_analysis(defect_id="DEF-001", root_cause="discount n'est pas initialisée avant les conditions if/elif",
                  taxonomy=TaxonomyCategory.INITIALIZATION_ERROR, cwe="CWE-457") -> DefectAnalysis:
    return DefectAnalysis(
        defect_id=defect_id, root_cause=root_cause, probable_cause="test",
        affected_function="f()", impact="crash", taxonomy=taxonomy, cwe_id=cwe,
        severity=Severity.HIGH, priority=3, confidence=0.9,
        suggested_fix="corriger", model_used="test-model",
    )


def make_patch(defect_id="DEF-001", patch_id="PATCH-001", file_path="pricing.py",
               search="def calculate_discount(price, customer_age):\n    if customer_age < 18:",
               replace="def calculate_discount(price, customer_age):\n    discount = 0.0\n    if customer_age < 18:",
               repro="from pricing import calculate_discount\n\ndef test_adult():\n    assert calculate_discount(100, 30) == 100.0\n",
               ) -> RepairPatch:
    return RepairPatch(
        patch_id=patch_id, defect_id=defect_id, file_path=file_path,
        search_block=search, replace_block=replace, explanation="Initialiser la variable par défaut.",
        strategy=RepairStrategy.GUARD_CONDITION, repro_test_code=repro,
        repro_test_file="tests/test_repro.py", model_used="fake-llm", is_syntax_valid=True,
    )


def make_validation(patch: RepairPatch, verdict=ValidationVerdict.ACCEPTED, before=False, after=True,
                    regressed: list[str] | None = None) -> ValidationResult:
    regressed = regressed or []
    return ValidationResult(
        defect_id=patch.defect_id, patch_id=patch.patch_id, verdict=verdict,
        repro_test_before=before, repro_test_after=after,
        regression_found=bool(regressed), regressed_tests=regressed,
        tests_passed_before=3, tests_passed_after=3 - len(regressed), tests_failed_after=len(regressed),
        duration_seconds=1.0,
    )


# Trois expériences de nature différente pour tester la similarité
def seed_memory(memory: DynamicRepairMemory) -> dict[str, RepairExperience]:
    cases = {
        "uninit": (
            make_candidate(),
            make_analysis(),
            make_patch(),
        ),
        "leak": (
            make_candidate(defect_id="DEF-002", file_path="io_utils.py",
                           snippet="    f = open(path)\n    data = f.read()",
                           defect_type=DefectType.RESOURCE_LEAK, rule="SIM115",
                           description="Fichier ouvert sans with : descripteur jamais fermé"),
            make_analysis(defect_id="DEF-002", root_cause="open() sans gestionnaire de contexte, le fichier n'est pas fermé",
                          taxonomy=TaxonomyCategory.RESOURCE_MANAGEMENT, cwe="CWE-772"),
            make_patch(defect_id="DEF-002", patch_id="PATCH-002", file_path="io_utils.py",
                       search="    f = open(path)\n    data = f.read()",
                       replace="    with open(path) as f:\n        data = f.read()",
                       repro="def test_closed():\n    assert True\n"),
        ),
        "js": (
            make_candidate(defect_id="DEF-003", language="javascript", file_path="cart.js",
                           snippet="let total;\nreturn total * qty;", rule="no-undef",
                           description="Variable total non initialisée avant utilisation"),
            make_analysis(defect_id="DEF-003", root_cause="total n'est pas initialisée"),
            make_patch(defect_id="DEF-003", patch_id="PATCH-003", file_path="cart.js",
                       search="let total;", replace="let total = 0;",
                       repro="test('total', () => expect(1).toBe(1));"),
        ),
    }
    stored = {}
    for key, (c, a, p) in cases.items():
        exp, msg = memory.record(c, a, p, make_validation(p))
        assert exp is not None, msg
        stored[key] = exp
    return stored


class _CapturingRouter:
    """Routeur factice : mémorise le prompt reçu et renvoie un patch JSON valide."""

    def __init__(self):
        self.prompts: list[str] = []

    def chat(self, prompt: str, system_prompt: str = "", temperature: float = 0.1):
        self.prompts.append(prompt)
        return """{
  "search_block": "def total_price(items):\\n    for item in items:",
  "replace_block": "def total_price(items):\\n    total = 0\\n    for item in items:",
  "explanation": "Initialiser total.",
  "strategy": "guard_condition",
  "confidence": 0.9,
  "repro_test_code": "from cart import total_price\\n\\ndef test_empty():\\n    assert total_price([]) == 0\\n"
}""", "fake-llm [Mock]"


NEW_SOURCE = """def total_price(items):
    for item in items:
        total = total + item
    return total
"""


def new_defect() -> tuple[DefectCandidate, DefectAnalysis]:
    """Défaut inédit, de même nature que l'expérience 'uninit' (variable non initialisée)."""
    c = make_candidate(defect_id="DEF-010", file_path="cart.py", snippet="        total = total + item",
                       description="Variable total utilisée avant d'être initialisée")
    a = make_analysis(defect_id="DEF-010", root_cause="total n'est pas initialisée avant la boucle for")
    return c, a


# =============================================================================
# A4.1 — Schéma d'expérience
# =============================================================================

def test_a41_experience_schema():
    header("A4.1 — Schéma RepairExperience")
    memory = new_memory()
    c, a, p = make_candidate(), make_analysis(), make_patch()
    exp = memory.build_experience(c, a, p, make_validation(p), repo_url="https://example.org/r.git")

    assert exp.experience_id.startswith("EXP-")
    assert exp.defect_type == DefectType.RUNTIME_ERROR and exp.cwe_id == "CWE-457"
    assert exp.root_cause == a.root_cause and exp.repro_test_code == p.repro_test_code
    assert exp.verdict == ValidationVerdict.ACCEPTED and exp.strategy == "guard_condition"
    ok(f"Expérience construite : {exp.experience_id} (défaut, cause, diff, test validé, statut)")

    text = exp.to_rag_text()
    for fragment in ("Langage: python", "F821", "CWE-457", "Cause racine", "discount = 0.0"):
        assert fragment in text, fragment
    ok("to_rag_text() contient type, règle, CWE, cause racine et correctif")

    # ID déterministe et insensible aux fins de ligne / espaces de fin
    same = DynamicRepairMemory.make_experience_id(
        "Python", "pricing.py", p.search_block.replace("\n", "  \r\n"), p.replace_block + "\n"
    )
    other = DynamicRepairMemory.make_experience_id("python", "pricing.py", p.search_block, "autre")
    assert same == exp.experience_id and other != exp.experience_id
    ok("ID déterministe (CRLF/espaces ignorés), différent pour une autre correction")


# =============================================================================
# A4.2 — Stockage des seules corrections certifiées
# =============================================================================

def test_a42_store_only_certified():
    header("A4.2 — Stockage ChromaDB des seules corrections certifiées (Anti-Piège 3)")
    memory = new_memory()
    c, a, p = make_candidate(), make_analysis(), make_patch()

    refused = {
        "REJECTED": make_validation(p, ValidationVerdict.REJECTED, after=False),
        "REGRESSION": make_validation(p, ValidationVerdict.REGRESSION, regressed=["t::a"]),
        "AUDIT_ONLY": make_validation(p, ValidationVerdict.AUDIT_ONLY),
        "ACCEPTED mais repro déjà vert avant": make_validation(p, before=True),
        "ACCEPTED mais repro rouge après": make_validation(p, after=False),
        "ACCEPTED avec régression": make_validation(p, regressed=["t::b"]),
        "validation d'un autre patch": make_validation(make_patch(patch_id="PATCH-999")),
    }
    for label, v in refused.items():
        exp, msg = memory.record(c, a, p, v)
        assert exp is None, label
        print(f"     ⛔ {label:<38} -> {msg}")
    assert memory.count() == 0
    ok(f"{len(refused)} validations non certifiées refusées, mémoire vide")

    no_repro = make_patch(repro="")
    assert certification_issue(no_repro, make_validation(no_repro)) is not None
    ok("Patch sans test de reproduction refusé")

    exp, msg = memory.record(c, a, p, make_validation(p), repo_url="https://example.org/r.git")
    assert exp is not None and memory.count() == 1
    ok(msg)

    # Rejouer la même correction (autre run, autre patch_id) -> mise à jour, pas de doublon
    p2 = make_patch(patch_id="PATCH-007")
    exp2, _ = memory.record(c, a, p2, make_validation(p2))
    assert exp2.experience_id == exp.experience_id and memory.count() == 1
    ok("Même correction rejouée : upsert, toujours 1 expérience")

    loaded = memory.get(exp.experience_id)
    assert loaded is not None and loaded.replace_block == p.replace_block
    assert loaded.repo_url == "https://example.org/r.git"
    assert loaded.validation_count == 2 and loaded.created_at == exp.created_at
    ok("Relecture : expérience reconstruite, provenance conservée, revalidée 2 fois")

    bad = exp.model_copy(update={"verdict": ValidationVerdict.REJECTED})
    try:
        memory.store(bad)
        raise AssertionError("store() aurait dû refuser une expérience non ACCEPTED")
    except ValueError:
        ok("store() refuse toute expérience non ACCEPTED (garde-fou en écriture)")

    # Persistance : une nouvelle instance sur le même dossier retrouve l'expérience
    reopened = DynamicRepairMemory(persist_dir=str(memory.persist_dir))
    assert reopened.count() == 1
    ok("Persistance sur disque vérifiée (nouvelle instance)")


# =============================================================================
# A4.3 — Retriever d'expériences
# =============================================================================

def test_a43_retriever():
    header("A4.3 — Retriever d'expériences similaires")
    memory = new_memory()
    stored = seed_memory(memory)
    assert memory.count() == 3

    c, a = new_defect()
    hits = memory.retrieve_for_defect(c, a, n_results=3, max_distance=10.0)
    assert hits, "aucune expérience retrouvée"
    ids = [e.experience_id for e, _ in hits]
    assert ids[0] == stored["uninit"].experience_id, ids
    ok(f"Défaut 'variable non initialisée' -> meilleure expérience : {ids[0]} (dist={hits[0][1]:.3f})")

    assert stored["js"].experience_id not in ids
    ok("Filtre langage : l'expérience JavaScript n'est jamais proposée pour du Python")

    js_hits = memory.retrieve_for_defect(
        make_candidate(defect_id="DEF-020", language="javascript", file_path="a.js",
                       snippet="let count;\ncount++;", rule="no-undef",
                       description="Variable count non initialisée"),
        make_analysis(defect_id="DEF-020", root_cause="count n'est pas initialisée"),
        max_distance=10.0,
    )
    assert [e.experience_id for e, _ in js_hits] == [stored["js"].experience_id]
    ok("Requête JavaScript -> seule l'expérience JavaScript")

    assert memory.retrieve_for_defect(c, a, max_distance=0.0) == []
    ok("Seuil de distance : rien n'est injecté si aucune expérience n'est assez proche")

    assert len(memory.retrieve_for_defect(c, a, n_results=1, max_distance=10.0)) == 1
    ok("top-k respecté")

    context = DynamicRepairMemory.format_context_for_prompt(hits[:1])
    assert "EXPÉRIENCE VALIDÉE 1" in context and "discount = 0.0" in context and "def test_adult" in context
    assert DynamicRepairMemory.format_context_for_prompt([]) == ""
    ok("Contexte few-shot formaté (défaut, cause, correctif, test validé)")


def test_a43_patch_generator_injection():
    header("A4.3 — Injection des expériences dans le prompt du PatchGenerator")
    memory = new_memory()
    stored = seed_memory(memory)
    static = StaticRAGRetriever(persist_dir=str(memory.persist_dir))  # base statique vide
    c, a = new_defect()

    router = _CapturingRouter()
    gen = PatchGenerator(retriever=static, router=router, memory=memory, use_dynamic_rag=True)
    # seuil large pour un test indépendant du modèle d'embedding
    original = memory.retrieve_for_defect
    memory.retrieve_for_defect = lambda cand, an: original(cand, an, max_distance=10.0)

    patch = gen.generate(c, a, NEW_SOURCE)
    assert patch is not None
    prompt = router.prompts[-1]
    assert "CORRECTIONS DÉJÀ VALIDÉES" in prompt and stored["uninit"].experience_id in prompt
    assert stored["uninit"].experience_id in patch.experiences_used
    ok(f"Prompt enrichi, patch.experiences_used = {patch.experiences_used}")

    router_off = _CapturingRouter()
    gen_off = PatchGenerator(retriever=static, router=router_off, use_dynamic_rag=False)
    patch_off = gen_off.generate(c, a, NEW_SOURCE)
    assert gen_off.memory is None and "CORRECTIONS DÉJÀ VALIDÉES" not in router_off.prompts[-1]
    assert patch_off is not None and patch_off.experiences_used == []
    ok("RAG dynamique désactivé (ablation F1.4) : prompt sans expérience")

    empty = new_memory()
    router_empty = _CapturingRouter()
    PatchGenerator(retriever=static, router=router_empty, memory=empty, use_dynamic_rag=True).generate(c, a, NEW_SOURCE)
    assert "CORRECTIONS DÉJÀ VALIDÉES" not in router_empty.prompts[-1]
    ok("Mémoire vide : aucune section ajoutée au prompt")


# =============================================================================
# Chaîne réelle US06 -> US07
# =============================================================================

def test_a42_real_validation_chain():
    header("Chaîne réelle : validation US06 (sandbox) -> mémorisation US07")
    from tests.test_us06_pipeline import GOOD_FIX, NO_FIX, make_patch as us06_patch, make_repo, make_runner
    from validation.validation_agent import ValidationAgent

    memory = new_memory()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = make_repo(root)
        agent = ValidationAgent(runner=make_runner(), workspace_dir=str(root / "ws"))
        baseline = agent.compute_baseline(str(repo))
        try:
            c, a = make_candidate(), make_analysis()
            bad = us06_patch(NO_FIX, patch_id="PATCH-002")
            v_bad = agent.validate(str(repo), bad, baseline)
            exp_bad, msg_bad = memory.record(c, a, bad, v_bad)
            assert v_bad.verdict == ValidationVerdict.REJECTED and exp_bad is None
            ok(f"Patch {v_bad.verdict.value} -> {msg_bad}")

            good = us06_patch(GOOD_FIX)
            v_good = agent.validate(str(repo), good, baseline)
            exp, msg = memory.record(c, a, good, v_good)
            assert v_good.verdict == ValidationVerdict.ACCEPTED and exp is not None, v_good.reason
            assert memory.count() == 1
            ok(f"Patch {v_good.verdict.value} ({v_good.tests_passed_after} tests verts) -> {msg}")
        finally:
            agent.release(baseline)


if __name__ == "__main__":
    tests = [
        ("A4.1", test_a41_experience_schema),
        ("A4.2", test_a42_store_only_certified),
        ("A4.3", test_a43_retriever),
        ("A4.3bis", test_a43_patch_generator_injection),
        ("US06->US07", test_a42_real_validation_chain),
    ]
    passed = 0
    try:
        for label, fn in tests:
            try:
                fn()
                passed += 1
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"\n  ❌ ECHEC [{label}] : {e!r}")
    finally:
        for d in TMP_DIRS:
            shutil.rmtree(d, ignore_errors=True)
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US07 RAG DYNAMIQUE : 100% SUCCÈS !")
    print(SEP)
    sys.exit(0 if passed == len(tests) else 1)
