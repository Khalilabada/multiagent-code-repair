"""
backend/orchestrator/evidence.py
Échelle de preuve : à quel point peut-on croire qu'une correction est bonne ?
Rend visible la différence entre « prouvé par un test » et « simplement plausible ».

  L0  syntaxe valide seulement (aucune vérification)
  L1  garde-fous statiques OK (imports, diagnostic corrigé), mais non testé
  L2  test de reproduction ROUGE -> VERT ; régressions non (entièrement) vérifiées
  L3  test ROUGE -> VERT et aucune régression détectée
"""

import re

from core.schemas import DefectStatus, ValidationVerdict

LABELS = {
    "L0": "Syntaxe valide seulement",
    "L1": "Garde-fous statiques OK, non testé",
    "L2": "Test rouge puis vert ; régressions partiellement vérifiées",
    "L3": "Test rouge puis vert, aucune régression",
}


def tool_checked(outcome) -> bool:
    """Défaut signalé par Ruff ou par la base OSV : garde-fous statiques passés et tests du dépôt intacts, mais PAS prouvé par un test."""
    val = outcome.validation
    return (outcome.status == DefectStatus.AUDIT_ONLY and evidence_level(outcome)["level"] == "L1"
            and re.fullmatch(r"[A-Z]{1,4}\d{3,4}|OSV:.+", outcome.defect.linter_rule or "") is not None
            and val is not None and not val.regression_found and val.tests_passed_after > 0)


def evidence_level(outcome) -> dict:
    """{'level': 'L0'..'L3' | None, 'label': str} pour un DefectOutcome."""
    patch, val = outcome.final_patch, outcome.validation
    if patch is None:
        return {"level": None, "label": "Aucun patch proposé"}
    if not patch.is_syntax_valid:
        return {"level": None, "label": "Syntaxe invalide"}
    if val is not None and val.verdict in (ValidationVerdict.REJECTED, ValidationVerdict.REGRESSION):
        return {"level": None, "label": "Patch refusé par la validation"}
    red_green = (val is not None and val.repro_test_after and not val.repro_test_before
                 and (val.verdict == ValidationVerdict.ACCEPTED
                      or (val.verdict == ValidationVerdict.AUDIT_ONLY and val.regression_scope == "none")))
    if red_green:
        # « trop longue » : rapports sauvegardés avant l'ajout de regression_scope
        full = (val.verdict == ValidationVerdict.ACCEPTED and val.regression_scope == "full"
                and "trop longue" not in (val.reason or ""))
        level = "L3" if full else "L2"
        return {"level": level, "label": LABELS[level]}
    level = "L1" if not patch.static_issues else "L0"
    return {"level": level, "label": LABELS[level]}
