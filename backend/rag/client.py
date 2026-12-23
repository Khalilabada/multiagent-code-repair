"""Ouverture de la base ChromaDB, partagée par le RAG statique et la mémoire dynamique."""

import threading

import chromadb
from chromadb.config import Settings as ChromaSettings

_LOCK = threading.Lock()


def open_client(path):
    """ChromaDB ne supporte pas deux premières ouvertures simultanées du même dossier (erreur 500 après un démarrage)."""
    with _LOCK:
        return chromadb.PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
