"""Routes de la plateforme web : mémoire RAG et mesures (sans LLM ni Docker)."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import insights
from api.app import create_app


class _Col:
    def __init__(self, metas, docs=None):
        self.metas, self.docs = metas, docs or [""] * len(metas)

    def get(self, include):
        return {"ids": [f"KB-{i}" for i in range(len(self.metas))], "metadatas": self.metas, "documents": self.docs}


def test_memoire_sans_chemin_du_serveur(monkeypatch):
    fix = {"experience_id": "EXP-1", "repo_url": "C:\\Users\\moi\\secret\\depot", "created_at": "2026-12-01"}
    ref = {"rejection_id": "REJ-1", "repo_url": "https://github.com/pallets/click.git", "reason": "tests KO"}
    static = SimpleNamespace(
        collection=_Col([{"title": "Fiche"}], ["contenu"]),
        retrieve=lambda q, language, n_results: [{"id": "KB-0", "metadata": {"title": "Fiche"}, "content": "c", "distance": 0.5}])
    memory = SimpleNamespace(collection=_Col([{"experience_json": json.dumps(fix)}]),
                             rejected=_Col([{"payload": json.dumps(ref)}]))
    monkeypatch.setattr(insights, "_stores", lambda: (static, memory))
    client = TestClient(create_app())
    data = client.get("/memory").json()
    assert data["sheets"][0]["title"] == "Fiche"
    assert data["experiences"][0]["repo"] == "depot" and "secret" not in json.dumps(data)
    assert data["rejections"][0]["repo"] == "pallets/click"
    assert client.get("/memory/search", params={"q": "none"}).json()[0]["distance"] == 0.5
    assert client.get("/memory/search", params={"q": "x"}).status_code == 422


def test_mesures_fichier_casse_ignore(tmp_path):
    good = {"meta": {"rag": "full"}, "summary": {"cases": 1}, "rows": [{"case": "bo_1", "verdict": "MISSED"}]}
    (tmp_path / "benchmark_2.json").write_text(json.dumps(good), encoding="utf-8")
    (tmp_path / "benchmark_1.json").write_text("{", encoding="utf-8")
    runs = insights.benchmark_runs(tmp_path)
    assert [r["id"] for r in runs] == ["benchmark_2"] and runs[0]["real"] is True


def test_ouvertures_simultanees_de_la_base_rag(tmp_path):
    """Cas réel : deux requêtes juste après le démarrage -> « Could not connect to tenant », erreur 500."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from rag.client import open_client

    barrier = Barrier(3)

    def go(_):
        barrier.wait()
        return open_client(tmp_path / "chroma").heartbeat()

    with ThreadPoolExecutor(3) as pool:
        assert all(pool.map(go, range(3)))
