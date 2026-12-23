"""
backend/tests/test_us19_triage.py
Tri des défauts : « est-ce un vrai bug ? » (classe déterministe + vérification IA). Aucun réseau.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.defect_triage import DefectTriager, NOISE, REAL, UNSURE, triage_class, triage_tier
from core.schemas import DefectCandidate, DefectType


def cand(i, rule="", dtype=DefectType.LOGIC_ERROR, src=None, file="m.py", line=None):
    src = src or ("linter" if rule else "llm")   # une règle de linter vient d'un signal de linter
    return DefectCandidate(id=f"DEF-{i:03d}", language="python", file_path=file, line_start=line or i, line_end=line or i,
                           code_snippet="x = 1", defect_type=dtype, linter_rule=rule, description=f"desc {i}",
                           evidence="e", confidence=0.9, detection_source=src)


class FakeRouter:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def chat(self, prompt, **kw):
        self.prompts.append(prompt)
        return (self.reply(prompt) if callable(self.reply) else self.reply), "fake"


# ---------------- classe déterministe ----------------

def test_classes_bug_audit_hygiene():
    assert triage_class(cand(1)) == "bug"
    assert triage_class(cand(2, "F821")) == "bug"
    assert triage_class(cand(3, "SIM115")) == "bug"                       # fuite de ressource
    for rule in ("S603", "S606", "S607", "S105", "S311", "S301"):
        assert triage_class(cand(4, rule, DefectType.SECURITY)) == "audit", rule
    for rule in ("S110", "SIM105", "E722", "F841"):
        assert triage_class(cand(5, rule)) == "hygiene", rule


def test_paliers_d_ordre():
    assert triage_tier(cand(1)) == 1                                       # bug probable
    assert triage_tier(cand(1).model_copy(update={"triage_verdict": REAL})) == 0
    assert triage_tier(cand(1).model_copy(update={"triage_verdict": UNSURE})) == 1
    assert triage_tier(cand(1).model_copy(update={"triage_verdict": NOISE})) == 3
    assert triage_tier(cand(2, "S603", DefectType.SECURITY)) == 2          # à auditer
    assert triage_tier(cand(3, "S110")) == 3                               # hygiène
    assert triage_tier(cand(3, "S110").model_copy(update={"triage_verdict": REAL})) == 3   # l'IA ne remonte pas le style


# ---------------- vérification IA ----------------

def reply_for(verdicts):
    return json.dumps({"verdicts": [{"id": k, "verdict": v, "reason": f"raison {k}"} for k, v in verdicts.items()]})


def test_verdicts_appliques_ordre_conserve_hygiene_non_envoyee(tmp_path):
    (tmp_path / "m.py").write_text("\n".join(f"ligne{i}" for i in range(1, 30)), encoding="utf-8")
    cands = [cand(1), cand(2, "S110"), cand(3), cand(4, "S603", DefectType.SECURITY)]
    router = FakeRouter(reply_for({"DEF-001": "REAL", "DEF-003": "NOISE", "DEF-004": "UNSURE"}))
    out = DefectTriager(router=router).triage(str(tmp_path), cands)
    assert [c.id for c in out] == ["DEF-001", "DEF-002", "DEF-003", "DEF-004"]        # ordre inchangé
    assert [c.triage_verdict for c in out] == [REAL, None, NOISE, UNSURE]
    assert out[0].triage_reason == "raison DEF-001"
    assert len(router.prompts) == 1 and "DEF-002" not in router.prompts[0]            # l'hygiène n'est pas envoyée
    assert "ligne1" in router.prompts[0]                                              # le code réel est fourni


def test_decoupage_en_lots_et_plafond():
    cands = [cand(i) for i in range(1, 11)]
    router = FakeRouter(lambda p: reply_for({f"DEF-{i:03d}": "UNSURE" for i in range(1, 11)}))
    out = DefectTriager(router=router, max_candidates=6, batch_size=4).triage(".", cands)
    assert len(router.prompts) == 2                                                    # 6 candidats -> lots de 4 + 2
    assert sum(1 for c in out if c.triage_verdict) == 6                               # plafond respecté


def test_reponse_invalide_ou_panne_laisse_les_candidats_inchanges():
    cands = [cand(1), cand(2)]
    for reply in ("pas du json", "", "{\"verdicts\": 3}", reply_for({"DEF-999": "REAL"}),
                  json.dumps({"verdicts": [{"id": "DEF-001", "verdict": "PEUT-ETRE"}]})):
        out = DefectTriager(router=FakeRouter(reply)).triage(".", cands)
        assert out == cands, reply

    class Boom:
        def chat(self, *a, **k):
            raise RuntimeError("quota")
    assert DefectTriager(router=Boom()).triage(".", cands) == cands


def test_le_modele_local_ne_juge_jamais_les_defauts():
    from llm.llm_router import LLMRouter
    for policy in ("quality", "frugal", "cloud_only", "local_only"):
        assert "local" not in LLMRouter(task="triage", policy=policy).tier_order(), policy
    cands = [cand(1)]
    assert DefectTriager(router=LLMRouter(task="triage", policy="local_only")).triage(".", cands) == cands


# ---------------- intégration orchestrateur ----------------

def test_l_orchestrateur_traite_d_abord_les_bugs_confirmes_et_laisse_le_bruit_en_dernier():
    from test_us08_pipeline import build

    class T:
        def triage(self, repo, cands):
            verdict = {"DEF-001": NOISE, "DEF-002": UNSURE, "DEF-003": REAL}
            return [c.model_copy(update={"triage_verdict": verdict[c.id]}) for c in cands]

    orch, _ = build(n_defects=3, triager=T())
    report = orch.run("x")
    # confirmé puis incertain ; le bruit reste listé mais n'est PAS présélectionné (aucune itération gaspillée)
    assert [o.defect.id for o in report.outcomes] == ["DEF-003", "DEF-002"]
    assert report.defects_detected == 3


def test_panne_de_la_verification_ne_bloque_pas_le_pipeline():
    from test_us08_pipeline import build

    class T:
        def triage(self, repo, cands):
            raise RuntimeError("LLM indisponible")

    orch, _ = build(n_defects=2, triager=T())
    report = orch.run("x")
    assert len(report.outcomes) == 2
    from orchestrator.report import render_markdown
    assert "2 défaut(s) sur 2 sans avis" in render_markdown(report)   # cas réel : Internet coupé, le rapport n'en disait rien


def test_selection_humaine_expose_classe_et_verdict():
    from api.jobs import Job, JobManager

    mgr = JobManager(factory=lambda **kw: None, store_dir="", review_timeout=1)
    job = Job(id="j", repo_url="x", options={})
    c = cand(1).model_copy(update={"triage_verdict": REAL, "triage_reason": "crash si None"})
    mgr._await_selection(job, [c, cand(2, "S603", DefectType.SECURITY)], ["DEF-001"])
    a, b = job.candidates
    assert (a["triage_class"], a["triage_verdict"], a["triage_reason"]) == ("bug", REAL, "crash si None")
    assert b["triage_class"] == "audit" and b["triage_verdict"] is None


# ---------------- recoupement « nom non défini » + contexte de fichier ----------------

def test_plainte_nom_non_defini_sans_f821_ruff_est_du_bruit():
    from analyzer.defect_triage import crosscheck_undefined_names
    c = cand(1).model_copy(update={"description": "La fonction 'format_filename' est appelée sans être définie ni importée"})
    c = c.model_copy(update={"description": "La fonction 'format_filename' n'est pas définie dans ce module"})
    other = cand(2)   # autre type de plainte : intacte
    out = crosscheck_undefined_names("", [c, other], {"m.py": set()})
    assert out[0].triage_verdict == NOISE and "Ruff" in out[0].triage_reason
    assert out[1].triage_verdict is None
    # Ruff confirme le nom indéfini -> on ne touche pas
    assert crosscheck_undefined_names("", [c], {"m.py": {"F821"}})[0].triage_verdict is None
    # un signal venu du linter n'est jamais déclassé
    lint = c.model_copy(update={"detection_source": "linter"})
    assert crosscheck_undefined_names("", [lint], {"m.py": set()})[0].triage_verdict is None


def test_contexte_de_fichier_liste_imports_et_definitions():
    from analyzer.defect_triage import file_context
    ctx = file_context("import os\nfrom a import b as c\nX = 1\ndef f(): pass\nclass K: pass\n")
    assert "os" in ctx and "c" in ctx and "f" in ctx and "K" in ctx and "X" in ctx
    assert file_context("def (") == ""


def test_le_detecteur_transmet_le_contexte_dans_le_prompt():
    from analyzer.llm_detector import LLMDetector
    d = LLMDetector.__new__(LLMDetector)
    p = d._build_detection_prompt("a.py", "x = 1", "python", [], "", file_context="Importés : os\n")
    assert "UN MORCEAU" in p and "Importés : os" in p
    assert "UN MORCEAU" not in d._build_detection_prompt("a.py", "x = 1", "python", [], "")


# ---------------- patch « décoratif » (cas réel : import modifié, ligne fautive intacte) ----------------

def test_garde_fou_patch_qui_ne_touche_pas_la_ligne_signalee():
    from repair.patch_reviewer import touches_defect_line
    snippet = "start_time = datetime.now()"
    assert not touches_defect_line("from datetime import datetime", snippet)          # import seul : refusé
    assert touches_defect_line("        start_time = datetime.now()\n        x = 1", snippet)
    assert touches_defect_line("if dep_minutes == 0 or arr_minutes == 0:", "if dep_minutes == 0 or arr_minutes == 0:")
    assert touches_defect_line("anything", "")                                         # sans extrait : on ne juge pas


# ---------------- validation de l'URL (évaluation fonctionnelle) ----------------

def test_url_de_depot_stricte():
    import pytest
    from api.app import validate_repo_url
    for ok in ("https://github.com/pallets/click", "https://github.com/pallets/click.git", "https://github.com/a-b/c_d.e/"):
        assert validate_repo_url(ok, False, ["github.com"]) == ok
    for bad in ("https://github.com/pallets/click; rm -rf /", "https://github.com/pallets/cl ick",
                "https://github.com/pallets/click$(id)", "https://github.com/pallets", "https://github.com/a/b/c"):
        with pytest.raises(ValueError):
            validate_repo_url(bad, False, ["github.com"])


# ---------------- leçons du rapport voyages (rapport-d4de57a8) ----------------

def test_un_import_corrige_un_nom_non_defini():
    from repair.patch_reviewer import touches_defect_line
    snippet = '"to": return_date if return_date else (datetime.now() + timedelta(days=7))'
    assert not touches_defect_line("from datetime import datetime", snippet)                       # défaut ordinaire : refusé
    assert touches_defect_line("from datetime import datetime", snippet, "F821", "Undefined name `timedelta`")
    assert touches_defect_line("from datetime import datetime", snippet, "", "Le nom timedelta n'est pas importé")


def test_un_test_de_repro_saute_ne_prouve_rien():
    from repair.patch_guards import is_tautological_test
    assert is_tautological_test("def test_x():\n    pytest.skip('méthode inconnue')\n")
    assert is_tautological_test("@pytest.mark.skip\ndef test_x(): ...")
    assert not is_tautological_test("def test_x():\n    assert f(1) == 2\n")


def test_repro_saute_est_invalide_pas_rouge(tmp_path):
    from types import SimpleNamespace
    from validation.validation_agent import TestBaseline, ValidationAgent
    from core.schemas import TestRunResult

    class Runner:
        mode, image = "local", ""
        def run_pytest(self, *a, **k):
            return TestRunResult(passed=0, failed=0, errors=0, skipped=1, exit_code=0)

    va = ValidationAgent.__new__(ValidationAgent)
    va.runner = Runner()
    va.patcher = SimpleNamespace(create_isolated_workspace=lambda p: str(tmp_path), cleanup=lambda p: None)
    va._write_test_file = lambda iso, f, c: "t.py"
    status, detail = va.check_repro_red(str(tmp_path), "x", "t.py", TestBaseline(test_run=TestRunResult(), install_ok=True))
    assert status == "INVALID" and "SAUTÉ" in detail


def test_les_environnements_virtuels_ne_sont_pas_copies(tmp_path):
    """Cas réel (dépôt voyages) : venv/ commité = 11 660 fichiers recopiés à chaque validation."""
    from repair.isolated_patcher import IsolatedPatcher
    src = tmp_path / "src"
    (src / "venv" / "lib").mkdir(parents=True)
    (src / "venv" / "lib" / "gros.py").write_text("x = 1")
    (src / "monenv").mkdir()
    (src / "monenv" / "pyvenv.cfg").write_text("home = /usr")          # venv sous un autre nom
    (src / "node_modules").mkdir()
    (src / "node_modules" / "a.js").write_text("1")
    (src / "pkg").mkdir()
    (src / "pkg" / "mod.py").write_text("y = 2")
    (src / "requirements.txt").write_text("pytest\n")
    iso = IsolatedPatcher(base_workspace_dir=str(tmp_path / "ws")).create_isolated_workspace(str(src))
    names = {p.name for p in __import__("pathlib").Path(iso).iterdir()}
    assert {"pkg", "requirements.txt"} <= names
    assert not ({"venv", "monenv", "node_modules"} & names)


# ---------------- fiabilité : mypy, noms réels, pré-diagnostic ----------------

def test_pre_diagnostic_signale_tests_absents_et_venv_commite(tmp_path):
    from analyzer.repo_diagnostic import diagnose_repo
    (tmp_path / "app.py").write_text("x = 1")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "pyvenv.cfg").write_text("home = x")
    notes = " | ".join(diagnose_repo(str(tmp_path)))
    assert "Aucun fichier de test" in notes and "Environnement virtuel" in notes and "dépendances" in notes
    (tmp_path / "test_app.py").write_text("def test_x(): pass")
    (tmp_path / "requirements.txt").write_text("pytest")
    assert "Aucun fichier de test" not in " ".join(diagnose_repo(str(tmp_path)))


def test_noms_reels_pour_le_test_de_repro():
    from repair.patch_guards import real_symbols
    src = ("import os\nfrom datetime import datetime\n\nclass BatchGenerator:\n"
           "    def __init__(self, app, socketio):\n        self.app = app\n\n"
           "    def run_batch(self, batch_id, taches):\n        total = 0\n        return total\n")
    out = real_symbols(src, 9)
    assert "BatchGenerator" in out and "run_batch(self, batch_id, taches)" in out
    assert "__init__(self, app, socketio)" in out and "datetime" in out
    assert real_symbols("def (", 1) == ""


def test_mypy_remonte_un_none_non_gere(tmp_path):
    from analyzer.static_analyzer import StaticAnalyzer
    (tmp_path / "m.py").write_text(
        "import re\n\ndef f(s: str) -> str:\n    m = re.match('a', s)\n    return m.group(0)\n", encoding="utf-8")
    found = StaticAnalyzer()._analyze_python_mypy(tmp_path)
    assert [c.linter_rule for c in found] == ["MYPY:union-attr"] and found[0].line_start == 5


def test_mypy_desactivable(tmp_path, monkeypatch):
    from analyzer.static_analyzer import StaticAnalyzer
    from core.config import settings
    monkeypatch.setattr(settings, "MYPY_ENABLED", False)
    (tmp_path / "m.py").write_text("import re\nre.match('a','b').group(0)\n")
    assert StaticAnalyzer()._analyze_python_mypy(tmp_path) == []


def test_semgrep_regles_locales(tmp_path):
    from analyzer.static_analyzer import StaticAnalyzer
    sa = StaticAnalyzer()
    if sa._semgrep_command() is None:
        import pytest
        pytest.skip("semgrep non installé")
    (tmp_path / "m.py").write_text(
        "import re\n\ndef g(d, xs, s):\n    a = d.get('k').strip()\n    m = re.match('a', s).group(0)\n"
        "    avg = sum(xs) / len(xs)\n    assert (a, 'msg')\n    return avg, m\n", encoding="utf-8")
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(3) as pool:   # ensemble : un fichier de réglages partagé vidait les résultats sans rien dire
        for found in pool.map(sa._analyze_python_semgrep, [tmp_path] * 3):
            assert {"SEMGREP:dict-get-deref", "SEMGREP:re-match-deref", "SEMGREP:mean-without-empty-check",
                    "SEMGREP:assert-on-tuple"} <= {c.linter_rule for c in found}


def test_semgrep_desactivable(tmp_path, monkeypatch):
    from analyzer.static_analyzer import StaticAnalyzer
    from core.config import settings
    monkeypatch.setattr(settings, "SEMGREP_ENABLED", False)
    (tmp_path / "m.py").write_text("assert (1, 2)\n")
    assert StaticAnalyzer()._analyze_python_semgrep(tmp_path) == []


# ---------------- routeur adaptatif (cas réel : un modèle à 38 s/appel devant un autre à 2,6 s) ----------------

def _router_with(connectors):
    from llm.llm_router import LLMRouter
    r = LLMRouter.__new__(LLMRouter)
    r.cloud = connectors
    LLMRouter._STATS.clear()
    return r


def _conn(name):
    from types import SimpleNamespace
    return SimpleNamespace(url="u-" + name, model=name, label=name, name=name, until=0.0, fast_fail=False)


def test_le_routeur_prefere_le_fournisseur_rapide_et_fiable():
    from types import SimpleNamespace
    from llm.llm_router import LLMRouter
    slow, fast = _conn("qwen"), _conn("gemini")
    r = _router_with([slow, fast])
    assert [c.label for c in r._ordered_cloud()] == ["qwen", "gemini"]            # sans mesure : ordre configuré
    for _ in range(3):
        LLMRouter._note(slow, SimpleNamespace(ok=True, latency_s=38.0))
        LLMRouter._note(fast, SimpleNamespace(ok=True, latency_s=2.6))
    assert [c.label for c in r._ordered_cloud()] == ["gemini", "qwen"]


def test_un_fournisseur_qui_echoue_est_relegue():
    from types import SimpleNamespace
    from llm.llm_router import LLMRouter
    a, b = _conn("a"), _conn("b")
    r = _router_with([a, b])
    for _ in range(3):
        LLMRouter._note(a, SimpleNamespace(ok=False, latency_s=0.2))               # rapide mais en panne (429...)
        LLMRouter._note(b, SimpleNamespace(ok=True, latency_s=5.0))
    assert [c.label for c in r._ordered_cloud()][0] == "b"


def test_routeur_adaptatif_desactivable(monkeypatch):
    from types import SimpleNamespace
    from core.config import settings
    from llm.llm_router import LLMRouter
    a, b = _conn("a"), _conn("b")
    r = _router_with([a, b])
    for _ in range(3):
        LLMRouter._note(a, SimpleNamespace(ok=True, latency_s=30.0))
        LLMRouter._note(b, SimpleNamespace(ok=True, latency_s=1.0))
    monkeypatch.setattr(settings, "ROUTER_ADAPTIVE", False)
    assert [c.label for c in r._ordered_cloud()] == ["a", "b"]


# ---------------- correctif déterministe d'un import manquant (cas réel : timedelta dans voyages) ----------------

_WEATHER = '''"""Service météo."""
import os
from datetime import datetime


def periode(depart=None, retour=None):
    return {
        "from": depart or datetime.now().strftime("%Y-%m-%d"),
        "to": retour or (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d"),
    }


def autre():
    return (datetime.now() + timedelta(days=1)).isoformat()
'''


def _f821_candidate(code_snippet):
    from core.schemas import DefectCandidate, DefectType
    return DefectCandidate(id="DEF-005", language="python", file_path="weather.py", line_start=9, line_end=9,
                           code_snippet=code_snippet, defect_type=DefectType.LOGIC_ERROR, linter_rule="F821",
                           description="Undefined name `timedelta`", evidence="F821", confidence=0.9)


def test_import_manquant_corrige_sans_llm_en_etendant_la_ligne_existante():
    from repair.patch_guards import stdlib_import_fix
    search, replace, names = stdlib_import_fix(_WEATHER, "(datetime.now() + timedelta(days=7))")
    assert search == "from datetime import datetime"
    assert replace == "from datetime import datetime, timedelta"
    assert names == ["timedelta"]


def test_import_manquant_ajoute_un_import_si_aucune_ligne_du_module():
    from repair.patch_guards import stdlib_import_fix
    src = _WEATHER.replace("from datetime import datetime\n", "import datetime as dt\n").replace("datetime.now()", "dt.datetime.now()")
    search, replace, _ = stdlib_import_fix(src, "timedelta(days=7)")
    assert search == "import datetime as dt"
    assert replace == "import datetime as dt\nfrom datetime import timedelta"


def test_import_manquant_pas_de_correctif_si_le_nom_est_defini_ou_inconnu():
    from repair.patch_guards import stdlib_import_fix
    assert stdlib_import_fix(_WEATHER.replace("timedelta(", "truc("), "timedelta(days=7)") is None
    assert stdlib_import_fix(_WEATHER, "monitor.truc()") is None


def test_le_generateur_corrige_f821_sans_appeler_le_llm():
    from repair.patch_generator import PatchGenerator
    from core.schemas import DefectAnalysis

    class NoLLM:
        def chat(self, *a, **k):
            raise AssertionError("le LLM ne doit pas être appelé pour un import connu")

    gen = PatchGenerator(router=NoLLM())
    cand = _f821_candidate("(datetime.now() + timedelta(days=7))")
    analysis = DefectAnalysis(defect_id="DEF-005", root_cause="import manquant", probable_cause="oubli",
                              affected_function="periode", impact="NameError", taxonomy="Erreur d'initialisation", cwe_id="CWE-670",
                              severity="HIGH", priority=1, confidence=0.9, suggested_fix="importer",
                              fix_complexity="LOW", model_used="x")
    patch = gen.generate(candidate=cand, analysis=analysis, source_code=_WEATHER)
    assert patch is not None and patch.model_used.startswith("Déterministe")
    assert "from datetime import datetime, timedelta" in patch.replace_block
    assert patch.is_syntax_valid


def test_detection_sans_rag_par_defaut(monkeypatch):
    from analyzer.llm_detector import LLMDetector
    from core.config import settings

    calls = []

    class Retriever:
        def retrieve(self, **kw):
            calls.append(kw)
            return []

        def format_context_for_prompt(self, docs):
            return "FICHE"

    class Router:
        use_cloud, cloud_model, ollama_model = True, "m", "m"

        def chat(self, *a, **k):
            return "[]", "fake"

    det = LLMDetector(router=Router(), retriever=Retriever())
    det.detect_in_code("a.py", "x = 1\n")
    assert calls == []                                   # par défaut : aucune recherche RAG en détection
    monkeypatch.setattr(settings, "RAG_IN_DETECTION", True)
    det.detect_in_code("a.py", "x = 1\n")
    assert len(calls) == 1


def test_repo_sans_test_detecte_et_installation_plafonnee(tmp_path):
    from validation.validation_agent import ValidationAgent
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "test_dep.py").write_text("", encoding="utf-8")
    assert ValidationAgent._repo_has_tests(str(tmp_path)) is False
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_a(): pass\n", encoding="utf-8")
    assert ValidationAgent._repo_has_tests(str(tmp_path)) is True


def test_exemples_et_docs_ne_sont_pas_du_code_produit():
    from analyzer.defect_filter import is_example_file
    assert is_example_file("examples/imagepipe/imagepipe.py")
    assert is_example_file("docs\\conf.py")
    assert not is_example_file("src/click/core.py")
    assert not is_example_file("examples.py")          # un fichier nommé ainsi n'est pas un dossier d'exemples


# ---------------- rapport JUnit écrit par du code non fiable : pas de « XML bomb » ----------------

def test_rapport_junit_valide_est_lu_et_rapport_piege_est_refuse(tmp_path):
    from validation.sandbox_runner import SandboxRunner
    ok = tmp_path / "ok.xml"
    ok.write_text('<testsuites><testsuite><testcase classname="t" name="test_a"/></testsuite></testsuites>',
                  encoding="utf-8")
    assert SandboxRunner._parse_junit(ok).passed == 1

    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
                    '<testsuites><testsuite><testcase classname="t" name="test_a">&b;</testcase></testsuite></testsuites>',
                    encoding="utf-8")
    res = SandboxRunner._parse_junit(bomb)
    assert res.total == 0                                  # refusé, rien n'est interprété

    huge = tmp_path / "huge.xml"
    huge.write_bytes(b"<testsuites>" + b" " * (21 * 1024 * 1024) + b"</testsuites>")
    assert SandboxRunner._parse_junit(huge).total == 0     # trop gros : refusé


# ---------------- étape 12 : réparation en parallèle ----------------

def test_reparation_parallele_plus_rapide_ordre_conserve(monkeypatch):
    import time as _t
    from core.config import settings
    from core.schemas import ValidationVerdict
    from test_us08_pipeline import FakeValidator, build

    def run(workers):
        monkeypatch.setattr(settings, "REPAIR_WORKERS", workers)
        orch, _ = build(n_defects=3, validator=FakeValidator([ValidationVerdict.ACCEPTED], delay=0.5))
        t0 = _t.time()
        report = orch.run("x")
        return report, _t.time() - t0

    seq, t_seq = run(1)
    par, t_par = run(3)
    assert [o.defect.id for o in par.outcomes] == [o.defect.id for o in seq.outcomes]   # ordre de priorité gardé
    assert all(o.status.value == "FIXED" for o in par.outcomes)
    assert t_par < t_seq - 0.6                     # 3 validations de 0,5 s en même temps au lieu de l'une après l'autre


def test_un_defaut_qui_plante_ne_fait_pas_perdre_les_autres(monkeypatch):
    from core.config import settings
    from test_us08_pipeline import build
    monkeypatch.setattr(settings, "REPAIR_WORKERS", 3)
    orch, _ = build(n_defects=3)
    real = orch._repair_defect

    def flaky(idx, candidate, *a, **k):
        if idx == 2:
            raise RuntimeError("panne inattendue")
        return real(idx, candidate, *a, **k)

    orch._repair_defect = flaky
    report = orch.run("x")
    assert [o.status.value for o in report.outcomes] == ["FIXED", "FAILED", "FIXED"]
    assert "panne inattendue" in report.outcomes[1].reason
# ---------------- étape 5 : même cause = un seul défaut ; étape 6 : présélection courte ----------------

def _cand(i, line, rule="F821", desc="Undefined name `timedelta`", path="services/weather.py"):
    return DefectCandidate(id=f"DEF-PY-{i:03d}", language="python", file_path=path, line_start=line, line_end=line,
                           code_snippet="x", defect_type=DefectType.RUNTIME_ERROR, linter_rule=rule,
                           description=desc, evidence=f"Ruff {rule}", confidence=0.9)


def test_meme_nom_non_defini_a_plusieurs_lignes_devient_un_seul_defaut():
    from analyzer.defect_filter import DefectFilter
    out = DefectFilter().filter_and_score(candidates=[
        _cand(1, 45), _cand(2, 63),                                  # même cause : un seul import à ajouter
        _cand(3, 70, desc="Undefined name `requests`"),              # autre nom : défaut distinct
        _cand(4, 12, path="services/flights.py"),                   # autre fichier : défaut distinct
    ])
    assert len(out) == 3
    tdelta = [c for c in out if "timedelta" in c.description and c.file_path == "services/weather.py"]
    assert len(tdelta) == 1 and tdelta[0].line_start == 45
    assert "63" in tdelta[0].description and "63" in tdelta[0].evidence


def test_regles_differentes_ne_sont_pas_fusionnees():
    from analyzer.defect_filter import DefectFilter
    out = DefectFilter().filter_and_score(candidates=[
        _cand(1, 10, rule="B006", desc="Do not use mutable data structures `items`"),
        _cand(2, 20, rule="B006", desc="Do not use mutable data structures `items`"),
    ])
    assert len(out) == 2                         # seule la famille « nom non défini » partage un correctif


def test_presélection_limitee_avec_humain_mais_pas_en_mode_automatique(monkeypatch):
    from core.config import settings
    from test_us08_pipeline import build
    monkeypatch.setattr(settings, "PRESELECT_MAX", 2)
    seen = {}

    def select(defects, preselected_ids):
        seen["pre"] = list(preselected_ids)
        return None                              # pas de réponse : la présélection est appliquée

    orch, _ = build(n_defects=4, select_defects=select)
    report = orch.run("x")
    assert len(seen["pre"]) == 2 and len(report.outcomes) == 2

    orch, _ = build(n_defects=4)                 # sans humain (benchmark, CLI) : max_defects s'applique
    assert len(orch.run("x").outcomes) == 4


# ---------------- limites corrigées : LLM sans règle, présélection auto, dépôts privés ----------------

def test_signalement_llm_sans_regle_rejoint_le_meme_nom_non_defini():
    from analyzer.defect_filter import DefectFilter
    llm = _cand(9, 80, rule=None, desc="Le nom `timedelta` est utilisé mais non importé")
    out = DefectFilter().filter_and_score(candidates=[_cand(1, 45), llm])
    assert len(out) == 1 and "80" in out[0].description


def test_preselection_automatique_deux_lots_de_reparations(monkeypatch):
    from core.config import settings
    from test_us08_pipeline import build
    monkeypatch.setattr(settings, "PRESELECT_MAX", 0)
    monkeypatch.setattr(settings, "REPAIR_WORKERS", 2)
    seen = {}
    orch, _ = build(n_defects=7, select_defects=lambda d, pre: seen.setdefault("pre", list(pre)) and None)
    orch.run("x")
    assert len(seen["pre"]) == 4


def test_jeton_github_seulement_si_active_et_vers_github(monkeypatch):
    from types import SimpleNamespace as NS
    from analyzer.repo_loader import token_env, token_for
    on = NS(CLONE_WITH_TOKEN=True, GITHUB_TOKEN="ghp_secret")
    assert token_for("https://github.com/org/prive", on) == "ghp_secret"
    assert token_for("https://github.com.evil.io/x", on) == ""          # jamais envoyé à un autre hôte
    assert token_for("http://github.com/org/x", on) == ""               # jamais en clair
    assert token_for("https://github.com/org/x", NS(CLONE_WITH_TOKEN=False, GITHUB_TOKEN="ghp_secret")) == ""
    env = token_env("ghp_secret")
    assert "ghp_secret" not in "".join(env.values())                    # encodé dans l'en-tête, pas en clair


def test_clone_prive_jeton_hors_ligne_de_commande_et_masque(monkeypatch, tmp_path):
    from analyzer.repo_loader import RepoLoader, RepoLoaderError
    from core.config import settings
    monkeypatch.setattr(settings, "CLONE_WITH_TOKEN", True)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "ghp_secret")
    seen = {}

    def fake_git(self, cmd, env, deadline):
        seen["cmd"], seen["env"] = cmd, env
        return 128, "fatal: Authentication failed for ghp_secret"

    monkeypatch.setattr(RepoLoader, "_run_git", fake_git)
    try:
        RepoLoader(base_workspace_dir=str(tmp_path)).clone_repository("https://github.com/org/prive")
        raise AssertionError("le clone aurait dû échouer")
    except RepoLoaderError as exc:
        assert "ghp_secret" not in str(exc) and "CLONE_WITH_TOKEN" in str(exc)
    assert not any("ghp_secret" in part for part in seen["cmd"])
    assert seen["env"]["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"


def test_propriete_signalee_sans_parentheses_est_du_bruit(tmp_path):
    """Cas réel (schedule 49eb12a2, DEF-010) : should_run est une @property."""
    from types import SimpleNamespace

    from analyzer.defect_triage import crosscheck_properties
    code = ("class Job:\n    @property\n    def should_run(self):\n        return True\n\n    def ready(self):\n        return True\n\n"
            "def f(jobs):\n    return [j for j in jobs if j.{}]\n")
    for name, verdict in (("should_run", "NOISE"), ("ready", None)):   # vraie méthode : le doute reste
        (tmp_path / "m.py").write_text(code.format(name), encoding="utf-8")
        c = DefectCandidate(id="D", file_path="m.py", line_start=10, line_end=10, code_snippet=f"if j.{name}", evidence="x",
                            defect_type="LOGIC_ERROR", description=f"Missing parentheses on {name}", confidence=0.9,
                            detection_source="llm")
        assert crosscheck_properties(str(tmp_path), [c])[0].triage_verdict == verdict
