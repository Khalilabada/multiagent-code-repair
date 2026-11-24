
import sys
from pathlib import Path
from typing import Optional
import chromadb
from chromadb.config import Settings as ChromaSettings

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import KnowledgeDocument
from rag.corpus_loader import CorpusLoader


class StaticRAGIndexer:
    """
    Gère l'indexation et la persistance des fiches de connaissances dans ChromaDB.
    """

    def __init__(self, persist_dir: Optional[str] = None):
        # Utiliser le dossier configuré dans core/config.py ou un chemin fourni
        if persist_dir:
            self.persist_dir = Path(persist_dir).resolve()
        else:
            self.persist_dir = Path(__file__).resolve().parent.parent / settings.CHROMA_PERSIST_DIR

        self.persist_dir.mkdir(parents=True, exist_ok=True)

        # Initialisation du client persistant ChromaDB
        self.client = chromadb.PersistentClient(
            path=str(self.persist_dir),
            settings=ChromaSettings(anonymized_telemetry=False)
        )

        # Collection dédiée au RAG statique
        self.collection_name = settings.CHROMA_STATIC_COLLECTION
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"description": "Base de connaissances statique multi-langages pour la reparation de bugs"}
        )

    def index_documents(self, documents: list[KnowledgeDocument]) -> int:
        """
        Indexe une liste de fiches KnowledgeDocument dans ChromaDB (via upsert pour éviter les doublons).

        Args:
            documents: Liste d'objets KnowledgeDocument validés.

        Returns:
            int: Nombre de fiches indexées avec succès.
        """
        if not documents:
            print("⚠️ Aucun document à indexer.")
            return 0

        ids: list[str] = []
        documents_text: list[str] = []
        metadatas: list[dict] = []

        for doc in documents:
            ids.append(doc.doc_id)
            documents_text.append(doc.to_rag_text())
            metadatas.append({
                "language": doc.language.lower(),
                "defect_type": doc.defect_type.value,
                "linter_rule": doc.linter_rule or "NONE",
                "title": doc.title,
                "source": doc.source,
                "tags": ",".join(doc.tags)
            })

        # upsert garantit la mise à jour sans doublon
        self.collection.upsert(
            ids=ids,
            documents=documents_text,
            metadatas=metadatas
        )

        return len(ids)

    def index_all_from_loader(self) -> int:
        """Charge tout le corpus via CorpusLoader et l'indexe dans ChromaDB."""
        loader = CorpusLoader()
        docs = loader.load_all()
        return self.index_documents(docs)

    def get_stats(self) -> dict:
        """Retourne les statistiques de la collection vectorielle."""
        count = self.collection.count()
        return {
            "collection_name": self.collection_name,
            "persist_dir": str(self.persist_dir),
            "total_documents": count
        }


# =============================================================================
# POINT D'ENTRÉE POUR TEST DIRECT ET INITIALISATION DE LA BASE
# =============================================================================
if __name__ == "__main__":
    indexer = StaticRAGIndexer()
    print("=" * 60)
    print(" 🚀 INDEXATION DU CORPUS STATIQUE DANS CHROMADB (A2.3)")
    print("=" * 60)

    count = indexer.index_all_from_loader()
    stats = indexer.get_stats()

    print(f"  Indexation terminée avec succès !")
    print(f"  Emplacement base : {stats['persist_dir']}")
    print(f"   Collection       : {stats['collection_name']}")
    print(f"  Total fiches     : {stats['total_documents']}")
    print("=" * 60)