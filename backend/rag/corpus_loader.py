

import sys
import json
from pathlib import Path
from typing import Optional

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import KnowledgeDocument


class CorpusLoader:
    """
    Charge, agrège et valide l'ensemble des bases de connaissances modulaires.
    """

    def __init__(self, kb_dir: Optional[str] = None):
        if kb_dir:
            self.kb_dir = Path(kb_dir).resolve()
        else:
            self.kb_dir = Path(__file__).resolve().parent / "knowledge_base"

    def load_all(self) -> list[KnowledgeDocument]:
        """
        Scanne tous les fichiers .json du dossier knowledge_base,
        les désérialise et les valide via Pydantic.
        """
        if not self.kb_dir.exists() or not self.kb_dir.is_dir():
            print(f"⚠️ Répertoire de connaissances introuvable : {self.kb_dir}")
            return []

        documents: list[KnowledgeDocument] = []
        json_files = sorted(list(self.kb_dir.glob("*.json")))

        for json_file in json_files:
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    for item in data:
                        doc = KnowledgeDocument(**item)
                        documents.append(doc)
            except Exception as e:
                print(f"❌ Erreur lors du chargement de {json_file.name} : {e}")

        return documents

    def get_by_language(self, language: str) -> list[KnowledgeDocument]:
        """Filtre les connaissances spécifiques à un langage (et universelles)."""
        all_docs = self.load_all()
        target = language.lower()
        return [
            doc for doc in all_docs
            if doc.language.lower() in (target, "universal")
        ]


if __name__ == "__main__":
    loader = CorpusLoader()
    docs = loader.load_all()
    print("=" * 60)
    print("  CHARGEMENT DE LA BASE DE CONNAISSANCES MULTI-LANGAGES")
    print("=" * 60)
    print(f" Total fiches validées : {len(docs)}")
    languages = set(d.language for d in docs)
    print(f" Langages couverts     : {', '.join(sorted(languages)).upper()}")
    print("-" * 60)
    for d in docs:
        print(f" • [{d.language.upper():<10}] {d.doc_id:<12} | {d.defect_type.value:<15} | {d.title[:35]}...")
    print("=" * 60)