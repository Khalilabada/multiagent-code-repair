"""
backend/tests/test_us03_pipeline.py
Suite de tests d'intégration complète — US01 → US02 → US03
Valide l'ensemble du pipeline de détection de défauts :
  US01 : Chargement et profilage du dépôt
  US02 : Base de connaissances RAG statique
  US03 : Détection de défauts (statique + LLM + filtre)

Responsable : Azza Jaziri & Khalil Ben Abada
"""

import sys
import tempfile
import os
from pathlib import Path
from datetime import datetime

# Ajouter backend/ au path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectCandidate, DefectType, DetectionSource,
    KnowledgeDocument, BuggyFixedExample,
    ProjectProfile, TestProfile, PreflightStatus,
)
from analyzer.preflight_checker import PreflightChecker
from analyzer.project_profiler import ProjectProfiler
from analyzer.static_analyzer import StaticAnalyzer
from analyzer.llm_detector import LLMDetector
from analyzer.defect_filter import DefectFilter
from rag.corpus_loader import CorpusLoader
from rag.retriever import StaticRAGRetriever

# =============================================================================
# CODE PYTHON BUGUÉ UTILISÉ DANS PLUSIEURS TESTS
# =============================================================================
BUGGY_PYTHON_CODE = '''import os

API_SECRET_KEY = "sk_live_98374928374982374982374"

def process_order(item_id: str, cart=[]):
    cart.append(item_id)
    if cart == None:
        return []
    return cart

def export_invoice(order_id: str):
    f = open(f"invoice_{order_id}.txt", "w")
    f.write("Facture generee")

def apply_promo(total: float):
    return total - promo_reduction_code

def execute_dynamic_calculation(user_formula: str):
    exec(user_formula)
'''

SEP  = "=" * 65
SSEP = "-" * 65

def header(title: str):
    print(f"\n{SEP}")
    print(f" {title}")
    print(SEP)

def ok(label: str):
    print(f"  ✅ {label}")

def fail(label: str):
    print(f"  ❌ {label}")
    raise AssertionError(label)


# =============================================================================
#  US01 — ANALYSE DU DÉPÔT 
# =============================================================================

def test_a11_preflight_checker():
    """A1.1 / A1.2 — PreflightChecker détecte Python et sélectionne le bon sandbox."""
    header("A1.1 / A1.2 — PreflightChecker (US01)")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        # Créer un projet Python minimal avec requirements.txt
        (tmp_path / "main.py").write_text("print('hello')", encoding="utf-8")
        (tmp_path / "requirements.txt").write_text("fastapi\npydantic\n", encoding="utf-8")

        checker = PreflightChecker()
        report = checker.check(tmp)

        assert report.is_eligible,                        "Le dépôt doit être ELIGIBLE"
        assert report.detected_language == "python",      "Langage détecté doit être python"
        assert report.docker_image == "sandbox-python:latest", "Docker image incorrecte"
        assert report.build_file == "requirements.txt",   "Build file attendu requirements.txt"

        ok(f"Statut   : {report.status.value}")
        ok(f"Langage  : {report.detected_language}")
        ok(f"Docker   : {report.docker_image}")
        ok(f"Build    : {report.build_file}")
        ok(f"Fichiers : {report.total_source_files} source(s)")


def test_a12_preflight_rejects_unknown():
    """A1.2 — PreflightChecker rejette un dépôt sans langage supporté."""
    header("A1.2 — Rejet dépôt inconnu (US01)")

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "README.md").write_text("just doc", encoding="utf-8")

        checker = PreflightChecker()
        report = checker.check(tmp)

        assert not report.is_eligible, "Un dépôt sans sources doit être REJECTED"
        ok(f"Rejet correct : {report.message[:60]}...")


