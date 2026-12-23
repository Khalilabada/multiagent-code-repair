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
def _no_real_network(monkeypatch):
    """Aucun vrai appel LLM pendant les tests (sauf RUN_LIVE_TESTS=1) : avec les clés de backend/.env, un test
    oublié appelait Groq/Gemini/Ollama, consommait le quota du jour et pouvait attendre plusieurs minutes.
    Même situation qu'en CI, où aucune clé n'existe. Le client de test FastAPI a son propre transport : non touché."""
    if os.getenv("RUN_LIVE_TESTS") == "1":
        yield
        return
    import httpx

    def refuse(self, request):
        raise httpx.ConnectError(f"réseau coupé pendant les tests : {request.url.host}", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    yield


@pytest.fixture(autouse=True)
def _reset_router_stats():
    """Les mesures de latence du routeur sont partagées par le processus : chaque test repart de zéro."""
    try:
        from llm.llm_router import LLMRouter
        LLMRouter._STATS.clear()
        LLMRouter._UNTIL.clear()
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


@pytest.fixture(autouse=True, scope="session")
def _separate_docker_volumes():
    """Les tests ont leurs propres volumes de dépendances, supprimés à la fin : jamais ceux des vraies analyses."""
    import contextlib
    import subprocess
    from pathlib import Path
    from validation.sandbox_runner import SandboxRunner

    used, original = set(), SandboxRunner._volume

    def volume(deps_dir):
        name = f"mcr-pytest-{os.getpid()}-{Path(deps_dir).name}"
        used.add(name)
        return name

    SandboxRunner._volume = staticmethod(volume)
    yield
    SandboxRunner._volume = staticmethod(original)
    if used:
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["docker", "volume", "rm", "-f", *used], capture_output=True, timeout=30)
