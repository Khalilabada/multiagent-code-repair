
import sys
from pathlib import Path
from typing import Optional
import chromadb
from chromadb.config import Settings as ChromaSettings

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings


class StaticRAGRetriever:
    """
    Moteur de recherche sémantique interrogeant la base de connaissances ChromaDB.
    """

    def __init__(self, persist_dir: Optional[str] = None):
        if persist_dir:
            self.persist_dir = Path(persist_dir).resolve()
        else:
            self.persist_dir = Path(__file__).resolve().parent.parent / settings.CHROMA_PERSIST_DIR

        self.client = chromadb.PersistentClient(
            path=str(self.persist_dir),
            settings=ChromaSettings(anonymized_telemetry=False)
        )

        self.collection_name = settings.CHROMA_STATIC_COLLECTION
        self.collection = self.client.get_or_create_collection(name=self.collection_name)

    def retrieve(
        self,
        query: str,
        language: Optional[str] = None,
        n_results: int = 2
    ) -> list[dict]:
        """
        Recherche sémantique de base avec filtre optionnel par langage.

        Args:
            query    : Texte de recherche (erreur linter, snippet, description).
            language : Langage ('python', 'javascript', 'java', 'go').
            n_results: Nombre maximal de fiches retournées.

        Returns:
            list[dict]: Liste des fiches trouvées avec leur score de similarité.
        """
        if not settings.RAG_ENABLED:      # ablation « sans RAG » (benchmark)
            return []
        if self.collection.count() == 0:
            return []

        # Construction du filtre ChromaDB (langage spécifique OU universel)
        where_filter = None
        if language:
            lang_clean = language.lower().strip()
            where_filter = {
                "$or": [
                    {"language": lang_clean},
                    {"language": "universal"}
                ]
            }

        try:
            results = self.collection.query(
                query_texts=[query],
                n_results=min(n_results, self.collection.count()),
                where=where_filter
            )
        except Exception as e:
            # Fallback sans filtre si la syntaxe de filtre échoue sur ancienne version
            results = self.collection.query(
                query_texts=[query],
                n_results=min(n_results, self.collection.count())
            )

        formatted_results = []
        if results and results["documents"]:
            docs = results["documents"][0]
            metas = results["metadatas"][0] if results["metadatas"] else [{}] * len(docs)
            distances = results["distances"][0] if results.get("distances") else [0.0] * len(docs)
            ids = results["ids"][0] if results["ids"] else [""] * len(docs)

            for doc_id, doc_text, meta, dist in zip(ids, docs, metas, distances):
                formatted_results.append({
                    "id": doc_id,
                    "content": doc_text,
                    "metadata": meta,
                    "distance": dist,
                    "relevance_score": round(1.0 / (1.0 + dist), 4) if dist is not None else 1.0
                })

        return formatted_results

    def retrieve_for_defect(
        self,
        linter_rule: Optional[str] = None,
        error_message: Optional[str] = None,
        code_snippet: Optional[str] = None,
        language: str = "python",
        n_results: int = 2
    ) -> list[dict]:
        """
        Recherche spécialisée pour un défaut détecté par le système.
        Combine la règle linter, le message d'erreur et le code pour maximiser la pertinence.
        """
        query_parts = []
        if linter_rule:
            query_parts.append(f"Règle: {linter_rule}")
        if error_message:
            query_parts.append(f"Erreur: {error_message}")
        if code_snippet:
            query_parts.append(f"Code:\n{code_snippet}")

        combined_query = "\n".join(query_parts) if query_parts else "Software defect repair"
        return self.retrieve(query=combined_query, language=language, n_results=n_results)

    def format_context_for_prompt(self, retrieved_docs: list[dict]) -> str:
        """
        Formate les fiches trouvées en une chaîne prête à être injectée dans le prompt LLM.
        """
        if not retrieved_docs:
            return "Aucune connaissance préalable trouvée dans la base de connaissances."

        context_blocks = []
        for idx, item in enumerate(retrieved_docs, 1):
            meta = item.get("metadata", {})
            header = f"--- [DOCUMENT RAG {idx}] {item['id']} : {meta.get('title', 'Défaut')} (Langage: {meta.get('language', 'N/A')}) ---"
            context_blocks.append(f"{header}\n{item['content']}\n")

        return "\n".join(context_blocks)


#