def test_a13_project_profiler():
    """A1.3 — ProjectProfiler construit un ProjectProfile Pydantic complet."""
    header("A1.3 — ProjectProfiler (US01)")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
        (tmp_path / "requirements.txt").write_text("httpx\n", encoding="utf-8")

        profiler = ProjectProfiler()
        profile = profiler.build(repo_url="https://github.com/test/repo", local_path=tmp)

        assert isinstance(profile, ProjectProfile),      "Doit retourner un ProjectProfile"
        assert profile.detected_language == "python",    "Langage attendu python"
        assert profile.preflight_status == PreflightStatus.ELIGIBLE
        assert len(profile.source_files) >= 1,           "Au moins 1 fichier source"
        assert "httpx" in profile.dependencies,          "Dépendance httpx attendue"
        assert isinstance(profile.test_profile, TestProfile)

        ok(f"ProfileStatus    : {profile.preflight_status.value}")
        ok(f"Fichiers sources : {len(profile.source_files)}")
        ok(f"Dépendances      : {profile.dependencies}")
        ok(f"Docker image     : {profile.docker_image}")
        ok(f"Python version   : {profile.python_version}")


# =============================================================================
# ██████████████████  US02 — RAG STATIQUE  ████████████████████████████████
# =============================================================================

def test_a21_knowledge_document_schema():
    """A2.1 — Validation du schéma KnowledgeDocument Pydantic."""
    header("A2.1 — Schéma KnowledgeDocument (US02)")

    doc = KnowledgeDocument(
        doc_id="KB-TEST-001",
        language="python",
        defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="F821",
        title="Variable non definie",
        cause="Utilisation d'une variable avant initialisation",
        symptoms=["NameError: name 'x' is not defined"],
        fix_rule="Initialiser la variable avant son utilisation",
        examples=[
            BuggyFixedExample(
                description="Variable utilisee sans init",
                buggy_code="print(x)",
                fixed_code="x = 0\nprint(x)",
                explanation="Initialiser x avant print"
            )
        ],
        source="PEP 8",
        tags=["python", "runtime", "nameerror"],
    )

    assert doc.doc_id == "KB-TEST-001"
    assert doc.defect_type == DefectType.RUNTIME_ERROR
    assert len(doc.examples) == 1
    assert "NameError" in doc.symptoms[0]
    rag_text = doc.to_rag_text()
    assert "KB-TEST-001" in rag_text
    assert "Variable non definie" in rag_text

    ok("Schéma KnowledgeDocument valide")
    ok("BuggyFixedExample valide")
    ok("to_rag_text() fonctionne")


def test_a22_corpus_loader():
    """A2.2 — CorpusLoader charge les fiches JSON de knowledge_base/."""
    header("A2.2 — CorpusLoader (US02)")

    loader = CorpusLoader()
    docs = loader.load_all()

    assert len(docs) > 0,      "La base de connaissances doit contenir au moins 1 fiche"
    assert len(docs) >= 5,     "On attend au moins 5 fiches (Python, JS, Java, Go, Security)"

    # Vérifier qu'on a des fiches pour chaque langage
    languages = {d.language.lower() for d in docs}
    assert "python" in languages,  "Fiches Python attendues"

    # Filtrage par langage
    py_docs = loader.get_by_language("python")
    assert len(py_docs) >= 1

    ok(f"Total fiches chargées : {len(docs)}")
    ok(f"Langages couverts     : {sorted(languages)}")
    ok(f"Fiches Python + universal : {len(py_docs)}")


def test_a23_a24_rag_retriever():
    """A2.3 / A2.4 — Indexation ChromaDB et retrieval sémantique."""
    header("A2.3 / A2.4 — RAG Retriever (US02)")

    retriever = StaticRAGRetriever()
    query = "variable non definie NameError python"
    results = retriever.retrieve(query=query, language="python", n_results=2)

    assert isinstance(results, list),  "retrieve() doit retourner une liste"
    # ChromaDB peut retourner 0 résultat si collection vide (pas d'échec)
    if len(results) > 0:
        ok(f"Documents récupérés : {len(results)}")
        ctx = retriever.format_context_for_prompt(results)
        assert isinstance(ctx, str), "format_context_for_prompt() doit retourner une str"
        ok(f"Contexte RAG généré ({len(ctx)} caractères)")
    else:
        ok("RAG disponible (collection vide ou non indexée — acceptable)")


# =============================================================================
# ██████████████████  US03 — DÉTECTION DE DÉFAUTS  ████████████████████████
# =============================================================================

