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


@pytest.fixture(autouse=True)
def _sequential_repair_by_default(monkeypatch):
    """Les faux validateurs des tests rejouent des verdicts dans l'ordre : réparation séquentielle par défaut
    (résultats déterministes). Les tests du mode parallèle remettent REPAIR_WORKERS eux-mêmes."""
    try:
        from core.config import settings
        monkeypatch.setattr(settings, "REPAIR_WORKERS", 1)
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _no_detection_cache(monkeypatch):
    """Le cache de détection écrit sur disque : désactivé par défaut pour que les tests restent indépendants."""
    try:
        from core.config import settings
        monkeypatch.setattr(settings, "DETECT_CACHE", False)
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _no_rag_localization(monkeypatch):
    """Le RAG de localisation charge un modèle d'embeddings : désactivé par défaut, injecté dans ses propres tests."""
    try:
        from core.config import settings
        monkeypatch.setattr(settings, "DETECT_RAG_LOCALIZE", False)
    except Exception:
        pass
    yield
