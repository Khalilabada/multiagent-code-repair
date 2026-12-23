
import sys
from pathlib import Path

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from rag.client import open_client
from core.schemas import KnowledgeDocument
from rag.corpus_loader import CorpusLoader


class StaticRAGIndexer:
    """
    Gère l'indexation et la persistance des fiches de connaissances dans ChromaDB.
    """

    def __init__(self, persist_dir: str | None = None):
        # Utiliser le dossier configuré dans core/config.py ou un chemin fourni
        if persist_dir:
            self.persist_dir = Path(persist_dir).resolve()
        else:
            self.persist_dir = Path(__file__).resolve().parent.parent / settings.CHROMA_PERSIST_DIR

        self.persist_dir.mkdir(parents=True, exist_ok=True)

        # Initialisation du client persistant ChromaDB
        self.client = open_client(self.persist_dir)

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
        # shortcut: vecteurs nuls (la recherche se fait par mots, rien à télécharger), à calculer si elle redevient vectorielle
        self.collection.upsert(
            ids=ids,
            embeddings=[[0.0] * 384] * len(ids),
            documents=documents_text,
            metadatas=metadatas
        )

        return len(ids)

    def index_all_from_loader(self) -> int:
        """Indexe dans ChromaDB les fiches du corpus absentes ou modifiées."""
        stored = self.collection.get(include=["documents"])
        known = dict(zip(stored["ids"], stored["documents"]))
        docs = [d for d in CorpusLoader().load_all() if known.get(d.doc_id) != d.to_rag_text()]
        return self.index_documents(docs) if docs else 0

    def get_stats(self) -> dict:
        """Retourne les statistiques de la collection vectorielle."""
        count = self.collection.count()
        return {
            "collection_name": self.collection_name,
            "persist_dir": str(self.persist_dir),
            "total_documents": count
        }