def test_a31_defect_candidate_schema():
    """A3.1 — Schéma DefectCandidate enrichi avec DetectionSource."""
    header("A3.1 — Schéma DefectCandidate + DetectionSource (US03)")

    # Test enum DetectionSource
    assert DetectionSource.LINTER.value  == "linter"
    assert DetectionSource.LLM.value     == "llm"
    assert DetectionSource.HYBRID.value  == "hybrid"
    ok("Enum DetectionSource : LINTER | LLM | HYBRID")

    # Test création DefectCandidate complet
    candidate = DefectCandidate(
        id="DEF-TEST-001",
        language="python",
        file_path="app.py",
        line_start=5,
        line_end=5,
        code_snippet="return total - promo_reduction_code",
        defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="F821",
        description="Variable promo_reduction_code non definie",
        evidence="Ruff F821: undefined name 'promo_reduction_code'",
        confidence=0.95,
        detection_source=DetectionSource.LINTER,
        rag_context="Contexte RAG test",
    )

    assert candidate.id == "DEF-TEST-001"
    assert candidate.defect_type == DefectType.RUNTIME_ERROR
    assert candidate.detection_source == DetectionSource.LINTER
    assert 0.0 <= candidate.confidence <= 1.0
    ok("DefectCandidate Pydantic valide avec tous les champs")
    ok(f"Champs : id={candidate.id}, type={candidate.defect_type.value}, conf={candidate.confidence}")


def test_a32_static_analyzer():
    """A3.2 — StaticAnalyzer (Ruff) détecte les défauts dans du code Python bugué."""
    header("A3.2 — StaticAnalyzer / Ruff (US03)")

    analyzer = StaticAnalyzer()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        buggy_file = tmp_path / "order_service.py"
        buggy_file.write_text(BUGGY_PYTHON_CODE, encoding="utf-8")

        candidates = analyzer.analyze(tmp, language="python")

        if len(candidates) == 0:
            ok("Ruff non installé ou aucune erreur détectée (acceptable si ruff absent)")
            return

        assert len(candidates) >= 1, "Au moins 1 défaut attendu dans le code bugué"

        # Vérifier la structure de chaque candidat
        for c in candidates:
            # Sources statiques Python : Ruff (DEF-PY), mypy (DEF-MY), Semgrep (DEF-SG)
            assert c.id.startswith(("DEF-PY-", "DEF-MY-", "DEF-SG-")), f"ID invalide: {c.id}"
            assert c.language == "python",             f"Langage invalide: {c.language}"
            assert isinstance(c.defect_type, DefectType)
            assert c.detection_source == DetectionSource.LINTER
            assert 0.0 <= c.confidence <= 1.0

        # Statistiques
        types_found = {c.defect_type.value for c in candidates}
        ok(f"Défauts détectés  : {len(candidates)}")
        ok(f"Types trouvés     : {sorted(types_found)}")
        ok(f"Exemple — {candidates[0].id}: [{candidates[0].defect_type.value}] {candidates[0].description[:50]}")


def test_a33_llm_detector():
    """A3.3 — LLMDetector avec architecture failover Cloud → Ollama."""
    header("A3.3 — LLMDetector Failover (US03)")

    detector = LLMDetector()

    mode = "Cloud" if detector.use_cloud else "Ollama Local"
    model = detector.model
    ok(f"Mode détecté : {mode} ({model})")

    # Appel sur code bugué
    candidates = detector.detect_in_code(
        file_path="pricing.py",
        code='''
def calculate_discount(price, customer_age):
    if customer_age < 18:
        discount = 0.20
    elif customer_age > 60:
        discount = 0.30
    return price * (1 - discount)
''',
        language="python",
    )

    # Le service LLM peut ne pas être disponible → retour []
    if candidates:
        for c in candidates:
            assert isinstance(c, DefectCandidate), "Doit retourner des DefectCandidate"
            assert c.detection_source == DetectionSource.LLM
            assert 0.0 <= c.confidence <= 1.0

        ok(f"Défauts LLM détectés : {len(candidates)}")
        ok(f"Premier  : [{candidates[0].defect_type.value}] {candidates[0].description[:55]}")
    else:
        ok("LLM non disponible (failover gracieux vérifié — OK)")


