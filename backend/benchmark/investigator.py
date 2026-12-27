"""
backend/benchmark/investigator.py
EXPÉRIENCE NON RETENUE : aucun gain mesuré, donc pas reliée à l'application (results/benchmark_20261228_agent_enqueteur.md).
Agent Enquêteur : au lieu de répondre en une fois, l'IA choisit ses outils (chercher, lire, tester), regarde le résultat et recommence.
Il ne conclut qu'avec un test qui ÉCHOUE vraiment dans la sandbox sur le code d'origine ; sinon il dit qu'il n'a rien trouvé.
"""
from __future__ import annotations

import ast
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from core.schemas import TestRunResult
from llm.json_reply import parse_json_objects
from orchestrator.evidence import forced_situation

MAX_STEPS = 10
MAX_TESTS = 6
# Réglages imposés aux règles Hypothesis : tirages reproductibles, sinon un même test serait rouge puis vert par hasard
PROFILE = """from hypothesis import HealthCheck, settings as _s
_s.register_profile("enquete", max_examples=300, deadline=None, derandomize=True, database=None, suppress_health_check=list(HealthCheck))
_s.load_profile("enquete")
"""
HISTORY = 14_000   # caractères d'historique montrés à l'IA : les étapes les plus anciennes sortent d'abord

PROMPT = """Tu es un enquêteur : trouve UN vrai bug dans le CODE À EXAMINER et prouve-le par un test pytest qui échoue.
Un vrai bug : le code ne fait pas ce que promettent son nom, sa docstring, ses commentaires, ses messages d'erreur ou la fonction
standard qu'il imite, pour une entrée VALIDE. Ni style, ni entrée interdite, ni fonction interne appelée directement.

À chaque tour, réponds par UNE action, en JSON, précédée d'une courte réflexion :
{{"action": "search", "query": "mots à chercher dans le dépôt"}}
{{"action": "read", "file": "chemin.py", "start": 1, "end": 80}}
{{"action": "test"}} suivi d'un bloc ```python``` : un fichier pytest de 3 à 6 RÈGLES Hypothesis
(@given, une fonction test_ par règle) : l'outil essaie des centaines de valeurs et te rend la plus petite qui casse la règle
{{"action": "conclude", "file": "chemin.py", "line": 12, "description": "ce que le code fait et ce qu'il devrait faire"}} suivi d'un bloc
```python``` : UN seul test SANS Hypothesis, avec la valeur exacte trouvée, qui échoue à cause du bug et passera une fois le code corrigé
{{"action": "give_up"}} si aucun bug n'est prouvé

Méthode : écris des règles toujours vraies d'après le contrat, sans deviner la valeur qui casse. Exemples : écrire puis relire rend la même
chose ; une copie est égale à l'original et de même type ; même résultat que la bibliothèque standard ou qu'une version naïve ; une entrée
hors format est refusée ; deux arguments différents ne sont pas confondus ; aucune exception imprévue. Génère des entrées VALIDES mais
variées : vides, 0, un seul élément, limites exactes, types voisins, sous-classes, options rares (st.sampled_from pour viser les limites
vues dans le code). Une règle cassée peut aussi être fausse : vérifie le contrat avant de conclure. Si tout passe, change de règle et de fonction.

CODE À EXAMINER ({file}, importer avec : {module}) :
{code}

ENQUÊTE JUSQU'ICI :
{history}

Il te reste {steps} action(s), dont {tests} test(s). Ta prochaine action :"""


@dataclass
class Finding:
    file: str
    line: int
    description: str
    test: str


@dataclass
class Investigation:
    finding: Finding | None = None
    steps: list[str] = field(default_factory=list)   # une ligne lisible par action, pour le rapport
    models: Counter = field(default_factory=Counter)


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return re.findall(r"[a-z]{2,}|\d+", text.lower().replace("_", " "))


def search(repo: str, files: list[str], query: str, top: int = 5) -> str:
    """Fonctions du dépôt les plus proches de la requête (BM25). Mesuré sur 45 vrais bugs : bonne fonction parmi les 5 premières
    32 fois, contre 25 avec des embeddings et 31 avec les deux."""
    units = []
    for rel in files:
        try:
            source = (Path(repo) / rel).read_text(encoding="utf-8-sig")
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError):
            continue
        lines = source.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                units.append((rel, node, Counter(_words(rel + " " + "\n".join(lines[node.lineno - 1:node.end_lineno])))))
    if not units:
        return "Aucune fonction dans le dépôt."
    mean = sum(sum(u[2].values()) for u in units) / len(units)
    known = Counter(w for u in units for w in u[2])

    def score(words: Counter) -> float:
        size = sum(words.values())
        return sum(math.log(1 + (len(units) - known[w] + 0.5) / (known[w] + 0.5)) * words[w] * 2.2
                   / (words[w] + 1.2 * (0.25 + 0.75 * size / mean)) for w in set(_words(query)) if w in words)
    best = sorted(((score(u[2]), u) for u in units), key=lambda x: -x[0])[:top]
    return "\n".join(f"{rel}:{n.lineno}-{n.end_lineno} {n.name}" for s, (rel, n, _) in best if s > 0) or "Aucun résultat."


