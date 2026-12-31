"""
Tests du « test d'abord » : le test de reproduction est vérifié ROUGE sur le code d'origine
AVANT de générer le patch (le patch reçoit ce test imposé).
Lancer : pytest tests/test_us13_tdd_first.py -q
"""

import sys
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.config import settings
from core.schemas import DefectStatus, ValidationVerdict
from orchestrator.evidence import evidence_level
from test_us08_pipeline import GOOD, FakeGenerator, FakeValidator, build

TEST = ("from pricing import calculate_discount\n\ndef test_x():\n    assert calculate_discount(100, 30) == 100.0\n",
        "tests/test_repro_pricing.py")


class TddGenerator(FakeGenerator):
    def __init__(self, tests):
        super().__init__([GOOD])
        self.tests, self.test_calls, self.test_feedbacks, self.fixed = list(tests), 0, [], []

    def generate_repro_test(self, candidate, analysis, source_code, feedback=""):
        self.test_feedbacks.append(feedback)
        item = self.tests[min(self.test_calls, len(self.tests) - 1)]
        self.test_calls += 1
        return item

    def generate(self, candidate, analysis, source_code, patch_index=1, feedback="", fixed_test=None):
        self.fixed.append(fixed_test)
        return super().generate(candidate, analysis, source_code, patch_index, feedback)


class TddValidator(FakeValidator):
    def __init__(self, statuses):
        super().__init__([ValidationVerdict.ACCEPTED])
        self.statuses, self.red_calls = list(statuses), 0

    def check_repro_red(self, repo, code, path, baseline, defect=None):
        s = self.statuses[min(self.red_calls, len(self.statuses) - 1)]
        self.red_calls += 1
        return s, f"detail {s}"


