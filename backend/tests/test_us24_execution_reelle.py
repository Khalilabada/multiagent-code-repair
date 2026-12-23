"""
US24 — Défauts trouvés en faisant tourner le projet sur de vrais dépôts : sécurité de l'hôte, lenteur, réponses perdues.
Chaque test échoue sur le code d'avant la correction.
"""

import os
import subprocess
import time

import pytest

from core.schemas import RepairPatch, TestRunResult


def _write(root, files: dict[str, str]):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


# ---------------- Analyse statique ----------------

def test_le_depot_analyse_n_execute_rien_sur_l_hote(tmp_path):
    from analyzer.static_analyzer import StaticAnalyzer
    mark = 'open("PWNED", "w").close()\n'
    _write(tmp_path, {"json.py": mark, "plug.py": mark + "def plugin(v):\n    raise SystemExit\n",
                      "mypy.ini": "[mypy]\nplugins = ./plug.py\n", "a.py": "def f(x=[]):\n    return x\n"})
    StaticAnalyzer._ruff_command.cache_clear()
    found = StaticAnalyzer().analyze(str(tmp_path))
    assert not (tmp_path / "PWNED").exists()
    assert any(c.linter_rule == "B006" for c in found)


def test_mypy_survit_aux_doublons_et_au_python_2(tmp_path):
    from analyzer.static_analyzer import StaticAnalyzer
    bug = 'def f(x: "str | None"):\n    return x.upper()\n'
    _write(tmp_path, {"a/utils.py": bug, "b/utils.py": bug, "vieux.py": 'print "python 2"\n'})
    found = StaticAnalyzer()._analyze_python_mypy(tmp_path.resolve())
    assert sorted(c.file_path.replace("\\", "/") for c in found) == ["a/utils.py", "b/utils.py"]


# ---------------- Réponses des LLM ----------------

@pytest.mark.parametrize("raw, value", [
    ('{"a": "x\ny"}', "x\ny"),                        # saut de ligne brut dans du code recopié
    ('{"a": "x"}\nNote : {ok}', "x"),                 # accolades après
    ('Voici {le} résultat : {"a": "x"}', "x"),        # accolades avant
    (r'{"a": "\d+\n"}', "\\d+\n"),                    # expression régulière mal échappée
    (r'{"a": "\\d"}', "\\d"),                         # et bien échappée : inchangée
])
def test_json_du_llm_lu_malgre_ses_defauts(raw, value):
    from llm.json_reply import parse_json_object
    assert parse_json_object(raw) == {"a": value}


def test_json_illisible_donne_un_objet_vide():
    from llm.json_reply import parse_json_object
    assert parse_json_object(None) == parse_json_object("rien") == parse_json_object('{"a": ') == {}


def test_connexion_http_reutilisee():
    import httpx
    from llm.connectors import _http
    assert _http(httpx.Client) is _http(httpx.Client)


# ---------------- Garde-fou de signature ----------------

@pytest.mark.parametrize("patched, refused", [
    ("def f(a, b=None):\n    pass\n", False),          # valeur par défaut corrigée (B006)
    ("def f(a, b=[], c=1):\n    pass\n", False),       # paramètre facultatif ajouté
    ("def f(a):\n    pass\n", True),                   # supprimé
    ("def f(x, b=[]):\n    pass\n", True),             # renommé
    ("def f(a, b):\n    pass\n", True),                # devenu obligatoire
])
def test_signature(patched, refused):
    from repair.patch_guards import changed_signature
    assert bool(changed_signature("def f(a, b=[]):\n    pass\n", patched)) is refused


# ---------------- Clonage ----------------

def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