def read(repo: str, files: list[str], rel: str, start: int, end: int) -> str:
    rel = rel.replace("\\", "/")
    if rel not in files:   # jamais hors des fichiers sources du dépôt
        return "Fichier inconnu. Utilise search pour obtenir un chemin exact."
    lines = (Path(repo) / rel).read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    start = max(1, start)
    return "\n".join(f"{i:>5} | {lines[i - 1]}" for i in range(start, min(len(lines), max(start, end), start + 119) + 1)) or "Vide."


def module_name(rel: str) -> str:
    parts = Path(rel).with_suffix("").parts
    parts = parts[1:] if parts[0] == "src" else parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def investigate(router, repo: str, files: list[str], file: str, offset: int, code: str,
                run_test: Callable[[str], TestRunResult], max_steps: int = MAX_STEPS, max_tests: int = MAX_TESTS) -> Investigation:
    """Enquête sur un morceau de code (`offset` = lignes qui le précèdent). `run_test` exécute un fichier pytest sur une copie du dépôt."""
    files = [f.replace("\\", "/") for f in files]
    shown = "\n".join(f"{offset + i:>5} | {line}" for i, line in enumerate(code.splitlines(), 1))
    out, history, tests, source = Investigation(), [], max_tests, ""

    for left in range(max_steps, 0, -1):
        past = "\n\n".join(history)[-HISTORY:] or "(rien)"
        raw, source = router.chat(prompt=PROMPT.format(file=file, module=module_name(file), code=shown, history=past, steps=left, tests=tests),
                                  system_prompt="Tu es un enquêteur rigoureux : tu testes avant d'affirmer.")
        if not raw:
            out.steps.append("IA indisponible : enquête arrêtée")
            return out
        out.models[source] += 1
        act = next((o for o in parse_json_objects(raw) if o.get("action")), {})
        block = re.search(r"```(?:python|py)\s*\n(.*?)(?:```|\Z)", raw, re.DOTALL)
        test, name = (block.group(1).strip() + "\n") if block else "", str(act.get("action", ""))
        if name == "give_up":
            out.steps.append("Abandon : aucun bug prouvé")
            return out
        if name == "search":
            result = search(repo, files, str(act.get("query", "")))
            out.steps.append(f"Cherche « {str(act.get('query', ''))[:60]} »")
        elif name == "read":
            try:
                result = read(repo, files, str(act.get("file", "")), int(act.get("start", 1)), int(act.get("end", 80)))
            except (TypeError, ValueError):
                result = "start et end doivent être des nombres."
            out.steps.append(f"Lit {act.get('file')}:{act.get('start')}")
        elif name in ("test", "conclude") and "def test" in test:
            if tests <= 0 and name == "test":
                result = "Plus aucun essai : conclus avec un test déjà vu en échec, ou give_up."
                out.steps.append("Test refusé : budget épuisé")
            else:
                tests -= name == "test"
                run = run_test(PROFILE + test if "hypothesis" in test else test)
                red = run.failed > 0 and run.errors == 0 and not run.timed_out
                out.steps.append(f"{'Conclut' if name == 'conclude' else 'Teste'} : {run.passed} réussi(s), {run.failed} en échec")
                result = f"{run.passed} réussi(s), {run.failed} en échec, {run.errors} erreur(s)\n{(run.output or '')[-2500:]}"
                if name == "conclude":
                    forced = forced_situation(test)
                    if red and run.passed == 0 and not forced:
                        try:
                            line = int(act.get("line", offset + 1))
                        except (TypeError, ValueError):
                            line = offset + 1
                        rel = str(act.get("file", "")).replace("\\", "/")
                        out.finding = Finding(rel if rel in files else file, max(1, line), str(act.get("description", "")), test)
                        return out
                    result = "CONCLUSION REFUSÉE : " + (f"le test {forced}." if red and forced else
                             "garde seulement le test qui échoue à cause du bug." if red else "le test n'échoue pas par une assertion.") + "\n" + result
        else:
            result = "Réponse illisible : une action JSON, et un bloc ```python``` avec un test pour test ou conclude."
            out.steps.append("Réponse illisible")
        history.append(f"ACTION : {raw.strip()[-1800:]}\nRÉSULTAT : {result}")
    out.steps.append("Budget d'actions épuisé")
    return out