def test_test_rouge_valide_est_impose_au_patch():
    gen, val = TddGenerator([TEST]), TddValidator(["RED"])
    o = build(generator=gen, validator=val)[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED
    assert gen.fixed == [TEST[0]] and gen.test_calls == 1 and val.red_calls == 1


def test_test_invalide_regenere_puis_abandon_sans_preuve(monkeypatch):
    monkeypatch.setattr(settings, "TDD_MAX_TEST_TRIES", 2)
    gen, val = TddGenerator([TEST]), TddValidator(["INVALID", "INVALID"])
    build(generator=gen, validator=val)[0].run("x")
    assert gen.test_calls == 2
    assert "INVALID" in gen.test_feedbacks[1] and gen.test_feedbacks[0] == ""
    assert gen.fixed[0] == ""                       # patch généré SANS test (non prouvable)


def test_test_vert_sur_code_bogue_est_refuse_puis_rouge_accepte():
    gen, val = TddGenerator([TEST]), TddValidator(["GREEN", "RED"])
    build(generator=gen, validator=val)[0].run("x")
    assert gen.fixed[0] == TEST[0] and val.red_calls == 2 and "GREEN" in gen.test_feedbacks[1]


def test_defaut_non_testable():
    gen, val = TddGenerator([None]), TddValidator(["RED"])
    build(generator=gen, validator=val)[0].run("x")
    assert gen.fixed[0] == "" and val.red_calls == 0


def test_desactivable(monkeypatch):
    monkeypatch.setattr(settings, "TDD_FIRST", False)
    gen, val = TddGenerator([TEST]), TddValidator(["RED"])
    build(generator=gen, validator=val)[0].run("x")
    assert gen.fixed == [None] and gen.test_calls == 0


def test_test_defectueux_est_reecrit_et_le_bon_patch_garde():
    """Cas réel (schedule, ligne 296) : le patch corrige l'AttributeError, mais le test plante ensuite sur un oubli à lui."""
    fixed_test = (TEST[0] + "# objet complet\n", TEST[1])

    class Validator(TddValidator):
        def check_repro_red(self, *a, **k):
            return "RED", "E   AttributeError: args\n\nschedule/__init__.py:296: AttributeError\n1 failed"

        def validate(self, repo, patch, baseline, iteration=1):
            self.verdicts = [ValidationVerdict.REJECTED if iteration == 1 else ValidationVerdict.ACCEPTED]
            return super().validate(repo, patch, baseline, iteration).model_copy(
                update={"error_output": f"E   {self.after}: x\n\nschedule/__init__.py:324: {self.after}\n"})

    gen, val = TddGenerator([TEST, fixed_test]), Validator(["RED"])
    val.after = "TypeError"
    o = build(generator=gen, validator=val)[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and gen.fixed == [TEST[0], fixed_test[0]]
    assert "AUTRE erreur" in gen.test_feedbacks[1] and "peut-être correct" in gen.feedbacks[1]

    # Un assert en échec met en cause le PATCH : le test ne bouge pas
    gen, val = TddGenerator([TEST, fixed_test]), Validator(["RED"])
    val.after = "AssertionError"
    build(generator=gen, validator=val)[0].run("x")
    assert gen.fixed == [TEST[0], TEST[0]] and gen.test_calls == 1


def test_memes_tests_casses_a_chaque_essai_signale_un_faux_defaut():
    o = build([ValidationVerdict.REGRESSION])[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FAILED and "Peut-être un faux défaut" in o.reason
    o = build([ValidationVerdict.REGRESSION, ValidationVerdict.REJECTED])[0].run("x").outcomes[0]
    assert "Peut-être un faux défaut" not in o.reason


def test_reponse_vide_une_seconde_chance_avant_non_testable():
    gen, val = TddGenerator([None, TEST]), TddValidator(["RED"])
    o = build(generator=gen, validator=val)[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and gen.test_calls == 2 and gen.fixed == [TEST[0]]


def test_defaut_jamais_reproduit_est_signale():
    inverted = (TEST[0].replace("assert", "with pytest.raises(NameError):"), TEST[1])
    # F821 : Ruff est sûr que le nom manque. Test à l'envers : il attend l'erreur, donc il passe. Aucun n'indique un faux défaut.
    for rule, test, flagged in (("LLM_DETECT", TEST, True), ("F821", TEST, False), ("LLM_DETECT", inverted, False)):
        gen, val = TddGenerator([test]), TddValidator(["GREEN"])
        val.verdicts = [ValidationVerdict.AUDIT_ONLY]
        orch, parts = build(generator=gen, validator=val)
        found = [c.model_copy(update={"linter_rule": rule}) for c in parts["static_analyzer"].analyze("x")]
        parts["static_analyzer"].analyze = lambda *a, found=found, **k: found
        o = orch.run("x").outcomes[0]
        assert o.status == DefectStatus.AUDIT_ONLY and ("Défaut non reproduit" in o.reason) == flagged


def test_situation_forcee_reconnue():
    from orchestrator.evidence import forced_situation
    for code in ("def test_a():\n    job = Job(1)\n    job.next_run = None\n    assert job",
                 "from schedule import _weekday_index\ndef test_a():\n    assert _weekday_index('Monday') == 0",
                 "import schedule\ndef test_a():\n    assert schedule._weekday_index('Monday') == 0"):
        assert forced_situation(code)
    for code in (TEST[0], "pas du python (", "", "def test_a(m):\n    m.get.return_value.status_code = 200\n    assert f(m)",
                 "import sys\ndef test_a():\n    sys.modules['tkinter'].colorchooser = 1\n    assert f()",
                 "class Fake:\n    pass\ndef test_a():\n    x = Fake()\n    x.size = 0\n    assert f(x)",
                 "class TestA:\n    def setup_method(self):\n        self.x = 1"):
        assert forced_situation(code) == ""


def test_nom_ajoute_a_une_bibliotheque_simulee_non_prouve():
    """Cas réel (Jarvis DEF-018) : pyjokes.LanguageNotFoundError n'existait que dans le faux pyjokes ; le patch cassait le programme."""
    from orchestrator.evidence import forced_situation
    test = "import sys\ndef test_a(monkeypatch):\n    monkeypatch.setitem(sys.modules, 'pyjokes', MagicMock())\n    assert f()"
    old = "except pyjokes.pyjokes.LanguageNotFoundError:"
    assert "simule pyjokes" in forced_situation(test, old, "except pyjokes.LanguageNotFoundError:")
    assert forced_situation(test, "x = 1", "from pyjokes import Absent\nx = 1")
    assert forced_situation(test, old, old + "\n    joke = None") == ""          # aucun nom nouveau
    assert forced_situation(test, "x = 1", "x = json.loads(y)") == ""           # bibliothèque non simulée


def test_test_force_une_seconde_chance_puis_protection_non_memorisee():
    """Cas réel (schedule ced26fa9) : 3 corrections « prouvées » sur 4 l'étaient par un test qui forçait un état impossible."""
    forced = (TEST[0].replace("    assert", "    obj.price = None\n    assert"), TEST[1])

    class Generator(TddGenerator):
        def generate(self, *a, fixed_test=None, **k):
            return super().generate(*a, fixed_test=fixed_test, **k).model_copy(update={"repro_test_code": fixed_test})

    # L'IA trouve un test réaliste au 2e essai : preuve normale
    gen = Generator([forced, TEST])
    o = build(generator=gen, validator=TddValidator(["RED"]))[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED and gen.fixed == [TEST[0]] and "obj.price" in gen.test_feedbacks[1]

    # Aucun test réaliste (forcé, vide ou vert) : patch proposé, jamais « prouvé », jamais mémorisé, sans essai de trop
    for second, statuses in ((forced, ["RED"]), (None, ["RED"]), (TEST, ["RED", "GREEN"])):
        gen = Generator([forced, second])
        o = build(generator=gen, validator=TddValidator(statuses))[0].run("x").outcomes[0]
        assert o.status == DefectStatus.AUDIT_ONLY and "Protection" in o.reason and o.experience_id is None
        assert gen.fixed == [forced[0]] and gen.test_calls == 2 and evidence_level(o)["level"] == "L1"


def test_test_force_refuse_pas_de_second_essai():
    forced = (TEST[0].replace("    assert", "    obj.price = None\n    assert"), TEST[1])
    val = TddValidator(["RED"])
    val.verdicts = [ValidationVerdict.REGRESSION]
    gen = TddGenerator([forced])
    o = build(generator=gen, validator=val)[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FAILED and len(o.attempts) == 1 and "Défaut douteux" in o.reason and "REGRESSION" in o.reason


def test_erreur_deplacee_dans_le_test_accuse_le_test():
    """Cas réel (schedule 49eb12a2, DEF-006) : idle_seconds est une propriété, le test l'appelait avec « () »."""
    from types import SimpleNamespace

    from orchestrator.workflow import test_at_fault as at_fault
    red = "schedule/__init__.py:206: TypeError\n1 failed"

    def after(text):
        return at_fault(red, SimpleNamespace(verdict=ValidationVerdict.REJECTED, error_output=text))
    assert after("tests/test_repro___init__.py:14: TypeError\n1 failed")
    assert not after("schedule/__init__.py:210: TypeError\n1 failed")              # le patch est en cause
    assert not after("tests/test_repro___init__.py:14: AssertionError\n1 failed")


def test_echec_identique_avant_et_apres_accuse_le_test():
    """Cas réels (schedule fd58070c) : Job(0) ne lance pas la boucle ; un job sans unité s'arrête sur une autre erreur."""
    from types import SimpleNamespace

    from orchestrator.workflow import test_at_fault as at_fault

    def trace(error, place="tests/test_repro___init__.py:12: Failed"):
        return f">       ligne\nE       {error}\n\n{place}\n1 failed"

    def fault(red, after, verdict=ValidationVerdict.REJECTED, earlier=None):
        result = SimpleNamespace(verdict=verdict, error_output=after)
        return at_fault(red, result, [SimpleNamespace(verdict=ValidationVerdict.REJECTED, error_output=after)]
                        if earlier is None else earlier)
    same = trace("Failed: DID NOT RAISE ValueError")
    assert fault(same, same)
    assert not fault(same, same, earlier=[])       # un seul patch sans effet : le patch est peut-être faux, pas le test
    assert not fault(same, same, earlier=[SimpleNamespace(verdict=ValidationVerdict.REGRESSION, error_output="")])
    assert fault(trace("assert <Job at 0x7f1> is None"), trace("assert <Job at 0x9c2> is None"))
    assert not fault(same, same, ValidationVerdict.REGRESSION)
    assert not fault(trace("assert 3 == 5"), trace("assert 4 == 5"))                      # le patch a changé le résultat
    in_repo = trace("TypeError: x", "schedule/__init__.py:206: TypeError")
    assert not fault(in_repo, in_repo)                                                    # le défaut est toujours là


def test_relecture_un_refus_passe_a_revoir_une_panne_ne_bloque_pas():
    """Cas réel (Jarvis DEF-037) : test vert, mais le patch faisait ignorer un réglage documenté."""
    for answer, status in (('{"verdict": "REFUSER", "raison": "ligne 3"}', DefectStatus.AUDIT_ONLY),
                           ('{"verdict": "GARDER", "raison": "ok"}', DefectStatus.FIXED), ("illisible", DefectStatus.FIXED),
                           (None, DefectStatus.FIXED)):
        orch = build(generator=TddGenerator([TEST]), validator=TddValidator(["RED"]))[0]
        orch.judge_router = SimpleNamespace(chat=lambda answer=answer, **k: (answer, "faux"))
        o = orch.run("x").outcomes[0]
        assert o.status == status, answer
        assert ("ligne 3" in o.reason) == (status == DefectStatus.AUDIT_ONLY)


def test_relecture_voit_les_fonctions_qui_reutilisent_la_valeur():
    """Cas réel (schedule 6e9a8111, DEF-011) : until() réparé, mais _is_overdue() plantait ensuite sur la même valeur."""
    from repair.patch_judge import _context
    source = ("class Job:\n    def until(self, t):\n        self.limit = t\n        if self.limit < now():\n            raise E\n\n"
              "    def late(self, when):\n        return when > self.limit\n\n    def other(self):\n        return 1\n")
    seen = _context(source, "        if self.limit < now():")
    assert "def late" in seen and "def other" not in seen


def test_exception_du_projet_refusee_par_un_test_qui_en_attend_une_autre():
    """Cas réel (schedule 6e9a8111, DEF-034) : le patch était bon, le test attendait ValueError."""
    from orchestrator.workflow import unexpected_exception as unexpected
    test = "with pytest.raises(ValueError):\n    job.seconds.do(f)"
    patch = SimpleNamespace(replace_block="if n <= 0:\n    raise ScheduleError('n')")

    def result(kind, verdict=ValidationVerdict.REJECTED):
        return SimpleNamespace(verdict=verdict, error_output=f"schedule/__init__.py:717: {kind}\n1 failed")
    assert unexpected(test, patch, result("ScheduleError")) == "ScheduleError"
    assert not unexpected(test, patch, result("TypeError"))                            # erreur non voulue : le patch est en cause
    assert not unexpected("assert f() == 1", patch, result("ScheduleError"))           # le test n'attend aucun refus
    assert not unexpected(test, patch, result("ScheduleError", ValidationVerdict.REGRESSION))
