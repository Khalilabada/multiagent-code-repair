"""
US23 — Fiabilité : un test par défaut corrigé lors de l'audit (détection, preuve, sécurité, PR, routeur, robustesse).
Chaque test échoue sur le code d'avant la correction.
"""

import json
import time

import pytest

from core.config import settings
from core.schemas import (DefectCandidate, DefectType, DetectionSource, RepairPatch,
                          TestRunResult, ValidationVerdict)


# ---------------- Détection ----------------

def test_cache_refuse_la_reponse_d_un_modele_faible(tmp_path, monkeypatch):
    from analyzer import detection_cache
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    detection_cache.put("p", '[{"line_start": 1}]', "qwen2.5-coder:7b [Ollama]", empty=False)
    assert detection_cache.get("p") is None                     # réponse partielle d'un modèle faible : jamais gardée
    detection_cache.put("p", "[]", "openai/gpt-oss-120b [Cloud]", empty=True)
    assert detection_cache.get("p") == "[]"


def test_bug_llm_pas_masque_par_un_avertissement_de_style():
    from analyzer.defect_filter import DefectFilter
    base = dict(file_path="m.py", line_start=5, line_end=5, code_snippet="x", evidence="e")
    lint = DefectCandidate(id="L1", defect_type=DefectType.STYLE_VIOLATION, linter_rule="E501",
                           description="Line too long", confidence=0.6,
                           detection_source=DetectionSource.LINTER, **base)
    llm = DefectCandidate(id="M1", defect_type=DefectType.LOGIC_ERROR, linter_rule="LLM_DETECT",
                          description="borne fausse", confidence=0.9,
                          detection_source=DetectionSource.LLM, **base)
    out = DefectFilter().filter_and_score([], static_candidates=[lint], llm_candidates=[llm])
    assert any(c.defect_type == DefectType.LOGIC_ERROR and c.description == "borne fausse" for c in out)


def test_un_element_invalide_ne_perd_pas_les_autres():
    from analyzer.llm_detector import LLMDetector
    d = LLMDetector.__new__(LLMDetector)          # sans routeur ni RAG
    raw = ('Voir [1].\n[{"line_start": "12-14", "description": "a"},'
           ' {"line_start": 2, "code_snippet": "return x", "description": "b", "evidence": "e", "confidence": 0.9}]')
    out = d._parse_llm_response(raw, "m.py", "python", "", code="def f(x):\n    return x\n")
    assert [c.description for c in out] == ["b"]


def test_tri_voit_la_docstring_de_la_fonction(tmp_path):
    from analyzer.defect_triage import DefectTriager
    body = ('def tarif(age):\n    """Réduction pour 65 ans et plus."""\n'
            + "    x = 1\n" * 10 + "    return age > 65\n")
    (tmp_path / "p.py").write_text(body, encoding="utf-8")
    c = DefectCandidate(id="DEF-001", file_path="p.py", line_start=13, line_end=13,
                        code_snippet="return age > 65", defect_type=DefectType.LOGIC_ERROR,
                        description="d", evidence="e", confidence=0.9)
    assert "65 ans et plus" in DefectTriager._context(str(tmp_path), c)


def test_tri_utilise_les_modeles_de_detection():
    from llm.llm_router import TASK_COMPLEXITY
    assert TASK_COMPLEXITY["triage"] == "complex"               # jamais le modèle local d'abord en politique frugale


# ---------------- Preuve et validation ----------------

def test_preuve_sans_verification_des_regressions_pas_acceptee(tmp_path):
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import TestBaseline, ValidationAgent
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    patch = RepairPatch(patch_id="P1", defect_id="DEF-001", file_path="calc.py",
                        search_block="    return 1\n", replace_block="    return 2\n", explanation="x",
                        repro_test_code="from calc import f\n\n\ndef test_f():\n    assert f() == 2\n",
                        repro_test_file="tests/test_repro_calc.py", is_syntax_valid=True)
    # suite d'origine « trop longue » (999 s) et aucun test lié au module : aucune régression vérifiable
    baseline = TestBaseline(test_run=TestRunResult(passed=1, passed_tests=["t::a"], duration_seconds=999,
                                                   exit_code=0, mode="local"))
    agent = ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=str(tmp_path / "ws"))
    v = agent.validate(str(repo), patch, baseline)
    assert v.repro_test_after and not v.repro_test_before            # le patch corrige bien le test rouge...
    assert v.verdict == ValidationVerdict.AUDIT_ONLY and v.regression_scope == "none"   # ... mais n'est pas « prouvé »

    from orchestrator.evidence import evidence_level
    from types import SimpleNamespace
    assert evidence_level(SimpleNamespace(final_patch=patch, validation=v))["level"] == "L2"



# ---------------- Sécurité ----------------

def test_cle_api_protege_aussi_la_lecture(monkeypatch):
    from fastapi.testclient import TestClient
    from api.app import create_app
    from api.jobs import JobManager
    monkeypatch.setattr(settings, "API_KEY", "k")
    client = TestClient(create_app(JobManager(store_dir="")))
    assert client.get("/health").status_code == 200
    assert client.get("/jobs").status_code == 401                 # rapports et code des dépôts : protégés
    assert client.get("/results/inconnu/report.md").status_code == 401
    assert client.get("/jobs", headers={"X-API-Key": "k"}).status_code == 200
