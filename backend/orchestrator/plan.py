"""
backend/orchestrator/plan.py
Plan d'action tiré du rapport : quoi faire en premier, et pourquoi. Règles fixes, sans IA : le plan ne peut rien inventer.
"""

from collections import Counter

from analyzer.modernize import RULE
from core.schemas import PipelineReport, PipelineStatus
from orchestrator.evidence import evidence_level

_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
_LABEL = {"CRITICAL": "critique", "HIGH": "élevée", "MEDIUM": "moyenne", "LOW": "faible"}


def _severity(outcome) -> str:
    found = outcome.defect.severity or (outcome.analysis and outcome.analysis.severity)
    return found.value if found else ""


def _failing(report: PipelineReport) -> list[str]:
    """Un test répété avec 20 valeurs ne prend qu'une ligne ; le rapport garde 20 noms au plus, mais compte tous les échecs."""
    names = Counter(t.split("[")[0] for t in report.baseline_failures)
    hidden = (report.baseline_failed or 0) - sum(names.values())
    return [n + (f" ({c} variantes)" if c > 1 else "") for n, c in names.items()] + (
        [f"et {hidden} autre(s) échec(s), non listé(s) ici"] if names and hidden > 0 else [])


def action_plan(report: PipelineReport) -> list[dict]:
    """[{'title', 'why', 'items'}] dans l'ordre conseillé ; vide si le dépôt n'a pas pu être analysé."""
    if report.status in (PipelineStatus.REJECTED, PipelineStatus.FAILED):
        return []
    proven, modern, proposed, open_ = [], [], [], []
    for o in sorted(report.outcomes, key=lambda o: _ORDER.get(_severity(o), 4)):
        level = evidence_level(o)["level"]
        d, severity = o.defect, _severity(o)
        text = f"{d.file_path}:{d.line_start} : {d.description}" + (f" (gravité {_LABEL[severity]})" if severity else "")
        (modern if d.linter_rule == RULE and level else proven if level in ("L2", "L3") else proposed if level else open_).append(text)

    steps = [
        ("Relire et accepter les corrections prouvées",
         "Un test échouait avant la correction et passe après : c'est le gain le plus sûr.", proven),
        ("Regarder les tests déjà en échec",
         "Lancez-les d'abord sur votre machine : la cause peut être la sandbox. Tant qu'ils échouent, ils ne protègent pas le code.", _failing(report)),
        ("Vérifier les corrections proposées mais non prouvées",
         "Aucun test ne confirme qu'elles sont bonnes : lisez le diff avant d'accepter.", proposed),
        ("Relire et accepter la modernisation",
         "Ce ne sont pas des bugs. " + ("Les tests qui passaient avant passent toujours." if report.baseline_passed
                                        else "Aucun test ne les a vérifiées : lisez le diff avant d'accepter."), modern),
        ("Examiner à la main les défauts sans correction",
         "Le système n'a pas de correction fiable. Ce sont peut-être de vrais bugs, peut-être de fausses alertes.", open_),
    ]
    if report.baseline_passed == 0:   # None : tests jamais lancés (rien à réparer), on ne sait pas s'il en manque
        steps.append(("Ajouter des tests",
                      "Aucun test réussi avant l'analyse : un changement peut casser le code sans que personne ne le voie.",
                      ["Commencer par les fichiers cités dans ce plan" if report.outcomes
                       else "Commencer par les fonctions les plus utilisées"]))
    elif report.baseline_passed and report.language == "python" and not any(o.defect.linter_rule == RULE for o in report.outcomes):
        steps.append(("Moderniser le code", "À faire en dernier, une fois les bugs traités : les tests du dépôt vérifient que rien ne casse.",
                      ["Relancer une analyse avec le choix « Moderniser le code »"]))
    return [{"title": t, "why": w, "items": list(items)} for t, w, items in steps if items]
