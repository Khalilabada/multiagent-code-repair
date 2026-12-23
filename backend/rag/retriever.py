
import math
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from rag.client import open_client
from rag.indexer import StaticRAGIndexer


MIN_SCORE = 4.2   # réglé avec benchmark/rag_quiz.py ; en dessous, la fiche n'a que des mots communs avec le défaut
_STOP = frozenset("dans avec pour une des les est sont que qui sur par pas the and from def self aux ses cette plus sans "
                  "tout tous comme mais llm detect".split())   # LLM_DETECT : fausse règle des défauts trouvés par l'IA


def _words(text: str) -> list[str]:
    """Mots sans accents, réduits à 6 lettres (« fermé » et « fermée » se rejoignent), plus les opérateurs // et ==."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [w[:6] for w in re.findall(r"[a-z0-9]+|//|==", plain) if (len(w) > 2 or not w.isalnum()) and w not in _STOP]


class StaticRAGRetriever:
    """
    Moteur de recherche interrogeant la base de connaissances ChromaDB.
    """

    def __init__(self, persist_dir: str | None = None):
        if persist_dir:
            self.persist_dir = Path(persist_dir).resolve()
        else:
            self.persist_dir = Path(__file__).resolve().parent.parent / settings.CHROMA_PERSIST_DIR
            StaticRAGIndexer().index_all_from_loader()   # premier lancement ou fiches modifiées : la base suit le corpus

        self.client = open_client(self.persist_dir)

        self.collection_name = settings.CHROMA_STATIC_COLLECTION
        self.collection = self.client.get_or_create_collection(name=self.collection_name)

    def retrieve(
        self,
        query: str,
        language: str | None = None,
        n_results: int = 2
    ) -> list[dict]:
        """
        Fiches les plus proches, avec filtre optionnel par langage ; liste vide si aucune ne correspond.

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

        # Recherche par mots (BM25) : le modèle d'embedding, prévu pour l'anglais, donnait toujours une fiche, même
        # absurde. Mesuré (benchmark/rag_quiz.py) : elle classe mieux nos fiches françaises et sait se taire.
        # shortcut: tout est relu à chaque appel, garder l'index en mémoire au-delà de quelques centaines de fiches.
        sheets = self.collection.get()
        texts = [Counter(_words(doc)) for doc in sheets["documents"]]
        sizes = [sum(words.values()) for words in texts]
        average = sum(sizes) / len(sizes) or 1
        spread = Counter(word for words in texts for word in words)
        wanted = set(_words(query)) & spread.keys()   # un mot absent de toutes les fiches (nom de variable) ne dit rien
        named = set(re.findall(r"[\w-]+", query.lower())) - {"none"}   # « NONE » = fiche sans règle, pas le None de Python
        found = []
        for doc_id, doc, meta, words, size in zip(sheets["ids"], sheets["documents"], sheets["metadatas"], texts, sizes):
            if language and meta.get("language") not in (language.lower().strip(), "universal"):
                continue
            score = sum(math.log(1 + (len(texts) - spread[w] + 0.5) / (spread[w] + 0.5))
                        * words[w] * 2.2 / (words[w] + 1.2 * (0.25 + 0.75 * size / average)) for w in wanted & words.keys())
            score /= math.sqrt(len(wanted) or 1)   # une longue question additionne des mots communs sans être plus proche
            if (meta.get("linter_rule") or "").lower() in named:   # même règle Ruff : la fiche est la bonne, d'office en tête
                score += 100
            if score >= MIN_SCORE:
                found.append({"id": doc_id, "content": doc, "metadata": meta, "distance": round(1 / (1 + score), 4),
                              "relevance_score": round(score, 4)})
        return sorted(found, key=lambda sheet: -sheet["relevance_score"])[:n_results]

    def retrieve_for_defect(
        self,
        linter_rule: str | None = None,
        error_message: str | None = None,
        code_snippet: str | None = None,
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