"""US35 — Agent Enquêteur : il utilise des outils et ne conclut qu'avec un test qui échoue vraiment."""

from types import SimpleNamespace

import pytest

from benchmark.investigator import investigate, module_name, read, search
from core.schemas import TestRunResult

CODE = "def mean(xs):\n    \"\"\"Moyenne des valeurs.\"\"\"\n    return sum(xs) / (len(xs) + 1)\n\n\ndef reverse_words(s):\n    return s\n"
TEST = "```python\nfrom stats import mean\n\n\ndef test_mean():\n    assert mean([2, 4]) == 3\n```"
CONCLUDE = '{"action": "conclude", "file": "stats.py", "line": 3, "description": "divise par n + 1"}\n' + TEST


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "stats.py").write_text(CODE, encoding="utf-8")
    return str(tmp_path)


def _run(repo, replies, results, **kw):
    """IA et sandbox factices ; rend l'enquête et les questions posées."""
    replies, results, asked = iter(replies), iter(results), []

    def chat(prompt, system_prompt=""):
        asked.append(prompt)
        return next(replies, None), "faux"
    out = investigate(SimpleNamespace(chat=chat), repo, ["stats.py"], "stats.py", 0, CODE, lambda code: next(results), **kw)
    return out, asked


RED, GREEN = TestRunResult(failed=1, output="assert 2.0 == 3"), TestRunResult(passed=1, exit_code=0)


def test_cherche_teste_puis_conclut(repo):
    out, asked = _run(repo, ['Je cherche {ceci}. {"action": "search", "query": "mean"}', '{"action": "test"}\n' + TEST, CONCLUDE], [RED, RED])
    assert out.finding.line == 3 and "def test_mean" in out.finding.test and len(out.steps) == 3
    assert "stats.py:1-3 mean" in asked[1] and "assert 2.0 == 3" in asked[2]   # il voit le vrai résultat


def test_conclusion_sans_echec_reel_refusee(repo):
    out, asked = _run(repo, [CONCLUDE, '{"action": "give_up"}'], [GREEN])
    assert out.finding is None and "CONCLUSION REFUSÉE" in asked[1]


def test_situation_forcee_ou_erreur_d_import_refusee(repo):
    forced = CONCLUDE.replace("    assert", "    stats._cache = None\n    assert").replace("from stats import mean", "import stats\nfrom stats import mean")
    out, asked = _run(repo, [forced, CONCLUDE], [RED, TestRunResult(errors=1)])
    assert out.finding is None and asked[1].count("CONCLUSION REFUSÉE") == 1


def test_budget_borne_et_ia_absente(repo):
    out, _ = _run(repo, ['{"action": "test"}\n' + TEST] * 9, [GREEN] * 9, max_steps=4, max_tests=2)
    assert out.finding is None and out.steps[-1] == "Budget d'actions épuisé" and "refusé" in out.steps[2]
    assert "indisponible" in _run(repo, [], [])[0].steps[0]


def test_outils_limites_aux_sources_du_depot(repo):
    assert "inconnu" in read(repo, ["stats.py"], "../secret.py", 1, 5) and "    3 |     return" in read(repo, ["stats.py"], "stats.py", 1, 5)
    assert search(repo, ["stats.py"], "reverseWords").startswith("stats.py:6-7 reverse_words")
    assert module_name("src/pkg/__init__.py") == "pkg" and module_name("pkg/a.py") == "pkg.a"
