"""
RAG de localisation (A3.3) : « OÙ regarder ? », sans aucun appel LLM.

Le RAG de réparation répond à « comment corriger ce type de bug ? ». Ici, il répond à une autre question :
quand le dépôt est trop gros pour que le détecteur LLM lise toutes les fonctions (quota gratuit limité),
lesquelles lui montrer d'abord ? Chaque morceau de code (sans docstrings ni commentaires) est comparé, par
similarité d'embeddings calculés localement, à des motifs génériques de bugs logiques
(rag/localization_patterns.json). Ce score complète le score de risque lexical.

Utilisé seulement quand le budget ne suffit pas à tout lire : sur un petit dépôt, il ne coûte rien.
En cas d'échec (modèle d'embedding indisponible, mémoire), la détection continue avec le seul score de risque.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path

PATTERNS_FILE = Path(__file__).resolve().parent / "localization_patterns.json"
Embedder = Callable[[list[str]], list[list[float]]]


def load_patterns(path: Path = PATTERNS_FILE) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [f"{p['title']}\n{p['example']}" for p in data.get("patterns", [])]


def default_embedder() -> Embedder:
    """Embeddings locaux de ChromaDB (ONNX, CPU) : déjà installés pour le RAG, aucun service à lancer."""
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
    fn = DefaultEmbeddingFunction()
    return lambda texts: [list(map(float, v)) for v in fn(texts)]


def _cos(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def similarity_scores(chunks: list[str], embed: Embedder | None = None,
                      patterns: list[str] | None = None, max_chars: int = 2000) -> list[float]:
    """Pour chaque morceau : similarité (0..1) avec le motif de bug logique le plus proche."""
    if not chunks:
        return []
    from analyzer.code_units import _code_only
    embed = embed or default_embedder()
    pattern_vectors = embed(patterns if patterns is not None else load_patterns())
    vectors: list[list[float]] = []
    batch = 32
    texts = [_code_only(c)[:max_chars] for c in chunks]
    for i in range(0, len(texts), batch):
        vectors += embed(texts[i:i + batch])
    return [max((_cos(v, p) for p in pattern_vectors), default=0.0) for v in vectors]
