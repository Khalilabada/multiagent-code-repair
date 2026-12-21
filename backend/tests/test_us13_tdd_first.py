"""
Tests du « test d'abord » : le test de reproduction est vérifié ROUGE sur le code d'origine
AVANT de générer le patch (le patch reçoit ce test imposé).
Lancer : pytest tests/test_us13_tdd_first.py -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.config import settings
from core.schemas import DefectStatus, ValidationVerdict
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

    def check_repro_red(self, repo, code, path, baseline):
        s = self.statuses[min(self.red_calls, len(self.statuses) - 1)]
        self.red_calls += 1
        return s, f"detail {s}"


def test_test_rouge_valide_est_impose_au_patch():
    gen, val = TddGenerator([TEST]), TddValidator(["RED"])
    o = build(generator=gen, validator=val)[0].run("x").outcomes[0]
    assert o.status == DefectStatus.FIXED
    assert gen.fixed == [TEST[0]] and gen.test_calls == 1 and val.red_calls == 1


def test_test_invalide_regenere_puis_abandon_sans_preuve():
    gen, val = TddGenerator([TEST]), TddValidator(["INVALID", "INVALID"])
    build(generator=gen, validator=val)[0].run("x")
    assert gen.test_calls == settings.TDD_MAX_TEST_TRIES == 2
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