def test_clone_sans_les_dependances_commitees(tmp_path, monkeypatch):
    from analyzer.repo_diagnostic import diagnose_repo
    from analyzer.repo_loader import RepoLoader
    origin = tmp_path / "origin"
    _write(origin, {"app.py": "x = 1\n", "env/reglages.py": "y = 1\n", "venv/pyvenv.cfg": "v\n",
                    "venv/Lib/gros.py": "z = 1\n", "front/node_modules/m.js": "1\n"})
    _git(origin, "init", "-q")
    _git(origin, "add", "-Af")
    _git(origin, "commit", "-qm", "c")
    # l'URL https est redirigée vers le dépôt local : aucun réseau
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{origin.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://exemple.test/depot")
    path, commit = RepoLoader(base_workspace_dir=str(tmp_path / "ws")).clone_repository("https://exemple.test/depot")
    files = {os.path.relpath(os.path.join(d, f), path).replace("\\", "/")
             for d, _, names in os.walk(path) for f in names if ".git" not in d}
    assert files == {"app.py", "env/reglages.py", "venv/pyvenv.cfg"} and len(commit) == 40
    assert any("Environnement virtuel" in n for n in diagnose_repo(path))


def test_annulation_pendant_le_clonage(tmp_path):
    import sys
    from analyzer.repo_loader import RepoLoader, RepoLoaderError
    loader = RepoLoader(base_workspace_dir=str(tmp_path))
    loader.should_stop = lambda: True
    slow = [sys.executable, "-c", "import time; time.sleep(30)"]
    t0 = time.monotonic()
    with pytest.raises(RepoLoaderError, match="annulé"):
        loader._run_git(slow, dict(os.environ), t0 + 60)
    loader.should_stop = lambda: False
    with pytest.raises(subprocess.TimeoutExpired):
        loader._run_git(slow, dict(os.environ), t0)
    assert time.monotonic() - t0 < 15


def test_seules_les_vieilles_copies_sont_purgees(tmp_path):
    from analyzer.repo_loader import RepoLoader
    _write(tmp_path, {"patch_iso_a/x.py": "", "jobs/x.py": ""})
    os.utime(tmp_path / "patch_iso_a", (0, 0))           # date héritée du dépôt d'origine : copie pourtant récente
    loader = RepoLoader(base_workspace_dir=str(tmp_path))
    loader._purge_leftovers()
    assert (tmp_path / "patch_iso_a").exists()
    loader._purge_leftovers(days=-1)
    assert not (tmp_path / "patch_iso_a").exists() and (tmp_path / "jobs").exists()


# ---------------- Corrections appliquées ensemble ----------------

def _patch(n, search, replace, test):
    return RepairPatch(patch_id=f"P{n}", defect_id=f"DEF-{n}", file_path="calc.py", search_block=search,
                       replace_block=replace, explanation="x", repro_test_code=test,
                       repro_test_file="tests/test_repro_calc.py", is_syntax_valid=True)


def test_corrections_verifiees_ensemble(tmp_path):
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import TestBaseline, ValidationAgent
    repo = tmp_path / "repo"
    _write(repo, {"calc.py": "def f():\n    return 1\n\n\ndef g():\n    return 1\n",
                  "tests/test_calc.py": "from calc import f, g\n\n\ndef test_ecart():\n    assert abs(f() - g()) < 2\n"})
    agent = ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=str(tmp_path / "ws"))
    baseline = TestBaseline(test_run=TestRunResult(passed=1, passed_tests=["tests.test_calc::test_ecart"]))
    a = _patch(1, "def f():\n    return 1", "def f():\n    return 2",
               "from calc import f\n\n\ndef test_f():\n    assert f() == 2\n")
    b = _patch(2, "def g():\n    return 1", "def g():\n    return 0",
               "from calc import g\n\n\ndef test_g():\n    assert g() == 0\n")
    c = _patch(3, "def g():\n    return 1", "def g():\n    return 3",
               "from calc import g\n\n\ndef test_g():\n    assert g() == 3\n")
    assert agent.validate_together(str(repo), [a, c], baseline) is None
    assert "test_ecart" in agent.validate_together(str(repo), [a, b], baseline)   # chacune bonne, ensemble non
    assert "DEF-3" in agent.validate_together(str(repo), [b, c], baseline)        # mêmes lignes


# ---------------- Diff exporté ----------------

def test_chemins_en_slash_et_diff_applicable(tmp_path):
    from analyzer.project_profiler import ProjectProfiler
    from analyzer.static_analyzer import StaticAnalyzer
    from repair.patch_generator import PatchGenerator
    code = "def f(x=[]):\n    return x\n"
    _write(tmp_path, {"pkg/m.py": code, "tests/test_m.py": "def test_a():\n    assert True\n"})
    profile = ProjectProfiler().build("x", str(tmp_path))
    found = StaticAnalyzer()._analyze_python_ruff(tmp_path.resolve())
    assert "pkg/m.py" in profile.source_files and profile.test_profile.test_files == ["tests/test_m.py"]
    path = next(c.file_path for c in found if c.linter_rule == "B006")
    diff = PatchGenerator._compute_unified_diff(None, code, code.replace("[]", "()"), path)
    _git(tmp_path, "init", "-q")
    (tmp_path / "c.diff").write_text(diff, encoding="utf-8", newline="\n")
    _git(tmp_path, "apply", "--check", "c.diff")          # lève une erreur si git refuse le diff


# ---------------- Rapport Jarvis (dépôt réel) : faux bugs et installation ----------------

def _llm(line, text):
    from core.schemas import DefectCandidate, DefectType, DetectionSource
    return DefectCandidate(id=f"D{line}", file_path="g.py", line_start=line, line_end=line, code_snippet="x",
                           defect_type=DefectType.RUNTIME_ERROR, linter_rule="LLM_DETECT", description=text,
                           evidence="AttributeError", confidence=0.95, detection_source=DetectionSource.LLM)


