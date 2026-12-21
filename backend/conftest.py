"""
Configuration pytest.
Les suites US01 à US04 et le test E2E sont des scénarios « live » : ils appellent de vrais LLM
et le réseau (clés dans backend/.env). Elles sont ignorées par défaut pour que `pytest` reste
rapide et hermétique ; les activer avec :  RUN_LIVE_TESTS=1 pytest
"""

import os

os.environ.setdefault("JOBS_DIR", "")   # les tests n'écrivent jamais dans le dossier de résultats réel

collect_ignore = []
if os.getenv("RUN_LIVE_TESTS") != "1":
    collect_ignore += [
        "tests/test_us01_pipeline.py",
        "tests/test_us02_pipeline.py",
        "tests/test_us03_pipeline.py",
        "tests/test_us04_pipeline.py",
        "tests/test_full_e2e_github.py",
    ]


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_router_stats():
    """Les mesures de latence du routeur sont partagées par le processus : chaque test repart de zéro."""
    try:
        from llm.llm_router import LLMRouter
        LLMRouter._STATS.clear()
    except Exception:
        pass
    yield
