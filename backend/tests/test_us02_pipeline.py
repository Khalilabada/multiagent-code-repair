"""
backend/tests/test_us02_pipeline.py
Test d'intégration unifié pour l'ensemble de l'US02 (RAG Statique).

Valide le pipeline complet :
  1. A2.1 : Validation des contrats Pydantic (KnowledgeDocument).
  2. A2.2 : Chargement et validation du corpus multi-langages (CorpusLoader).
  3. A2.3 : Indexation vectorielle dans ChromaDB (StaticRAGIndexer).
  4. A2.4 : Recherche sémantique multi-langages & génération de contexte (StaticRAGRetriever).
"""

import sys
from pathlib import Path

# Setup du path pour importer core et rag
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from core.schemas import KnowledgeDocument, BuggyFixedExample, DefectType
from rag.corpus_loader import CorpusLoader
from rag.indexer import StaticRAGIndexer
from rag.retriever import StaticRAGRetriever


def separateur(titre: str = "", largeur: int = 65):
    if titre:
        print(f"\n{'=' * largeur}")
        print(f"  {titre}")
        print(f"{'=' * largeur}")
    else:
        print("-" * largeur)


def test_a21_schema():
    """Test A2.1 : Validation du contrat de données Pydantic."""
    separateur("TEST A2.1 — SCHÉMA DE LA BASE DE CONNAISSANCES (KnowledgeDocument)")
    doc = KnowledgeDocument(
        doc_id="KB-TEST-001",
        language="python",
        defect_type=DefectType.RUNTIME_ERROR,
        title="Test Schema Document",
        cause="Cause de test",
        symptoms=["Symptome 1", "Symptome 2"],
        fix_rule="Règle de correction de test",
        examples=[
            BuggyFixedExample(
                description="Exemple test",
                buggy_code="x = 1/0",
                fixed_code="x = 0",
                explanation="Correction"
            )
        ],
        source="Test Source"
    )
    rag_text = doc.to_rag_text()
    assert doc.doc_id == "KB-TEST-001"
    assert "KB-TEST-001" in rag_text
    print(f"  ✅ Schéma Pydantic valide (to_rag_text généré : {len(rag_text)} caractères)")
    print("  ✅ A2.1 — SUCCÈS")


def test_a22_corpus():
    """Test A2.2 : Chargement modulaire du corpus."""
    separateur("TEST A2.2 — CORPUS MODULAIRE MULTI-LANGAGES")
    loader = CorpusLoader()
    docs = loader.load_all()

    print(f"  📚 Total de fiches chargées : {len(docs)}")
    languages = sorted(list(set(d.language for d in docs)))
    print(f"  🌐 Langages couverts        : {', '.join(languages).upper()}")

    assert len(docs) > 0, "Le corpus ne doit pas être vide"
    assert "python" in languages, "Le corpus Python doit être présent"
    assert "java" in languages, "Le corpus Java doit être présent"

    for d in docs[:4]:
        print(f"     • [{d.language.upper():<10}] {d.doc_id:<12} | {d.title[:35]}...")

    print("  ✅ A2.2 — SUCCÈS")
    return docs


def test_a23_indexer(docs):
    """Test A2.3 : Indexation vectorielle dans ChromaDB."""
    separateur("TEST A2.3 — INDEXATION VECTORIELLE CHROMADB")
    indexer = StaticRAGIndexer()
    nb_indexed = indexer.index_documents(docs)
    stats = indexer.get_stats()

    print(f"  📥 Fiches indexées / mises à jour : {nb_indexed}")
    print(f"  🗃️  Collection ChromaDB            : {stats['collection_name']}")
    print(f"  📊 Total fiches dans la base      : {stats['total_documents']}")

    assert stats["total_documents"] >= len(docs)
    print("  ✅ A2.3 — SUCCÈS")


def test_a24_retriever():
    """Test A2.4 : Recherche sémantique multi-langages."""
    separateur("TEST A2.4 — RETRIEVAL SÉMANTIQUE & CONTEXTE LLM")
    retriever = StaticRAGRetriever()

    # Requête test 1 : Python
    q_py = "B006 Do not use mutable data structures for argument defaults"
    res_py = retriever.retrieve(query=q_py, language="python", n_results=1)
    print(f"  🔍 Requête Python : '{q_py}'")
    if res_py:
        print(f"     ➔ Résultat : {res_py[0]['id']} | {res_py[0]['metadata'].get('title')} (score: {res_py[0]['relevance_score']})")
    assert len(res_py) > 0, "La recherche Python doit retourner au moins un résultat"

    # Requête test 2 : Java
    q_java = "String comparison equals null NullPointerException"
    res_java = retriever.retrieve(query=q_java, language="java", n_results=1)
    print(f"\n  🔍 Requête Java   : '{q_java}'")
    if res_java:
        print(f"     ➔ Résultat : {res_java[0]['id']} | {res_java[0]['metadata'].get('title')} (score: {res_java[0]['relevance_score']})")
    assert len(res_java) > 0, "La recherche Java doit retourner au moins un résultat"

    # Test formatage de prompt
    prompt_context = retriever.format_context_for_prompt(res_py)
    assert "DOCUMENT RAG" in prompt_context
    print(f"\n  📝 Contexte formaté pour prompt LLM (extrait) :")
    print(f"     {prompt_context[:120]}...")

    print("  ✅ A2.4 — SUCCÈS")


def run_pipeline():
    separateur("PIPELINE US02 — RAG STATIQUE MULTI-LANGAGES", largeur=65)
    try:
        test_a21_schema()
        docs = test_a22_corpus()
        test_a23_indexer(docs)
        test_a24_retriever()
        separateur("🎉 PIPELINE US02 TERMINÉ AVEC SUCCÈS À 100% !", largeur=65)
    except Exception as e:
        print(f"\n Erreur dans le pipeline US02 : {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    run_pipeline()