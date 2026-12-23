"""US22 : le réparateur voit l'intention du code (docstring, fonction entière, appels, tests existants)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from repair import intent_context

SRC = '''import math


def helper():
    return 1


def moyenne_glissante(valeurs, fenetre):
    """Retourne la moyenne des `fenetre` dernières valeurs.

    Lève ValueError si fenetre <= 0.
    """
''' + "".join(f"    x{i} = {i}\n" for i in range(40)) + '''    return sum(valeurs[-fenetre:]) / len(valeurs)
'''


def test_fonction_englobante_et_docstring():
    bug_line = SRC.splitlines().index("    return sum(valeurs[-fenetre:]) / len(valeurs)") + 1
    name, start, end, doc = intent_context.enclosing_function(SRC, bug_line)
    assert name == "moyenne_glissante" and start == 8 and end == bug_line
    assert "Lève ValueError" in doc
    assert intent_context.enclosing_function(SRC, 1) is None          # hors fonction
    assert intent_context.enclosing_function("def (:", 1) is None      # code invalide : pas d'exception


def test_appels_et_tests_existants_sont_trouves(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "stats.py").write_text(SRC, encoding="utf-8")
    (tmp_path / "pkg" / "rapport.py").write_text("from pkg.stats import moyenne_glissante\n"
                                                  "m = moyenne_glissante(ventes, 7)\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_stats.py").write_text("def test_m():\n    assert moyenne_glissante([1, 3], 2) == 2\n",
                                                      encoding="utf-8")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "lib.py").write_text("moyenne_glissante(1, 2)\n", encoding="utf-8")   # ignoré
    calls, tests = intent_context.find_uses(str(tmp_path), "moyenne_glissante", "pkg/stats.py", (8, 60))
    assert calls == ["pkg/rapport.py:2: m = moyenne_glissante(ventes, 7)"]
    assert tests == ["tests/test_stats.py:2: assert moyenne_glissante([1, 3], 2) == 2"]


def test_section_de_prompt_complete(tmp_path):
    (tmp_path / "stats.py").write_text(SRC, encoding="utf-8")
    (tmp_path / "test_stats.py").write_text("assert moyenne_glissante([2, 4], 2) == 3\n", encoding="utf-8")
    bug_line = len(SRC.splitlines())
    section = intent_context.build(SRC, bug_line, str(tmp_path), "stats.py", window=(bug_line - 20, bug_line))
    assert "CONTRAT DE LA FONCTION `moyenne_glissante`" in section and "Lève ValueError" in section
    assert "FONCTION COMPLÈTE" in section                       # la fenêtre de ±20 lignes coupait la fonction
    assert "test_stats.py:1:" in section
    # La fonction tient dans la fenêtre : pas de doublon du code, la docstring reste
    inside = intent_context.build(SRC, bug_line, None, "stats.py", window=(1, bug_line))
    assert "FONCTION COMPLÈTE" not in inside and "CONTRAT" in inside
    assert intent_context.build(SRC, 1, None, "stats.py") == ""    # rien d'utile : rien d'ajouté


def test_le_prompt_du_reparateur_contient_l_intention(tmp_path, monkeypatch):
    from core.schemas import DefectAnalysis, DefectCandidate, DefectType, Severity, TaxonomyCategory
    from repair.patch_generator import PatchGenerator

    prompts = []

    class Router:
        def chat(self, prompt, temperature=0.1, **kw):
            prompts.append(prompt)
            return None, "none"

    class Retriever:
        persist_dir = ""

        def retrieve(self, **kw):
            return []

        def format_context_for_prompt(self, docs):
            return ""

    (tmp_path / "stats.py").write_text(SRC, encoding="utf-8")
    (tmp_path / "test_stats.py").write_text("assert moyenne_glissante([2, 4], 2) == 3\n", encoding="utf-8")
    bug_line = len(SRC.splitlines())
    gen = PatchGenerator(retriever=Retriever(), router=Router(), use_dynamic_rag=False)
    gen.repo_root = str(tmp_path)
    cand = DefectCandidate(id="DEF-1", file_path="stats.py", line_start=bug_line, line_end=bug_line,
                           language="python", defect_type=DefectType.LOGIC_ERROR, description="division",
                           code_snippet="return sum(valeurs[-fenetre:]) / len(valeurs)", confidence=0.8,
                           evidence="test")
    ana = DefectAnalysis(defect_id="DEF-1", root_cause="mauvais diviseur", probable_cause="len au lieu de fenetre",
                         affected_function="moyenne_glissante()", impact="moyenne fausse",
                         taxonomy=TaxonomyCategory.LOGIC_FLAW, severity=Severity.MEDIUM, priority=2,
                         suggested_fix="diviser par fenetre", confidence=0.8)
    gen.generate(cand, ana, SRC)
    gen.generate_repro_test(cand, ana, SRC)
    assert len(prompts) == 2
    assert all("Lève ValueError" in p and "test_stats.py:1:" in p for p in prompts)
    monkeypatch.setattr(settings, "REPAIR_INTENT_CONTEXT", False)
    prompts.clear()
    gen.generate(cand, ana, SRC)
    assert "CONTEXTE D'INTENTION :" not in prompts[0] and "Lève ValueError" not in prompts[0]
