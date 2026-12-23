"""US27 — Le quiz de détection mesure juste : bugs réels, code correct vraiment correct, pannes de l'IA à part."""

import inspect
from collections import Counter
from types import SimpleNamespace

import pytest

from benchmark import detection_quiz as quiz


@pytest.mark.parametrize("index", range(len(quiz.ITEMS)), ids=[i.id for i in quiz.ITEMS])
def test_le_bug_est_reel_et_la_version_correcte_est_correcte(index):
    check = quiz.ITEMS[index].check
    exec(quiz.variant(index, "correct")[0] + check, {})          # noqa: S102 - code écrit dans ce dépôt
    for kind in ("bug", "piege"):
        code, line = quiz.variant(index, kind)
        assert code.splitlines()[line - 1].strip() == quiz.ITEMS[index].bad
        with pytest.raises((AssertionError, AttributeError, IndexError)):
            exec(code + check, {})                                # noqa: S102


def test_aucune_reponse_du_quiz_dans_le_prompt():
    from analyzer.llm_detector import LLMDetector
    prompt = inspect.getsource(LLMDetector._build_detection_prompt)
    for item in quiz.ITEMS:
        assert item.bad not in prompt and item.good not in prompt, item.id


def test_cas_reels_le_morceau_contient_la_ligne_du_bug():
    from benchmark.harness import load_cases
    tasks = {(t[0], t[1]): t for t in quiz.real_tasks()}
    for case in load_cases(real=True):
        first = case.search_block.splitlines()[0]
        _, _, _, code, line, context, _ = tasks[case.id, "bug"]
        assert code.splitlines()[line - 1] == first and context
        assert tasks[case.id, "correct"][3] != code


class _Detector:
    def __init__(self, answer):
        self.sources, self.answer = Counter(), answer

    def detect_in_code(self, path, code):
        found = self.answer(path, code)
        self.sources["aucune réponse" if found is None else "m"] += 1
        return found or []


def _alert(line):
    return SimpleNamespace(line_start=line, line_end=line, description="d", evidence="e", defect_type=SimpleNamespace(value="LOGIC_ERROR"))


def _score(answer):
    return quiz.summarize(quiz.run(_Detector(answer), log=lambda line: None))


def test_score_parfait_muet_bavard_en_panne():
    bugs = {quiz.variant(i, k)[0]: quiz.variant(i, k)[1] for i in range(len(quiz.ITEMS)) for k in ("bug", "piege")}
    keys = ("bugs_trouves", "bugs_trouves_malgre_piege", "code_correct_alerte_a_tort")

    def three(answer):
        score = _score(answer)
        return tuple(score[k] for k in keys)
    assert three(lambda p, c: [_alert(bugs[c])] if c in bugs else []) == (1, 1, 0)
    assert three(lambda p, c: []) == (0, 0, 0)
    assert three(lambda p, c: [_alert(99)]) == (0, 0, 1)          # une alerte ailleurs n'est pas le bug
    broken = _score(lambda p, c: None)
    assert broken["bugs_trouves"] is None and broken["sans_reponse"] == 3 * len(quiz.ITEMS)