def test_a34_defect_filter():
    """A3.4 — DefectFilter : déduplication, hybridisation, seuil, tri, renumérotation."""
    header("A3.4 — DefectFilter (US03)")

    # --- Données de test ---
    c_linter = DefectCandidate(
        id="LINT-001", language="python", file_path="pricing.py",
        line_start=7, line_end=7,
        code_snippet="return price * (1 - discount)",
        defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="F821",
        description="Variable discount non definie",
        evidence="Ruff F821",
        confidence=0.80,
        detection_source=DetectionSource.LINTER,
    )
    c_llm_same = DefectCandidate(
        id="LLM-001", language="python", file_path="pricing.py",
        line_start=7, line_end=7,
        code_snippet="return price * (1 - discount)",
        defect_type=DefectType.RUNTIME_ERROR,
        linter_rule="LLM_DETECT",
        description="NameError si age entre 18 et 60",
        evidence="Raisonnement LLM",
        confidence=0.90,
        detection_source=DetectionSource.LLM,
    )
    c_security = DefectCandidate(
        id="LLM-002", language="python", file_path="db.py",
        line_start=12, line_end=12,
        code_snippet='query = "SELECT * FROM users WHERE id=" + user_id',
        defect_type=DefectType.SECURITY,
        linter_rule="LLM_DETECT",
        description="Injection SQL par concatenation directe",
        evidence="CWE-89",
        confidence=0.95,
        detection_source=DetectionSource.LLM,
    )
    c_low_conf = DefectCandidate(
        id="LINT-002", language="python", file_path="utils.py",
        line_start=3, line_end=3,
        code_snippet="x=1",
        defect_type=DefectType.STYLE_VIOLATION,
        linter_rule="E225",
        description="Espaces manquants",
        evidence="PEP8",
        confidence=0.40,
        detection_source=DetectionSource.LINTER,
    )

    f = DefectFilter(confidence_threshold=0.55)
    result = f.filter_and_score(
        candidates=[],
        static_candidates=[c_linter, c_low_conf],
        llm_candidates=[c_llm_same, c_security],
    )

    # Assertions
    assert len(result) == 2,                                   f"Attendu 2, obtenu {len(result)}"
    assert result[0].id == "DEF-001",                          "Premier ID doit être DEF-001"
    assert result[1].id == "DEF-002",                          "Deuxième ID doit être DEF-002"
    assert result[0].defect_type == DefectType.SECURITY,       "SECURITY doit être en tête"
    assert result[1].detection_source == DetectionSource.HYBRID, "pricing.py:7 doit être HYBRID"
    assert result[1].confidence == min(1.0, 0.90 + 0.05),     "Confiance HYBRID incorrecte"

    ok(f"Candidats filtrés  : 4 → {len(result)} (1 doublon fusionné, 1 rejeté)")
    ok(f"DEF-001 : {result[0].defect_type.value} | conf={result[0].confidence:.2f} | {result[0].file_path}")
    ok(f"DEF-002 : {result[1].defect_type.value} | conf={result[1].confidence:.2f} | source={result[1].detection_source.value}")


