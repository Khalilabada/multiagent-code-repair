"""
backend/orchestrator/workflow.py
US08 (K4.1) — Graphe d'états du workflow multi-agent.

Deux niveaux :

1. Pipeline global (une exécution sur un dépôt) :

     INGESTION ──► DETECTION ──► BASELINE ──► REPAIR ──► REPORT ──► DONE
         │             │            │           │
         └── préflight refusé ──────┴───────────┴──► REPORT (statut REJECTED / PARTIAL)
         └── erreur bloquante ───────────────────────► FAILED ──► REPORT

2. Boucle de réparation d'UN défaut, bornée à MAX_REPAIR_ITERATIONS (Anti-Piège 4) :

     ANALYZE ──► REPAIR ──► REVIEW ──► VALIDATE ──► MEMORIZE ──► STOP   (ACCEPTED)
                   │          │           │
                   └──────────┴───────────┴──► RETRY ──► ANALYZE (+ retour d'échec)
                                                 │
                                                 └── itérations épuisées / échec non
                                                     imputable au patch ──► STOP

Les décisions sont des fonctions pures : testables sans LLM, sans Docker.

Responsable : Khalil Ben Abada
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    PatchReview,
    PatchReviewStatus,
    PipelineStage,
    RepairPatch,
    RepairStep,
    ValidationResult,
    ValidationVerdict,
)

# Transitions nominales du pipeline global
PIPELINE_TRANSITIONS: dict[PipelineStage, PipelineStage] = {
    PipelineStage.INGESTION: PipelineStage.DETECTION,
    PipelineStage.DETECTION: PipelineStage.BASELINE,
    PipelineStage.BASELINE:  PipelineStage.REPAIR,
    PipelineStage.REPAIR:    PipelineStage.REPORT,
    PipelineStage.REPORT:    PipelineStage.DONE,
}

# Transitions nominales de la boucle de réparation (succès de chaque étape)
REPAIR_TRANSITIONS: dict[RepairStep, RepairStep] = {
    RepairStep.ANALYZE:  RepairStep.REPAIR,
    RepairStep.REPAIR:   RepairStep.REVIEW,
    RepairStep.REVIEW:   RepairStep.VALIDATE,
    RepairStep.VALIDATE: RepairStep.MEMORIZE,
    RepairStep.MEMORIZE: RepairStep.STOP,
    RepairStep.RETRY:    RepairStep.ANALYZE,
}

FEEDBACK_TRACE_CHARS = 1500   # extrait de trace pytest transmis au LLM


def next_stage(stage: PipelineStage, *, ok: bool = True) -> PipelineStage:
    """Étape suivante du pipeline global. Un échec bloquant mène au rapport via FAILED."""
    if not ok:
        return PipelineStage.FAILED
    return PIPELINE_TRANSITIONS.get(stage, PipelineStage.DONE)


def after_failure(iteration: int, max_iterations: int, retryable: bool) -> RepairStep:
    """Après un échec : nouvel essai seulement s'il a du sens et si le budget d'itérations le permet."""
    return RepairStep.RETRY if retryable and iteration < max_iterations else RepairStep.STOP


def next_repair_step(step: RepairStep, *, ok: bool, iteration: int,
                     max_iterations: int, retryable: bool = True) -> RepairStep:
    """Étape suivante de la boucle de réparation d'un défaut."""
    if ok:
        return REPAIR_TRANSITIONS[step]
    return after_failure(iteration, max_iterations, retryable)


# -----------------------------------------------------------------------------
# Classification des échecs et construction du retour (feedback) pour le LLM
# -----------------------------------------------------------------------------

def _patch_summary(patch: RepairPatch) -> str:
    return (
        f"Patch précédent (REFUSÉ, ne pas le reproposer à l'identique) :\n"
        f"--- search_block ---\n{patch.search_block}\n"
        f"--- replace_block ---\n{patch.replace_block}\n"
        + (f"--- test de reproduction ---\n{patch.repro_test_code}\n" if patch.repro_test_code else "")
    )


