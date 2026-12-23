"""
backend/tests/test_us17_click_lessons.py
Leçons de l'analyse réelle de pallets/click (0 correction, 2 avertissements S603 traités en premier,
135 s perdues sur des quotas/timeouts, test « rouge » par accident). Aucun réseau.
"""

import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import llm.connectors as conn_mod
from analyzer.defect_filter import DefectFilter, is_hygiene
from core.schemas import DefectCandidate, DefectType
from llm.connectors import CloudConnector


def cand(i, typ, rule, src="linter", conf=0.95):
    return DefectCandidate(id=f"X{i}", language="python", file_path="m.py", line_start=i, line_end=i,
                           code_snippet="x", defect_type=typ, linter_rule=rule, description="d",
                           evidence="e", confidence=conf, detection_source=src)


def test_avertissements_subprocess_passent_apres_les_vrais_bugs():
    s603 = cand(1, DefectType.SECURITY, "S603")
    s607 = cand(2, DefectType.SECURITY, "S607")
    assert is_hygiene(cand(9, DefectType.SECURITY, "S606"))   # vu sur click : « démarrer un processus sans shell »
    logic = cand(3, DefectType.LOGIC_ERROR, "", "llm", conf=0.70)
    sql = cand(4, DefectType.SECURITY, "S608")
    assert is_hygiene(s603) and is_hygiene(s607) and not is_hygiene(sql)
    ordered = [c.line_start for c in DefectFilter()._sort([s603, s607, logic, sql])]
    assert ordered[:2] == [4, 3] or set(ordered[:2]) == {3, 4}
    assert set(ordered[2:]) == {1, 2}


class FakeResp:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers = status, body or {}, {}

    def json(self):
        return self._body


def patch_client(monkeypatch, plan):
    calls = {"n": 0}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            calls["n"] += 1
            item = plan[min(calls["n"] - 1, len(plan) - 1)]
            if isinstance(item, Exception):
                raise item
            return item

    monkeypatch.setattr(conn_mod.httpx, "Client", Client)
    return calls


def mk():
    sleeps = []
    return CloudConnector("T", "http://x/v1/chat/completions", "k", "m", sleep=sleeps.append), sleeps


def test_quota_429_sans_reessai_quand_un_autre_fournisseur_existe(monkeypatch):
    calls = patch_client(monkeypatch, [FakeResp(429)])
    c, sleeps = mk()
    c.fast_fail = True
    res = c.chat([{"role": "user", "content": "x"}])
    assert not res.ok and calls["n"] == 1 and sleeps == []


def test_sans_alternative_les_reessais_restent_actifs(monkeypatch):
    calls = patch_client(monkeypatch, [FakeResp(429)])
    c, sleeps = mk()
    res = c.chat([{"role": "user", "content": "x"}])
    assert not res.ok and calls["n"] == 3 and len(sleeps) == 2


def test_timeout_bascule_tout_de_suite(monkeypatch):
    calls = patch_client(monkeypatch, [TimeoutError("The read operation timed out")])
    c, sleeps = mk()
    c.fast_fail = True
    assert not c.chat([{"role": "user", "content": "x"}]).ok
    assert calls["n"] == 1 and sleeps == []


def test_le_routeur_bascule_sur_le_fournisseur_suivant_sans_attendre():
    from llm.llm_router import LLMRouter

    seen = []

    class Conn:
        def __init__(self, name, ok):
            self.label, self.model, self.name, self.ok, self.until, self.fast_fail = name, name, name, ok, 0.0, False

        def chat(self, messages, temperature):
            seen.append((self.label, self.fast_fail))
            return SimpleNamespace(ok=self.ok, content="{}" if self.ok else None, latency_s=0.0, tokens_in=1,
                                   tokens_out=1, estimated=True, error="429", status=429)

    r = LLMRouter.__new__(LLMRouter)
    r.task, r.cooldown = "detection", 60
    r.tracker = SimpleNamespace(record=lambda call: None)
    r.cloud = [Conn("A", False), Conn("B", True)]
    out = r._try_cloud([{"role": "user", "content": "x"}], 0.1)
    assert out is not None and out[0] == "{}"
    # A sait qu'une alternative existe (bascule immédiate) ; B, devenu le dernier recours, garde ses réessais
    assert seen == [("A", True), ("B", False)]
    assert r.cloud[0].until > time.monotonic()          # A est mis en pause (cooldown)


