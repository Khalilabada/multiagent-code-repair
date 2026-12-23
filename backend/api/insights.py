"""
backend/api/insights.py
Lecture seule : contenu de la mémoire RAG (CdC §7) et mesures du benchmark (CdC §15) pour l'interface.
"""

import json
from functools import lru_cache
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "results"


@lru_cache(maxsize=1)
def _stores():
    # Import paresseux : ChromaDB est lourd et inutile au démarrage de l'API
    from rag.dynamic_memory import DynamicRepairMemory
    from rag.retriever import StaticRAGRetriever
    return StaticRAGRetriever(), DynamicRepairMemory()


def _repo_label(url: str) -> str:
    """proprietaire/depot, ou le seul nom du dossier : jamais un chemin complet du serveur."""
    parts = [p for p in (url or "").replace("\\", "/").removesuffix(".git").split("/") if p]
    return "/".join(parts[-2:]) if (url or "").startswith("http") else "".join(parts[-1:])


def _sheet(sheet_id: str, meta: dict, content: str) -> dict:
    return {"id": sheet_id, "title": meta.get("title", ""), "language": meta.get("language", ""),
            "defect_type": meta.get("defect_type", ""), "rule": meta.get("linter_rule") or "",
            "source": meta.get("source", ""), "content": content}


def memory_overview(static, memory) -> dict:
    sheets = static.collection.get(include=["metadatas", "documents"])
    fixes = [json.loads(m["experience_json"]) for m in memory.collection.get(include=["metadatas"])["metadatas"]]
    refused = [json.loads(m["payload"]) for m in memory.rejected.get(include=["metadatas"])["metadatas"]]
    keep_fix = ("experience_id", "defect_type", "linter_rule", "defect_description", "root_cause", "file_path",
                "search_block", "replace_block", "validation_count", "created_at")
    keep_ref = ("rejection_id", "defect_type", "linter_rule", "defect_description", "file_path",
                "search_block", "replace_block", "reason")
    return {
        "sheets": [_sheet(i, m, d) for i, m, d in zip(sheets["ids"], sheets["metadatas"], sheets["documents"])],
        "experiences": sorted(({**{k: f.get(k) for k in keep_fix}, "repo": _repo_label(f.get("repo_url", ""))} for f in fixes),
                              key=lambda f: f["created_at"] or "", reverse=True),
        "rejections": [{**{k: r.get(k) for k in keep_ref}, "repo": _repo_label(r.get("repo_url", ""))} for r in refused],
    }


def memory_search(static, query: str, n_results: int = 5) -> list[dict]:
    """Ce que le RAG statique renverrait aux agents pour cette requête, avec la distance (petite = proche)."""
    return [{**_sheet(r["id"], r["metadata"], r["content"]), "distance": round(r["distance"], 3)}
            for r in static.retrieve(query, language="python", n_results=n_results)]


def benchmark_runs(directory: Path = RESULTS_DIR) -> list[dict]:
    """Mesures enregistrées, la plus récente d'abord. Un fichier illisible est ignoré."""
    runs = []
    for path in sorted(directory.glob("benchmark_*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = [{k: r.get(k) for k in ("case", "verdict", "detected", "treated", "patch_correct", "seconds")}
                    for r in data["rows"]]
            runs.append({"id": path.stem, "meta": data["meta"], "summary": data["summary"], "rows": rows,
                         # Les cas réels viennent d'un historique git public ; les synthétiques s'appellent c01, c02...
                         "real": any(not str(r["case"]).startswith("c0") for r in rows)})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return runs
