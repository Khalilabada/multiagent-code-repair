"""
backend/orchestrator/evidence.py
Échelle de preuve : à quel point peut-on croire qu'une correction est bonne ?
Rend visible la différence entre « prouvé par un test » et « simplement plausible ».

  L0  syntaxe valide seulement (aucune vérification)
  L1  garde-fous statiques OK (imports, diagnostic corrigé), mais non testé
  L2  test de reproduction ROUGE -> VERT ; régressions non (entièrement) vérifiées
  L3  test ROUGE -> VERT et aucune régression détectée
"""

import ast
import re

from core.schemas import DefectStatus, PipelineReport, ValidationVerdict

LABELS = {
    "L0": "Syntaxe valide seulement",
    "L1": "Garde-fous statiques OK, non testé",
    "L2": "Test rouge puis vert ; régressions partiellement vérifiées",
    "L3": "Test rouge puis vert, aucune régression",
}


def forced_situation(test_code: str, search: str = "", replace: str = "") -> str:
    """Ce que le test force lui-même (fonction privée, attribut réécrit) ; "" s'il passe par l'API publique.
    Avec les blocs du patch : signale aussi un nom ajouté à une bibliothèque que le test simule (un faux objet accepte tout nom).
    Un tel test peut être rouge puis vert pour une situation que le programme ne produit jamais."""
    try:
        nodes = list(ast.walk(ast.parse(test_code or "")))
    except SyntaxError:
        return ""
    def private(name: str) -> bool:
        return name.startswith("_") and not name.startswith("__") and name != "_"
    # Objets fabriqués par le test : ses propres classes, self et les faux objets (Mock) ne sont pas ceux du dépôt
    own = {n.name for n in nodes if isinstance(n, ast.ClassDef)} | {"self", "cls"}
    for n in nodes:
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
            made = ast.unparse(n.value.func)
            if made in own or "Mock" in made or made.endswith(("SimpleNamespace", "ModuleType")):
                own |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    for n in nodes:
        if isinstance(n, ast.ImportFrom):
            for alias in n.names:
                if private(alias.name):
                    return f"appelle la fonction interne {alias.name}"
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and private(n.func.attr):
            if ast.unparse(n.func.value).split(".")[0] not in own:
                return f"appelle la fonction interne {n.func.attr}"
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store):
            # Régler un faux objet (mock, module simulé) remplace le réseau ou l'écran, pas l'état du programme
            simulated = re.search(r"mock|return_value|side_effect|sys\.modules", ast.unparse(n), re.IGNORECASE)
            if not simulated and ast.unparse(n.value).split(".")[0] not in own:
                return f"modifie directement {ast.unparse(n)}"
    # shortcut: un alias (import numpy as np) n'est pas suivi, le faire si un vrai cas passe au travers
    for module in sorted(set(re.findall(r"sys\.modules\s*[,\[]\s*\{?\s*['\"](\w+)", test_code))):
        used = re.compile(rf"(?<![\w.]){module}(?:\.\w+)+|from {module}\b[\w.]* import .+")
        added = sorted(set(used.findall(replace)) - set(used.findall(search)))
        if added:
            return f"simule {module}, donc rien ne montre que « {added[0]} », ajouté par le patch, existe vraiment"
    return ""


def recheck_saved(report: PipelineReport) -> int:
    """Rapport enregistré avant la règle du test forcé : ses corrections « prouvées » par un test forcé passent à revoir.
    Modifie le rapport en mémoire et rend le nombre de corrections reclassées."""
    changed = 0
    for o in report.outcomes:
        patch = o.final_patch
        forced = (forced_situation(patch.repro_test_code, patch.search_block, patch.replace_block)
                  if o.status == DefectStatus.FIXED and patch and o.defect.linter_rule != "SYMPTOM" else "")
        if forced:
            changed += 1
            o.status = DefectStatus.AUDIT_ONLY
            o.reason = f"Reclassé avec la règle actuelle : protection, pas un bug prouvé. Le test {forced}."
            if o.validation:
                o.validation.verdict, o.validation.reason = ValidationVerdict.AUDIT_ONLY, o.reason
    if changed:
        report.message = (f"{report.count(DefectStatus.FIXED)} corrigé(s) et prouvé(s), {report.count(DefectStatus.AUDIT_ONLY)} à revoir "
                          f"(dont {changed} reclassé(s) avec la règle actuelle : situation forcée par le test), "
                          f"{report.count(DefectStatus.FAILED)} en échec.")
    return changed


def tool_checked(outcome) -> bool:
    """Défaut signalé par Ruff ou par la base OSV, ou modernisation : garde-fous statiques passés et tests du dépôt intacts, mais PAS prouvé par un test."""
    val = outcome.validation
    return (outcome.status == DefectStatus.AUDIT_ONLY and evidence_level(outcome)["level"] == "L1"
            and re.fullmatch(r"[A-Z]{1,4}\d{3,4}|OSV:.+|MODERN", outcome.defect.linter_rule or "") is not None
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
                      or (val.verdict == ValidationVerdict.AUDIT_ONLY and val.regression_scope == "none"
                          and not forced_situation(patch.repro_test_code, patch.search_block, patch.replace_block))))
    if red_green:
        # « trop longue » : rapports sauvegardés avant l'ajout de regression_scope
        full = (val.verdict == ValidationVerdict.ACCEPTED and val.regression_scope == "full"
                and "trop longue" not in (val.reason or ""))
        level = "L3" if full else "L2"
        return {"level": level, "label": LABELS[level]}
    level = "L1" if not patch.static_issues else "L0"
    return {"level": level, "label": LABELS[level]}