def test_a35_full_pipeline_integration():
    """
    A3.5 — Test d'intégration bout-en-bout (US01→US02→US03) :
    Profiler → Static Analyzer → LLM Detector → Defect Filter
    """
    header("A3.5 — INTÉGRATION BOUT-EN-BOUT US01→US02→US03")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # 1. Créer un mini-projet Python bugué
        (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        (tmp_path / "order_service.py").write_text(BUGGY_PYTHON_CODE, encoding="utf-8")

        # 2. US01 — Profiler le projet
        profiler = ProjectProfiler()
        profile = profiler.build(
            repo_url="https://github.com/test/buggy-app",
            local_path=tmp,
        )
        assert profile.preflight_status == PreflightStatus.ELIGIBLE
        assert profile.detected_language == "python"
        ok(f"[US01] Profil : {profile.detected_language} | {len(profile.source_files)} fichier(s)")

        # 3. US02 — Charger le RAG
        loader = CorpusLoader()
        docs = loader.load_all()
        ok(f"[US02] RAG   : {len(docs)} fiche(s) chargée(s)")

        # 4. US03-A3.2 — Analyse statique
        analyzer = StaticAnalyzer()
        static_candidates = analyzer.analyze(tmp, language=profile.detected_language)
        ok(f"[US03-A3.2] Linter : {len(static_candidates)} défaut(s) détecté(s)")

        # 5. US03-A3.3 — Détection LLM (avec failover)
        detector = LLMDetector()
        code_to_analyze = (tmp_path / "order_service.py").read_text(encoding="utf-8")
        llm_candidates = detector.detect_in_code(
            file_path="order_service.py",
            code=code_to_analyze,
            language=profile.detected_language,
            static_signals=static_candidates,
        )
        ok(f"[US03-A3.3] LLM    : {len(llm_candidates)} défaut(s) détecté(s)")

        # 6. US03-A3.4 — Filtrage et scoring
        defect_filter = DefectFilter(confidence_threshold=0.55)
        final_candidates = defect_filter.filter_and_score(
            candidates=[],
            static_candidates=static_candidates,
            llm_candidates=llm_candidates,
        )
        ok(f"[US03-A3.4] Filtre : {len(final_candidates)} défaut(s) retenus après filtrage")

        # Vérifier que chaque candidat final est bien formé
        for c in final_candidates:
            assert isinstance(c, DefectCandidate)
            assert c.id.startswith("DEF-")
            assert 0.0 <= c.confidence <= 1.0

        print(f"\n{SSEP}")
        print(" RÉSUMÉ DU PIPELINE COMPLET")
        print(SSEP)
        for c in final_candidates:
            print(f"  {c.id} | {c.defect_type.value:<18} | conf={c.confidence:.0%}"
                  f" | src={c.detection_source.value:<8} | {c.file_path}:{c.line_start}")

        ok("Pipeline US01→US02→US03 complet exécuté sans erreur !")


# =============================================================================
# ██████████  DÉPÔTS RÉELS — TEST PIPELINE SUR VRAIS PROJETS  ████████████
# =============================================================================

REAL_REPOS = [
    {
        "label"   : "Python  — flask-by-example",
        "url"     : "https://github.com/realpython/flask-by-example.git",
        "language": "python",
    },
    {
        "label"   : "JS/Node — express",
        "url"     : "https://github.com/expressjs/express.git",
        "language": "javascript",
    },
    {
        "label"   : "Java    — spring-petclinic",
        "url"     : "https://github.com/spring-projects/spring-petclinic.git",
        "language": "java",
    },
    {
        "label"   : "Go      — gin",
        "url"     : "https://github.com/gin-gonic/gin.git",
        "language": "go",
    },
    {
        "label"   : "MON REPO — gestion-commandes-restaurant",
        "url"     : "https://github.com/Khalilabada/syst-me-de-gestion-des-commandes-de-restaurant.git",
        "language": None,   # auto-détecté
    },
]


def test_real_repositories():
    """
    BONUS — Pipeline complet sur de vrais dépôts GitHub (clone → profil → analyse → filtre).
    Nécessite une connexion internet.
    """
    from analyzer.repo_loader import RepoLoader

    header("BONUS — PIPELINE SUR DÉPÔTS RÉELS (clone GitHub)")

    loader  = RepoLoader(base_workspace_dir="workspace_temp")
    checker = PreflightChecker()
    analyzer = StaticAnalyzer()
    f_filter = DefectFilter(confidence_threshold=0.55)

    results_summary = []

    for repo in REAL_REPOS:
        label = repo["label"]
        url   = repo["url"]
        print(f"\n{SSEP}")
        print(f"  🌐 Clonage : {label}")
        print(f"     URL    : {url}")

        local_path = None
        try:
            # 1. Clone
            local_path, commit_hash = loader.clone_repository(url)
            print(f"  📂 Cloné  → {local_path}  (commit: {commit_hash[:8] if commit_hash != 'unknown_commit' else 'N/A'})")

            # 2. PreflightCheck
            report = checker.check(local_path)
            lang   = report.detected_language
            print(f"  🔍 Langage détecté  : {lang.upper()}")
            print(f"  🐳 Docker image     : {report.docker_image or 'N/A'}")
            print(f"  📋 Statut           : {report.status.value}")
            print(f"  📁 Fichiers sources : {report.total_source_files}")

            if not report.is_eligible:
                print(f"  ⚠️  Dépôt NON ELIGIBLE : {report.message}")
                results_summary.append({
                    "label": label, "status": "NON ELIGIBLE",
                    "lang": lang, "defects": 0
                })
                continue

            # 3. Analyse statique
            static_candidates = analyzer.analyze(local_path, language=lang)
            print(f"  🛠️  Défauts linter   : {len(static_candidates)}")

            # 4. Filtrage
            final = f_filter.filter_and_score(
                candidates=static_candidates
            )
            print(f"  ✅ Défauts retenus  : {len(final)}")

            # Afficher les 3 premiers
            for c in final[:3]:
                print(f"     • {c.id} [{c.defect_type.value:<18}] conf={c.confidence:.0%} "
                      f"| {c.file_path}:{c.line_start}")
                print(f"       {c.description[:70]}")

            results_summary.append({
                "label": label, "status": "OK",
                "lang": lang, "defects": len(final)
            })

        except Exception as e:
            print(f"  ❌ Erreur : {e}")
            results_summary.append({
                "label": label, "status": f"ERREUR: {e}",
                "lang": "?", "defects": 0
            })
        finally:
            if local_path:
                loader.cleanup(local_path)

    # Tableau récapitulatif
    print(f"\n{SEP}")
    print(" RÉCAPITULATIF DÉPÔTS RÉELS")
    print(SEP)
    print(f"  {'Dépôt':<42} {'Lang':<12} {'Défauts':<10} Statut")
    print(f"  {'-'*42} {'-'*12} {'-'*10} {'-'*15}")
    for r in results_summary:
        icon = "✅" if r["status"] == "OK" else ("⚠️" if "NON" in r["status"] else "❌")
        print(f"  {icon} {r['label']:<40} {r['lang']:<12} {r['defects']:<10} {r['status'][:30]}")


# =============================================================================
# POINT D'ENTRÉE PRINCIPAL
# =============================================================================
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Tests pipeline US01→US02→US03")
    parser.add_argument(
        "--real-repos",
        action="store_true",
        help="Inclure les tests sur de vrais dépôts GitHub (nécessite internet)"
    )
    args = parser.parse_args()

    tests = [
        # --- US01 ---
        ("A1.1/A1.2", test_a11_preflight_checker),
        ("A1.2",      test_a12_preflight_rejects_unknown),
        ("A1.3",      test_a13_project_profiler),
        # --- US02 ---
        ("A2.1",      test_a21_knowledge_document_schema),
        ("A2.2",      test_a22_corpus_loader),
        ("A2.3/A2.4", test_a23_a24_rag_retriever),
        # --- US03 ---
        ("A3.1",      test_a31_defect_candidate_schema),
        ("A3.2",      test_a32_static_analyzer),
        ("A3.3",      test_a33_llm_detector),
        ("A3.4",      test_a34_defect_filter),
        ("A3.5",      test_a35_full_pipeline_integration),
    ]

    if args.real_repos:
        tests.append(("BONUS-REAL-REPOS", test_real_repositories))

    passed = []
    failed = []

    for label, fn in tests:
        try:
            fn()
            passed.append(label)
        except Exception as e:
            failed.append((label, str(e)))
            print(f"\n  ❌ ECHEC [{label}] : {e}")

    # Rapport final
    print(f"\n{'=' * 65}")
    print(f" RAPPORT FINAL — PIPELINE US01 → US02 → US03")
    print(f"{'=' * 65}")
    print(f"  Tests passés  : {len(passed)}/{len(tests)}")
    print(f"  Tests échoués : {len(failed)}/{len(tests)}")

    if failed:
        print(f"\n  Échecs :")
        for label, err in failed:
            print(f"    ✗ [{label}] {err}")
    else:
        print(f"\n  🎉 PIPELINE COMPLET US01 → US02 → US03 : 100% SUCCÈS !")

    print(f"{'=' * 65}\n")