def feedback_no_patch() -> tuple[bool, str]:
    return True, (
        "La tentative précédente n'a produit aucun patch exploitable "
        "(réponse vide/JSON invalide, ou search_block introuvable tel quel dans le fichier). "
        "Recopie le search_block EXACTEMENT depuis l'extrait fourni."
    )


def feedback_review(patch: RepairPatch, review: PatchReview) -> tuple[bool, str]:
    issues = "\n".join(f"- {i}" for i in review.issues_found) or f"- {review.summary}"
    return True, (
        f"La revue automatique a refusé le patch ({review.status.value}) :\n{issues}\n\n"
        + _patch_summary(patch)
    )


def classify_validation(
    validation: ValidationResult,
    patch: RepairPatch,
    environment_ok: bool,
    install_ok: bool = True,
) -> tuple[bool, str]:
    """
    Retourne (retryable, feedback) pour une validation non ACCEPTED.
    retryable=False quand un nouvel essai ne changerait rien : environnement de test
    cassé, sandbox indisponible, ou défaut sans comportement testable (pas de test de repro).
    """
    trace = (validation.error_output or "")[-FEEDBACK_TRACE_CHARS:]
    trace_part = f"\nTrace pytest :\n{trace}\n" if trace else ""
    verdict = validation.verdict

    if verdict == ValidationVerdict.REGRESSION:
        tests = ", ".join(validation.regressed_tests[:5])
        return True, (
            f"Le patch a provoqué une RÉGRESSION : ces tests passaient avant et échouent après : {tests}. "
            f"Corrige le défaut sans changer le comportement testé par ces tests.{trace_part}\n"
            + _patch_summary(patch)
        )

    if verdict == ValidationVerdict.REJECTED:
        return True, (
            f"Validation REFUSÉE : {validation.reason}{trace_part}\n" + _patch_summary(patch)
        )

    if verdict == ValidationVerdict.AUDIT_ONLY:
        if not environment_ok:
            return False, f"Environnement de test inutilisable : {validation.reason}"
        if not patch.repro_test_code.strip():
            return False, "Défaut sans comportement testable (aucun test de reproduction) : revue humaine."
        if validation.repro_test_before:
            return True, (
                "Ton test de reproduction PASSAIT DÉJÀ sur le code bogué : il ne prouve rien. "
                "Écris un test qui ÉCHOUE sur le code actuel (il exerce précisément le défaut) "
                f"et PASSE avec la correction.{trace_part}\n" + _patch_summary(patch)
            )
        if not install_ok and "invalide" in (validation.reason or ""):
            # Test non importable parce que des dépendances du dépôt manquent : réessayer ne change rien
            return False, ("Test de reproduction non exécutable : dépendances du dépôt non installées "
                           f"dans la sandbox. {validation.reason}")
        return True, (
            f"Ton test de reproduction est invalide ({validation.reason}). "
            "N'écrase jamais le module testé dans sys.modules. "
            f"Vérifie les imports et la syntaxe.{trace_part}\n" + _patch_summary(patch)
        )

    return False, validation.reason


def error_kind(output: str) -> str:
    """Type de la dernière erreur d'une trace pytest (« schedule/__init__.py:324: TypeError » -> « TypeError »)."""
    kinds = re.findall(r"^\S+\.py:\d+: (\w+)", output or "", re.MULTILINE)
    return kinds[-1] if kinds else ""