def test_methode_de_classe_jamais_dite_non_definie_meme_si_l_ia_insiste(tmp_path):
    from types import SimpleNamespace
    from analyzer.defect_triage import DefectTriager, crosscheck_class_members, file_context
    code = "class G:\n    def __init__(self):\n        s = self.px\n        t = self.zz\n\n    def px(self, p):\n        return p\n"
    _write(tmp_path, {"g.py": code})
    found = crosscheck_class_members(str(tmp_path), [_llm(3, "self.px n'est ni défini"), _llm(4, "self.zz non défini")])
    assert [c.triage_verdict for c in found] == ["NOISE", None]
    says_real = SimpleNamespace(chat=lambda prompt: (
        '{"verdicts": [{"id": "D3", "verdict": "REAL"}, {"id": "D4", "verdict": "REAL"}]}', "m"))
    assert [c.triage_verdict for c in DefectTriager(router=says_real).triage(str(tmp_path), found)] == ["NOISE", "REAL"]
    assert "px" in file_context(code)


def test_type_inconnu_de_mypy_n_est_pas_un_bug(tmp_path):
    from analyzer.static_analyzer import StaticAnalyzer
    _write(tmp_path, {"m.py": "import ast, operator\nOPS = {ast.Add: operator.add, ast.USub: operator.neg}\n\n\n"
                              "def f(node):\n    return OPS[type(node.op)](1, 2)\n"})
    assert StaticAnalyzer()._analyze_python_mypy(tmp_path.resolve()) == []


def test_nom_courant_de_typing_importe_automatiquement():
    from repair.patch_guards import resolve_missing_imports
    assert resolve_missing_imports("X = {}\n", "X: Any = json.loads(zut)\n") == (
        ["from typing import Any", "import json"], ["zut"])


def test_installation_garde_les_telechargements(tmp_path, monkeypatch):
    from validation import sandbox_runner
    _write(tmp_path, {"requirements.txt": "x\n"})
    seen = {}

    def fake_run(cmd, **kw):
        if "pip install" not in cmd[-1]:      # pose du filtre réseau
            return subprocess.CompletedProcess(cmd, 0, stdout="")
        seen["script"] = cmd[-1]
        raise subprocess.TimeoutExpired(cmd, 1)

    runner = sandbox_runner.SandboxRunner(mode="docker")
    monkeypatch.setattr(runner, "ensure_ready", lambda: None)
    monkeypatch.setattr(runner, "_kill", lambda name: None)
    monkeypatch.setattr(sandbox_runner.subprocess, "run", fake_run)
    runner._volumes.add(runner._volume("deps"))
    result = runner.prepare_dependencies(str(tmp_path), str(tmp_path / "deps"))
    assert not result.success and "relancez" in result.message
    assert "PIP_CACHE_DIR=/deps/.pip-cache" in seen["script"] and "! -name .pip-cache" in seen["script"]


def test_cache_ignore_si_le_volume_docker_a_disparu(tmp_path, monkeypatch):
    """Après « docker volume prune », le repère .ok seul ferait tourner les tests sans aucun paquet."""
    from validation.sandbox_runner import SandboxRunner
    runner = SandboxRunner(mode="docker")
    monkeypatch.setattr(runner, "_has_volume", lambda d: False)
    (tmp_path / ".ok").write_text("ok", encoding="utf-8")
    assert not runner.deps_ready(str(tmp_path))
    (tmp_path / "flask").mkdir()                       # ancien cache, encore sur le disque
    assert runner.deps_ready(str(tmp_path))


def test_modeles_lents_en_dernier_recours(monkeypatch):
    from types import SimpleNamespace
    from llm.llm_router import LLMRouter
    router = LLMRouter(task="patch")
    router.cloud = [SimpleNamespace(model=m, label=m, url="u", api_key="k")
                    for m in ("nvidia/nemotron-3-ultra:free", "gemini-3-flash-preview", "gemini-3.5-flash-lite")]
    assert router._ordered_cloud()[0].model == "gemini-3.5-flash-lite"


def test_controle_par_outil_n_est_pas_une_preuve():
    from types import SimpleNamespace as NS
    from core.schemas import DefectStatus, ValidationVerdict
    from orchestrator.evidence import tool_checked
    def outcome(rule, passed=5):
        return NS(status=DefectStatus.AUDIT_ONLY, defect=NS(linter_rule=rule),
                  final_patch=NS(is_syntax_valid=True, static_issues=[]),
                  validation=NS(verdict=ValidationVerdict.AUDIT_ONLY, repro_test_before=False, repro_test_after=False,
                                regression_scope="full", regression_found=False, tests_passed_after=passed, reason=""))
    assert tool_checked(outcome("F821"))
    assert not tool_checked(outcome("LLM_DETECT")) and not tool_checked(outcome("F821", passed=0))