# ---------------- test rouge par accident ----------------

def test_test_rouge_pour_une_mauvaise_raison_est_invalide(monkeypatch, tmp_path):
    from validation.validation_agent import ValidationAgent

    class Runner:
        mode, image = "docker", "img"

        def run_pytest(self, *a, **k):
            return self.result

    class Patcher:
        def create_isolated_workspace(self, p):
            return p

        def cleanup(self, p):
            pass

    agent = ValidationAgent.__new__(ValidationAgent)
    agent.runner, agent.patcher = Runner(), Patcher()
    monkeypatch.setattr(ValidationAgent, "_write_test_file", staticmethod(lambda iso, f, c: "t.py"))
    baseline = SimpleNamespace(sandbox_error=None, sandbox_image="img", deps_dir="d")

    def run_with(output, failed=1, errors=0):
        Runner.result = SimpleNamespace(all_passed=False, failed=failed, passed=0, errors=errors, exit_code=1,
                                        timed_out=False, output=output)
        return agent.check_repro_red("repo", "code", "t.py", baseline)[0]

    assert run_with("E   NameError: name 'SecurityError' is not defined") == "INVALID"
    assert run_with("E   ModuleNotFoundError: No module named 'x'") == "INVALID"
    agent._verified_red = set()
    assert run_with("E   AssertionError: assert 70.0 == 100.0") == "RED"
    assert ("repo", "code") in agent._verified_red   # validate() ne le relancera pas

    # Cas réels (schedule) : le test doit échouer DANS la fonction signalée, pas pendant sa propre préparation
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "m.py").write_text("def ok():\n    pass\n\ndef bug():\n    x = 1\n    return y\n", encoding="utf-8")
    defect = SimpleNamespace(file_path="pkg/m.py", line_start=6, line_end=6, description="y absent", evidence="", code_snippet="")

    def on_defect(output):
        Runner.result = SimpleNamespace(all_passed=False, failed=1, passed=0, errors=0, exit_code=1, timed_out=False, output=output)
        return agent.check_repro_red(str(tmp_path), "code", "t.py", baseline, defect=defect)[0]

    assert on_defect("E   ScheduleError: no scheduler\n\npkg/m.py:2: ScheduleError") == "INVALID"
    assert on_defect("E   AttributeError: no setter\n\ntests/t.py:6: AttributeError") == "INVALID"
    assert on_defect("E   TypeError: x\n\npkg/m.py:5: TypeError") == "RED"
    assert on_defect("E   NameError: name 'y' is not defined\n\npkg/m.py:6: NameError") == "RED"
    assert on_defect("E   NameError: name 'z' is not defined\n\ntests/t.py:3: NameError") == "INVALID"
    assert on_defect("E   AssertionError: assert 1 == 2\n\ntests/t.py:3: AssertionError") == "RED"
    # Attribut inventé par le test, même caché derrière pytest.fail (schedule 49eb12a2 : every().Monday)
    hidden = "E   AttributeError: 'Job' object has no attribute '{}'\n\ntests/t.py:6: AttributeError\n\nE   Failed: x\n\ntests/t.py:8: Failed"
    assert on_defect(hidden.format("Monday")) == "INVALID"
    assert on_defect(hidden.format("y")) == "RED"                            # le défaut parle de ce nom : c'est bien lui
    assert run_with("PluginValidationError", failed=0) == "INVALID"         # pytest planté : aucun test exécuté
    assert run_with("E   ZeroDivisionError: division by zero") == "RED"     # le défaut lui-même plante : valide


def test_suite_trop_longue_n_est_pas_un_environnement_casse():
    from core.schemas import TestRunResult
    from validation.validation_agent import TestBaseline

    slow = TestBaseline(test_run=TestRunResult(mode="docker", timed_out=True, errors=1, duration_seconds=300),
                        install_ok=True)
    assert not slow.environment_broken            # validation ciblée possible, mauvais patchs refusables
    bad_install = TestBaseline(test_run=TestRunResult(mode="docker", timed_out=True, errors=1), install_ok=False)
    assert bad_install.environment_broken
    no_tests_run = TestBaseline(test_run=TestRunResult(mode="docker", errors=3, exit_code=2), install_ok=True)
    assert no_tests_run.environment_broken        # collecte cassée : toujours détectée
