"""
backend/repair/patch_judge.py
Relecture d'une correction dont le test est vert : une IA qui n'a pas écrit le patch cherche une raison concrète de le refuser.
Le test et le patch viennent de la même IA : elle peut se tromper deux fois dans le même sens (cas réel Jarvis DEF-037).

Mesuré le 31/12/2026, deux passages : 1 bonne correction refusée sur 11 à chaque fois (jamais la même) ; schedule DEF-011 refusé
6 fois sur 6, Jarvis DEF-037 6 fois sur 10 ; 3 corrections douteuses toujours acceptées.
Un avis favorable ne prouve donc rien : seul un refus change le résultat.
"""
from __future__ import annotations

import ast
import re

from core.schemas import DefectCandidate, RepairPatch
from llm.json_reply import parse_json_objects

CONTEXT_BUDGET = 22_000   # caractères de code montrés à l'IA

# Deux relectures séparées : réunies dans une seule, DEF-037 n'était plus refusé que 1 fois sur 5 au lieu de 3
CHECKS = (
    """Cherche, dans l'ordre :
1. Le bug existe-t-il pour un vrai utilisateur ? Suis les appelants : la valeur fautive est-elle déjà filtrée, ou le résultat sans effet ?
2. Le patch casse-t-il un comportement voulu ?""",
    """Cherche une seule chose : le bug est-il seulement déplacé ?
Suis la valeur que le patch accepte ou enregistre dans les autres fonctions qui l'utilisent : y provoque-t-elle la même erreur plus tard ?""",
)

PROMPT = """Tu es un relecteur indépendant. Une autre IA affirme avoir corrigé un bug. Ton but est de REFUSER cette correction si tu en trouves une raison concrète dans le code.
{check}
Ne refuse pas pour du style ni pour un risque vague. Cite la ligne exacte qui le montre.

DÉFAUT ANNONCÉ : {description}

PATCH :
{diff}

CODE D'ORIGINE, AVANT LE PATCH : fonction à modifier et code lié (numéros de ligne) :
{context}

Raisonne brièvement, puis termine par une seule ligne JSON :
{{"verdict": "GARDER" ou "REFUSER", "raison": "<une phrase avec la preuve>"}}"""


def _context(source: str, search_block: str) -> str:
    """Fonction modifiée, ses appelants, les fonctions qu'elle appelle, puis celles qui utilisent les mêmes attributs (même fichier)."""
    lines, tree = source.splitlines(), ast.parse(source)
    line = source[:max(0, source.find(search_block))].count("\n") + 1
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    around = [n for n in functions if n.lineno <= line <= n.end_lineno]
    if not around:
        return source[:CONTEXT_BUDGET]
    changed = min(around, key=lambda n: n.end_lineno - n.lineno)
    called = {ast.unparse(c.func).split(".")[-1] for c in ast.walk(changed) if isinstance(c, ast.Call)}
    linked = [n for n in functions if n is not changed and (
        n.name in called or re.search(rf"\b{changed.name}\b", "\n".join(lines[n.lineno - 1:n.end_lineno])))]
    linked += [m for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and c.name in called
               for m in c.body if getattr(m, "name", "") == "__init__"]
    # Cas réel (schedule DEF-011) : la valeur acceptée par until() faisait planter _is_overdue(), que la relecture ne voyait pas
    attributes = set(re.findall(r"self\.(\w+)", search_block))
    linked += [n for n in functions if any(isinstance(a, ast.Attribute) and a.attr in attributes for a in ast.walk(n))]
    blocks, budget = [], CONTEXT_BUDGET
    for n in dict.fromkeys([changed, *linked]):
        block = "\n".join(f"{i:>5} | {lines[i - 1]}" for i in range(n.lineno, min(n.end_lineno, n.lineno + 160) + 1))
        if len(block) <= budget:
            budget -= len(block)
            blocks.append(block)
    return "\n...\n".join(blocks)


def refusal(router, candidate: DefectCandidate, patch: RepairPatch, source: str) -> str:
    """Raison du refus, ou "" (favorable, réponse illisible ou IA indisponible : la relecture ne bloque jamais seule)."""
    for check in CHECKS:
        try:
            raw, _ = router.chat(prompt=PROMPT.format(check=check, description=candidate.description, diff=patch.unified_diff,
                                                      context=_context(source, patch.search_block)),
                                 system_prompt="Tu es un relecteur de code rigoureux.")
            answer = next((a for a in reversed(parse_json_objects(raw or "")) if "verdict" in a), {})
        except Exception as exc:
            print(f"⚠️ Relecture de {patch.patch_id} indisponible : {exc}")
            continue
        if str(answer.get("verdict")).upper() == "REFUSER":
            return str(answer.get("raison") or "sans raison donnée")
    return ""
