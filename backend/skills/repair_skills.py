"""
backend/skills/repair_skills.py
T1.3 - Skills d'analyse et de validation (Khalil) :
  - root_cause_analysis : cause racine, taxonomie, priorite d'un defaut (LLM + RAG)
  - apply_patch         : application d'un patch Search/Replace dans une COPIE isolee
  - run_tests           : execution de pytest en sandbox avec timeout
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field

from core.schemas import DefectAnalysis, DefectCandidate, RepairPatch, TestRunResult
from repair.isolated_patcher import IsolatedPatcher, PatchApplicationResult
from skills.base import Skill


# ---------------------------------------------------------------------------
# root_cause_analysis
# ---------------------------------------------------------------------------
class RootCauseInput(BaseModel):
    candidate: DefectCandidate
    feedback: str = Field("", description="Retour de l'iteration precedente (patch refuse, trace pytest)")


class RootCauseSkill(Skill[RootCauseInput, DefectAnalysis]):
    name = "root_cause_analysis"
    owner = "Khalil"
    category = "analysis"
    description = "Determine la cause racine, la categorie (taxonomie), la severite et la priorite d'un defaut."
    instructions = (
        "Appelle un LLM (cloud puis local) enrichi par le RAG ; si aucun LLM n'est disponible, repli statique "
        "marque dans model_used. Renseigner `feedback` lors d'une nouvelle tentative pour reviser le diagnostic."
    )
    input_model = RootCauseInput
    output_model = DefectAnalysis

    def __init__(self, analyzer: Any = None):
        self._analyzer = analyzer

    def execute(self, data: RootCauseInput) -> DefectAnalysis:
        if self._analyzer is None:
            from repair.defect_analyzer import DefectAnalyzer
            self._analyzer = DefectAnalyzer()
        return self._analyzer.analyze(data.candidate, feedback=data.feedback)


# ---------------------------------------------------------------------------
# apply_patch
# ---------------------------------------------------------------------------
class ApplyPatchInput(BaseModel):
    repo_path: str = Field(..., description="Depot SOURCE : il n'est jamais modifie, le patch va dans une copie")
    patch: RepairPatch
    write_repro_test: bool = Field(True, description="Ecrire aussi le test de reproduction dans la copie")


class ApplyPatchSkill(Skill[ApplyPatchInput, PatchApplicationResult]):
    name = "apply_patch"
    owner = "Khalil"
    category = "repair"
    description = "Applique un patch Search/Replace dans une copie isolee du depot et retourne son chemin."
    instructions = (
        "Le depot d'origine n'est JAMAIS modifie (copie dans workspace_temp, protection contre la traversee de "
        "chemin). Le chemin retourne (isolated_repo_path) reste sur disque pour la validation : l'appelant doit le "
        "supprimer ensuite (IsolatedPatcher.cleanup). Echec si search_block est introuvable."
    )
    input_model = ApplyPatchInput
    output_model = PatchApplicationResult

    def __init__(self, patcher: Optional[IsolatedPatcher] = None):
        self._patcher = patcher

    def execute(self, data: ApplyPatchInput) -> PatchApplicationResult:
        self._patcher = self._patcher or IsolatedPatcher()
        isolated = self._patcher.create_isolated_workspace(data.repo_path)
        result = self._patcher.apply_patch(isolated, data.patch, write_repro_test=data.write_repro_test)
        if not result.success:
            self._patcher.cleanup(isolated)  # rien a valider : on ne laisse pas de copie orpheline
        return result


# ---------------------------------------------------------------------------
# run_tests
# ---------------------------------------------------------------------------
class RunTestsInput(BaseModel):
    workspace: str = Field(..., description="Dossier contenant le code et les tests a executer")
    targets: Optional[list[str]] = Field(None, description="Fichiers/tests pytest cibles (tout si absent)")
    ignore: Optional[list[str]] = Field(None, description="Fichiers a exclure de la collecte")
    deps_dir: Optional[str] = Field(None, description="Dossier des dependances deja installees")
    timeout_s: int = Field(60, ge=1, le=3600, description="Temps maximal de l'execution (secondes)")


class RunTestsSkill(Skill[RunTestsInput, TestRunResult]):
    name = "run_tests"
    owner = "Khalil"
    category = "validation"
    description = "Execute pytest dans la sandbox Docker (sans reseau) avec timeout et retourne le detail."
    instructions = (
        "timed_out=true si le delai est depasse (jamais de blocage). Docker doit etre disponible. "
        "Un test passe est dans passed_tests ; un test en echec ou en erreur dans failed_tests."
    )
    input_model = RunTestsInput
    output_model = TestRunResult

    def __init__(self, runner: Any = None):
        self._runner = runner

    def execute(self, data: RunTestsInput) -> TestRunResult:
        if self._runner is None:
            from validation.sandbox_runner import SandboxRunner
            self._runner = SandboxRunner()
        return self._runner.run_pytest(
            data.workspace, deps_dir=data.deps_dir, targets=data.targets,
            ignore=data.ignore, timeout=data.timeout_s,
        )
