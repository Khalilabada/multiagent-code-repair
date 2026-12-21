"""
backend/orchestrator/evidence.py
Échelle de preuve : à quel point peut-on croire qu'une correction est bonne ?
Rend visible la différence entre « prouvé par un test » et « simplement plausible ».

  L0  syntaxe valide seulement (aucune vérification)
  L1  garde-fous statiques OK (imports, diagnostic corrigé), mais non testé
  L2  test de reproduction ROUGE -> VERT ; régressions non (entièrement) vérifiées
  L3  test ROUGE -> VERT et aucune régression détectée
"""

from core.schemas import ValidationVerdict

LABELS = {
    "L0": "Syntaxe valide seulement",
    "L1": "Garde-fous statiques OK, non testé",
    "L2": "Test rouge puis vert ; régressions partiellement vérifiées",
    "L3": "Test rouge puis vert, aucune régression",
}


def evidence_level(outcome) -> dict:
    """{'level': 'L0'..'L3' | None, 'label': str} pour un DefectOutcome."""
    patch, val = outcome.final_patch, outcome.validation
    if patch is None:
        return {"level": None, "label": "Aucun patch proposé"}
    if not patch.is_syntax_valid:
        return {"level": None, "label": "Syntaxe invalide"}
    if val is not None and val.verdict == ValidationVerdict.ACCEPTED:
        partial = "NON vérifiées" in (val.reason or "") or "trop longue" in (val.reason or "")
        level = "L2" if partial else "L3"
        return {"level": level, "label": LABELS[level]}
    if val is not None and val.verdict in (ValidationVerdict.REJECTED, ValidationVerdict.REGRESSION):
        return {"level": None, "label": "Patch refusé par la validation"}
    level = "L1" if not patch.static_issues else "L0"
    return {"level": level, "label": LABELS[level]}