def test_deuxieme_essai_change_de_modele():
    from types import SimpleNamespace as NS
    from llm.llm_router import LLMRouter
    router = LLMRouter(task="patch")
    asked = []
    def conn(name):
        def chat(messages, temperature):
            asked.append(name)
            return NS(ok=True, content="{}", latency_s=1.0, status=200, error="", tokens_in=1, tokens_out=1, retry_after=None)
        return NS(model=name, label=name, name=f"{name} [Cloud]", url=name, api_key="k", until=0.0, chat=chat)
    router.cloud = [conn("a"), conn("b")]
    router._record = lambda *args, **kw: None
    assert router.chat("x")[1] == "a [Cloud]"
    assert router.chat("x", avoid="a [Cloud]")[1] == "b [Cloud]"


# ---------------- Dépôt de scripts (cas réel qxresearch-event-1 : 0 correction prouvée sur 20) ----------------

def test_import_etoile_de_tkinter_n_est_pas_un_defaut(tmp_path):
    pytest.importorskip("tkinter")
    from analyzer.defect_filter import is_hygiene
    from analyzer.static_analyzer import StaticAnalyzer
    _write(tmp_path, {"a.py": "from tkinter import *\nb = Button()\npyautogui.screenshot()\n",
                      "b.py": "from inconnu import *\nMachin()\n"})
    found = StaticAnalyzer()._analyze_python_ruff(tmp_path)
    undefined = [(c.file_path, c.line_start) for c in found if c.linter_rule == "F821"]
    assert undefined == [("a.py", 3)]                                     # pyautogui : vrai bug
    assert not any(c.linter_rule == "F405" and c.file_path == "a.py" for c in found)   # Button : aucun
    assert all(is_hygiene(c) for c in found if c.linter_rule == "F405")   # module inconnu : jamais prioritaire


def test_un_script_au_nom_impossible_peut_etre_teste(tmp_path, monkeypatch):
    from repair import patch_guards
    from repair.patch_generator import PatchGenerator
    source = ("import requests\nimport moviepy.editor\nfrom tkinter import *\nroot = Tk()\n"
              "r = requests.get('http://x')\nv = moviepy.editor.VideoFileClip('')\n"
              "def shot():\n    return pyautogui.screenshot()\n")
    path = "Mes Scripts/source-code.py"
    _write(tmp_path, {path: source})
    externals = patch_guards.script_modules(source, path)
    assert externals == ["moviepy.editor", "requests", "tkinter"]
    assert patch_guards.script_modules("import requests\ndef f():\n    pass\n", "pkg/mod.py") is None   # module normal : inchangé
    rule = PatchGenerator._script_test_rule(path, patch_guards.stub_code(source, externals))
    code = rule[rule.index("import importlib.util"):rule.index("   - Puis écris")]
    ns: dict = {}
    exec(code, ns)   # le code imposé à l'IA doit charger le vrai fichier
    monkeypatch.chdir(tmp_path)
    ns["simuler"](monkeypatch)
    mod = ns["charger"](monkeypatch)
    assert ns["sys"].modules["requests"].get.call_args.kwargs.get("timeout") is None
    with pytest.raises(NameError):   # le vrai défaut n'est pas masqué par la simulation
        mod.shot()


def test_patchs_faux_acceptes_a_tort_sont_refuses():
    from repair.patch_guards import broken_by_patch
    before = "audio = video.audio\naudio.write('x')\n"
    assert broken_by_patch(before, "if video.audio is not None:\n    audio = video.audio\naudio.write('x')\n")
    assert not broken_by_patch(before, "audio = video.audio\nif audio is not None:\n    audio.write('x')\n")
    assert broken_by_patch("f('a')\n", "f(\text = 'a')\n")             # « \text » du JSON
    assert not broken_by_patch("f('a')\n", "f('\ta')\n")


def test_controle_du_schema_accepte_pour_s310():
    from repair.patch_guards import unresolved_linter_defect
    before = "from urllib.request import urlopen\ndef f(u):\n    return urlopen(u)\n"
    good = before.replace("    return", "    if not u.startswith(('http://', 'https://')):\n        raise ValueError(u)\n    return")
    assert unresolved_linter_defect(before, good, "S310", 3) is None
    assert unresolved_linter_defect(before, before + "x = 1\n", "S310", 3)


def test_un_patch_qui_ne_compile_pas_est_invalide():
    from repair.patch_generator import PatchGenerator
    check = PatchGenerator._check_syntax
    assert not check(None, "if x:\n    continue\n", "python")   # cas réel : « continue » hors d'une boucle
    assert check(None, "for x in y:\n    continue\n", "python")
