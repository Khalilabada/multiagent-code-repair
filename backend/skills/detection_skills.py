"""
backend/skills/detection_skills.py
T1.2 - Skills de detection et de recuperation (Azza) :
  - preflight_check   : eligibilite du depot et choix de l'image sandbox
  - static_analysis   : execution du linter (Ruff pour Python)
  - knowledge_search  : recherche vectorielle dans la base de connaissances (ChromaDB)
Les composants metier sont injectables (tests) et construits a la demande.
"""

from __future__ import annotations

from typing import Any
from collections.abc import Callable

from pydantic import BaseModel, Field

from analyzer.defect_filter import is_test_file
from analyzer.preflight_checker import PreflightChecker, PreflightReport
from analyzer.static_analyzer import StaticAnalyzer
from core.schemas import DefectCandidate
from skills.base import Skill


# ---------------------------------------------------------------------------
# preflight_check
# ---------------------------------------------------------------------------
class PreflightInput(BaseModel):
    repo_path: str = Field(..., description="Chemin local du depot clone")


class PreflightSkill(Skill[PreflightInput, PreflightReport]):
    name = "preflight_check"
    owner = "Azza"
    category = "detection"
    description = "Verifie l'eligibilite du depot (langage, fichier de build) et choisit l'image Docker."
    instructions = (
        "A appeler en premier, sur un depot deja clone. Si is_eligible est faux, ne pas continuer le pipeline. "
        "Ne modifie rien dans le depot."
    )
    input_model = PreflightInput
    output_model = PreflightReport

    def __init__(self, checker: PreflightChecker | None = None):
        self._checker = checker

    def execute(self, data: PreflightInput) -> PreflightReport:
        self._checker = self._checker or PreflightChecker()
        return self._checker.check(data.repo_path)


# ---------------------------------------------------------------------------
# static_analysis
# ---------------------------------------------------------------------------
class StaticAnalysisInput(BaseModel):
    repo_path: str = Field(..., description="Chemin local du depot")
    language: str = Field("python", description="python | javascript | java | go")
    include_tests: bool = Field(False, description="Inclure les fichiers de tests (exclus par defaut)")


class StaticAnalysisOutput(BaseModel):
    count: int
    defects: list[DefectCandidate]


class StaticAnalysisSkill(Skill[StaticAnalysisInput, StaticAnalysisOutput]):
    name = "static_analysis"
    owner = "Azza"
    category = "detection"
    description = "Execute le linter du langage (Ruff pour Python) et retourne des DefectCandidate."
    instructions = (
        "Sortie = signaux du linter uniquement (pas de LLM). Les fichiers de tests sont exclus par defaut "
        "car ils servent de juge a la validation. Lecture seule."
    )
    input_model = StaticAnalysisInput
    output_model = StaticAnalysisOutput

    def __init__(self, analyzer: StaticAnalyzer | None = None):
        self._analyzer = analyzer

    def execute(self, data: StaticAnalysisInput) -> StaticAnalysisOutput:
        self._analyzer = self._analyzer or StaticAnalyzer()
        defects = self._analyzer.analyze(data.repo_path, data.language)
        if not data.include_tests:
            defects = [d for d in defects if not is_test_file(d.file_path)]
        return StaticAnalysisOutput(count=len(defects), defects=defects)


# ---------------------------------------------------------------------------
# knowledge_search
# ---------------------------------------------------------------------------
class KnowledgeSearchInput(BaseModel):
    query: str = Field(..., min_length=1, description="Texte de recherche (regle, erreur, extrait de code)")
    language: str | None = Field("python", description="Filtre de langage (les fiches universelles sont incluses)")
    n_results: int = Field(2, ge=1, le=10, description="Nombre maximal de fiches")


class KnowledgeSearchOutput(BaseModel):
    count: int
    documents: list[dict[str, Any]]


class KnowledgeSearchSkill(Skill[KnowledgeSearchInput, KnowledgeSearchOutput]):
    name = "knowledge_search"
    owner = "Azza"
    category = "retrieval"
    description = "Recherche semantique dans la base de connaissances statique (RAG, ChromaDB)."
    instructions = (
        "Retourne les fiches les plus proches avec leur score de pertinence ; liste vide si la base n'est pas indexee. "
        "A utiliser pour enrichir un prompt d'analyse ou de reparation."
    )
    input_model = KnowledgeSearchInput
    output_model = KnowledgeSearchOutput

    def __init__(self, retriever_factory: Callable[[], Any] | None = None, retriever: Any = None):
        self._retriever = retriever
        self._factory = retriever_factory

    def execute(self, data: KnowledgeSearchInput) -> KnowledgeSearchOutput:
        if self._retriever is None:
            if self._factory is not None:
                self._retriever = self._factory()
            else:
                from rag.retriever import StaticRAGRetriever
                self._retriever = StaticRAGRetriever()
        docs = self._retriever.retrieve(query=data.query, language=data.language, n_results=data.n_results)
        return KnowledgeSearchOutput(count=len(docs), documents=docs)
