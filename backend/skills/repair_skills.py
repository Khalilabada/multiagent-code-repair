"""
backend/skills/repair_skills.py
T1.3 - Skills d'analyse et de validation (Khalil) :
  - root_cause_analysis : cause racine, taxonomie, priorite d'un defaut (LLM + RAG)
  - apply_patch         : application d'un patch Search/Replace dans une COPIE isolee
  - run_tests           : execution de pytest en sandbox avec timeout
  - prove_fix           : preuve complete d'une correction ecrite par l'agent (aucun appel LLM)
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, Field

from core.schemas import DefectAnalysis, DefectCandidate, DefectType, RepairPatch, TestRunResult, ValidationVerdict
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

    def __init__(self, patcher: IsolatedPatcher | None = None):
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
    targets: list[str] | None = Field(None, description="Fichiers/tests pytest cibles (tout si absent)")
    ignore: list[str] | None = Field(None, description="Fichiers a exclure de la collecte")
    deps_dir: str | None = Field(None, description="Dossier des dependances deja installees")
    timeout_s: int = Field(60, ge=1, le=3600, description="Temps maximal de l'execution (secondes)")
    test_code: str | None = Field(None, description="Fichier pytest ecrit par l'agent, seul execute, dans une COPIE du depot (workspace "
                                                    "= chemin absolu du depot ; dependances installees ; targets, ignore, deps_dir ignores)")


class RunTestsSkill(Skill[RunTestsInput, TestRunResult]):
    name = "run_tests"
    owner = "Khalil"
    category = "validation"
    description = "Execute pytest dans la sandbox Docker (sans reseau) avec timeout et retourne le detail."
    instructions = (
        "timed_out=true si le delai est depasse (jamais de blocage). Docker doit etre disponible. "
        "Un test passe est dans passed_tests ; un test en echec ou en erreur dans failed_tests. "
        "Avec test_code : executer d'un coup de nombreux cas limites (un test par cas) au lieu de deviner leur resultat."
    )
    input_model = RunTestsInput
    output_model = TestRunResult

    def __init__(self, runner: Any = None):
        self._runner = runner

    def execute(self, data: RunTestsInput) -> TestRunResult:
        if data.test_code is not None:
            if not Path(data.workspace).is_absolute():   # relatif : il designerait un dossier de backend/
                raise ValueError("workspace doit etre le chemin absolu du depot")
            from validation.validation_agent import ValidationAgent
            return ValidationAgent(runner=self._runner).run_new_tests(data.workspace, data.test_code, data.timeout_s)
        if self._runner is None:
            from validation.sandbox_runner import SandboxRunner
            self._runner = SandboxRunner()
        return self._runner.run_pytest(
            data.workspace, deps_dir=data.deps_dir, targets=data.targets,
            ignore=data.ignore, timeout=data.timeout_s,
        )


# ---------------------------------------------------------------------------
# prove_fix
# ---------------------------------------------------------------------------
class ProveFixInput(BaseModel):
    repo_path: str = Field(..., description="Chemin ABSOLU du depot (code d'origine, sans la correction)")
    file_path: str = Field(..., description="Fichier Python a corriger, relatif au depot")
    search_block: str = Field(..., min_length=1, description="Code actuel a remplacer, recopie exactement, present une seule fois")
    replace_block: str = Field(..., description="Code corrige")
    test_code: str = Field(..., min_length=1, description="Fichier pytest complet : echoue sur le code actuel, passe apres correction")
    description: str = Field(..., min_length=1, description="Le bug : entree, resultat obtenu, resultat attendu")


class ProveFixOutput(BaseModel):
    proven: bool = Field(..., description="Vrai seulement si le test passe de rouge a vert sans regression constatee")
    level: str | None = Field(None, description="L3 : regressions verifiees | L2 : pas (toutes) verifiees")
    reason: str
    details: str = Field("", description="Trace pytest utile pour corriger le test ou le patch")
    regressed_tests: list[str] = Field(default_factory=list)


class ProveFixSkill(Skill[ProveFixInput, ProveFixOutput]):
    name = "prove_fix"
    owner = "Khalil"
    category = "validation"
    description = "Prouve ou refuse une correction : test rouge avant, vert apres, tests du depot intacts (sandbox Docker, sans LLM)."
    instructions = (
        "Seul ce verdict permet de dire qu'un bug est corrige. Le depot n'est JAMAIS modifie : appliquer la correction soi-meme "
        "ensuite. Le test passe par les fonctions publiques, comme un utilisateur ; la valeur attendue vient de la documentation "
        "ou des tests du depot, pas d'une supposition. Si proven=false, lire reason et details ; apres 3 refus, abandonner et "
        "presenter le bug comme non prouve. Python seulement. Dure de quelques secondes a plusieurs minutes."
    )
    input_model = ProveFixInput
    output_model = ProveFixOutput

    def __init__(self, validator: Any = None):
        self._validator = validator

    def execute(self, data: ProveFixInput) -> ProveFixOutput:
        from orchestrator.evidence import evidence_level, forced_situation
        from repair import patch_guards

        def refused(reason: str, details: str = "") -> ProveFixOutput:
            return ProveFixOutput(proven=False, reason=reason, details=details)

        repo = Path(data.repo_path)
        if not repo.is_absolute() or not repo.is_dir():   # relatif : il designerait un dossier de backend/
            return refused("repo_path doit etre le chemin absolu d'un dossier existant.")
        target = (repo / data.file_path).resolve()
        if not target.is_relative_to(repo.resolve()) or target.suffix != ".py" or not target.is_file():
            return refused("file_path doit etre un fichier Python du depot.")

        # Refus immediats, avant Docker
        source = target.read_text(encoding="utf-8")   # universal newlines : \r\n devient \n
        search, replace = (b.replace("\r\n", "\n") for b in (data.search_block, data.replace_block))
        if source.count(search) != 1:
            return refused(f"search_block present {source.count(search)} fois dans le fichier : il doit l'etre exactement une fois.")
        patched, imports, issues = patch_guards.check_patch(source, source.replace(search, replace, 1))
        try:
            compile(patched, data.file_path, "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            issues.append(f"Syntaxe invalide apres le patch : {exc}")
        if patch_guards.is_tautological_test(data.test_code):
            issues.append("Le test lit le texte du code source au lieu d'executer la fonction.")
        forced = forced_situation(data.test_code, search, replace)
        if forced:
            issues.append(f"Le test {forced} : provoquer le bug par les fonctions publiques, comme un utilisateur.")
        if issues:
            return refused(" ".join(issues))

        rel = target.relative_to(repo.resolve()).as_posix()
        # Premiere ligne REELLEMENT modifiee : le bloc peut commencer dans la fonction precedente
        same = next((i for i, (a, b) in enumerate(zip(search.split("\n"), replace.split("\n"))) if a != b), 0)
        line = source[:source.index(search)].count("\n") + 1 + same
        defect = DefectCandidate(id="MCP", file_path=rel, line_start=line, line_end=line, code_snippet=search,
                                 defect_type=DefectType.LOGIC_ERROR, description=data.description, evidence=data.description,
                                 confidence=1.0)
        test_file = f"tests/test_repro_{re.sub(r'[^0-9A-Za-z_]', '_', target.stem)}.py"
        patch = RepairPatch(defect_id="MCP", file_path=rel, line_start=line, line_end=line, search_block=search,
                            replace_block=replace, explanation=data.description, repro_test_code=data.test_code,
                            repro_test_file=test_file, model_used="agent MCP", is_syntax_valid=True, add_imports=imports)
        validator = self._validator
        if validator is None:   # neuf a chaque appel : il retient les tests vus rouges, or le depot a pu changer
            from validation.validation_agent import ValidationAgent
            validator = ValidationAgent()
        baseline = validator.compute_baseline(str(repo))
        try:
            status, detail = validator.check_repro_red(str(repo), data.test_code, test_file, baseline, defect=defect)
            if status != "RED":
                return refused(f"Test refuse ({status}) : il ne reproduit pas le bug sur le code actuel."
                               + (f" {baseline.sandbox_error}" if baseline.sandbox_error else ""), detail)
            result = validator.validate(str(repo), patch, baseline)
        finally:
            validator.release(baseline)
        proven, reason = result.verdict == ValidationVerdict.ACCEPTED, result.reason
        if result.verdict == ValidationVerdict.REGRESSION and result.repro_test_after:
            # Cas reel (sqlparse) : la correction officielle casse aussi un vieux test, qui verifiait le comportement bogue
            reason = (f"CONFLIT : le bug decrit est corrige, mais {len(result.regressed_tests)} test(s) du depot cassent. Lire ces tests. "
                      "S'ils verifient autre chose, revoir le patch. S'ils exigent le comportement signale, ne pas les modifier : "
                      "presenter le cas a l'utilisateur comme conflit a trancher, ni prouve ni ecarte.")
        return ProveFixOutput(
            proven=proven, reason=reason, details=result.error_output or "", regressed_tests=result.regressed_tests,
            level=evidence_level(SimpleNamespace(final_patch=patch, validation=result))["level"] if proven else None)