def test_at_fault(red_output: str, validation: ValidationResult,
                  earlier: list[ValidationResult | None] | None = None) -> bool:
    """
    Vrai si le patch a fait disparaître l'erreur d'origine et que le test plante ensuite sur une AUTRE erreur
    (cas réel : objet mal initialisé dans le test), ou si DEUX patchs différents le laissent échouer EXACTEMENT comme
    avant : il n'atteint sans doute pas la ligne corrigée (cas réel : Job(0), qui ne lance pas la boucle signalée).
    Un seul patch sans effet n'accuse pas le test : c'est peut-être le patch qui est faux.
    earlier : validations des patchs précédents, différents de celui-ci.
    """
    if _same_failure(red_output, validation):
        return any(_same_failure(red_output, v) for v in earlier or [])
    before, after = error_kind(red_output), error_kind(validation.error_output or "")
    # Même type d'erreur, mais passée du code du dépôt au test lui-même (cas réel : propriété appelée avec « () »)
    moved = not _raised_in_test(red_output) and _raised_in_test(validation.error_output or "")
    return (validation.verdict == ValidationVerdict.REJECTED and bool(before) and bool(after)
            and (before != after or moved) and not {"AssertionError", "Failed"} & {before, after})


def unexpected_exception(test_code: str, patch: RepairPatch, validation: ValidationResult) -> str:
    """Exception levée exprès par le patch alors que le test en attend une autre, ou "".
    Cas réel (schedule DEF-034) : bon patch refusé, le test attendait ValueError et le projet utilise ScheduleValueError."""
    kind = error_kind(validation.error_output or "")
    return kind if (validation.verdict == ValidationVerdict.REJECTED and kind and "pytest.raises(" in test_code
                    and kind not in test_code and re.search(rf"raise\s+[\w.]*\b{kind}\b", patch.replace_block)) else ""


def _same_failure(red_output: str, validation: ValidationResult | None) -> bool:
    trace = (validation.error_output or "") if validation is not None else ""
    return (validation is not None and validation.verdict == ValidationVerdict.REJECTED
            and _raised_in_test(red_output) and _raised_in_test(trace)
            and bool(_last_error(red_output)) and _last_error(red_output) == _last_error(trace))


def _last_error(output: str) -> str:
    lines = re.findall(r"^E\s+(.+)", output, re.MULTILINE)
    return re.sub(r"0x[0-9a-fA-F]+", "0x", lines[-1]).strip() if lines else ""   # une adresse mémoire change à chaque exécution


def _raised_in_test(output: str) -> bool:
    places = re.findall(r"^(\S+\.py):\d+: \w+", output, re.MULTILINE)
    return bool(places) and "test_repro_" in places[-1]


def feedback_test_rewritten(patch: RepairPatch) -> str:
    return ("Le test de reproduction était défectueux et a été réécrit. Le patch précédent était peut-être correct : "
            "repropose-le s'il satisfait le nouveau test.\n"
            f"--- search_block ---\n{patch.search_block}\n--- replace_block ---\n{patch.replace_block}\n")


def intended_behaviour(validations: list[ValidationResult | None]) -> str:
    """Au moins 2 patchs qui cassent exactement les mêmes tests : le dépôt vérifie le comportement signalé."""
    broken = {tuple(sorted(v.regressed_tests)) if v is not None and v.verdict == ValidationVerdict.REGRESSION else ()
              for v in validations}
    if len(validations) < 2 or len(broken) != 1 or broken == {()}:
        return ""
    return (f"Peut-être un faux défaut : {len(validations)} essais de correction cassent les mêmes "
            f"{len(next(iter(broken)))} test(s) du dépôt, qui vérifient ce comportement. Aucun patch retenu, à vérifier.")


def best_unproven(candidates: list[tuple[RepairPatch, ValidationResult | None]]):
    """
    Parmi les patchs non prouvés, celui à proposer en revue humaine (AUDIT_ONLY) :
    un patch validé sans régression vaut mieux qu'un patch jamais validé ; un patch
    REJECTED ou en REGRESSION n'est jamais proposé.
    """
    for patch, validation in reversed(candidates):
        if validation is not None and validation.verdict == ValidationVerdict.AUDIT_ONLY:
            return patch, validation
    for patch, validation in reversed(candidates):
        if validation is None:
            return patch, None
    return None, None


def review_ok(review: PatchReview) -> bool:
    return review.status == PatchReviewStatus.APPROVED
