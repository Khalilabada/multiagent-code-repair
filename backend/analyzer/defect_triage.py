"""
backend/analyzer/defect_triage.py
Tri des défauts candidats : « est-ce un VRAI bug ? »

Deux étages :
  1. Classe DÉTERMINISTE (sans coût) : bug | audit | hygiene
       bug      défaut probable (erreur logique, ressource non fermée, nom indéfini, ...)
       audit    avertissement de sécurité à examiner, que le code ne peut pas « corriger » (S603, S105, ...)
       hygiene  style ou propreté (try/except/pass, assert, simplifications, ...)
  2. Vérification par le LLM, sur les meilleurs candidats seulement : REAL | NOISE | UNSURE.
     Prudente : en cas de doute, UNSURE. Une défaillance du LLM laisse les candidats inchangés.

Le palier (triage_tier) ordonne ensuite la file de réparation : bugs confirmés d'abord, bruit en dernier.
"""

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer import detection_cache
from analyzer.defect_filter import AUDIT_RULES, is_hygiene
from core.config import settings
from core.schemas import DefectCandidate
from llm.json_reply import parse_json_object

REAL, NOISE, UNSURE = "REAL", "NOISE", "UNSURE"
VERDICTS = (REAL, NOISE, UNSURE)


def triage_class(c: DefectCandidate) -> str:
    """bug | audit | hygiene (déterministe)."""
    if (c.linter_rule or "").upper() in AUDIT_RULES:
        return "audit"
    return "hygiene" if is_hygiene(c) else "bug"


def triage_tier(c: DefectCandidate) -> int:
    """0 = bug confirmé, 1 = bug probable, 2 = à auditer, 3 = hygiène ou bruit. Plus petit = traité d'abord."""
    cls = triage_class(c)
    verdict = getattr(c, "triage_verdict", None)
    if cls == "hygiene" or verdict == NOISE:
        return 3
    base = 1 if cls == "bug" else 2
    return max(0, base - 1) if verdict == REAL else base


UNDEFINED_CLAIM = re.compile(
    r"non défini|pas défini|n.est pas défini|jamais défini|non déclaré|not defined|undefined|"
    r"non importé|pas importé|n.est pas importé|not imported|NameError|import manquant|missing import",
    re.IGNORECASE)
UNDEFINED_RULES = frozenset({"F821", "F822", "F823"})


def _names_local_variable(repo_path: str, c: DefectCandidate) -> bool:
    """La plainte cite-t-elle une variable affectée dans la fonction du défaut ? Ruff ne voit pas qu'une branche l'oublie.
    shortcut: fonctions seulement ; au niveau du module, une variable oubliée par une branche reste classée bruit."""
    import ast
    try:
        tree = ast.parse((Path(repo_path) / c.file_path).read_text(encoding="utf-8-sig", errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return False
    local = {n.id for f in ast.walk(tree)
             if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.lineno <= c.line_start <= (f.end_lineno or f.lineno)
             for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return bool(local & set(re.findall(r"\w+", f"{c.description} {c.evidence}")))


def crosscheck_undefined_names(repo_path: str, candidates: list[DefectCandidate],
                               rules_by_file: dict[str, set[str]]) -> list[DefectCandidate]:
    """
    Recoupement DÉTERMINISTE : une IA qui ne lit qu'un morceau de fichier peut croire qu'un nom est « non défini ».
    Ruff lit le fichier entier : s'il ne signale aucun nom indéfini (F821…) dans ce fichier, la plainte de l'IA est
    marquée bruit. N'agit que sur les candidats venus de l'IA seule ; à n'appeler que si Ruff a réellement tourné.
    Une variable locale oubliée par une branche (UnboundLocalError) est un vrai bug que Ruff ignore : on n'y touche pas.
    """
    out = []
    for c in candidates:
        source = getattr(c.detection_source, "value", c.detection_source)
        if (source == "llm" and UNDEFINED_CLAIM.search(f"{c.description} {c.evidence}")
                and not (rules_by_file.get(c.file_path, set()) & UNDEFINED_RULES)
                and not _names_local_variable(repo_path, c)):
            c = c.model_copy(update={
                "triage_verdict": NOISE,
                "triage_reason": "Ruff, qui lit le fichier entier, ne signale aucun nom indéfini : "
                                 "l'IA n'a probablement vu qu'un morceau du fichier."})
        out.append(c)
    return out


def crosscheck_class_members(repo_path: str, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
    """« self.px n'est pas défini » alors que px est une méthode de la classe, hors du morceau lu par l'IA : bruit.
    Seuls les méthodes et attributs de classe comptent (toujours définis) ; un self.x affecté plus tard reste un doute."""
    import ast
    out = []
    for c in candidates:
        text = f"{c.description} {c.evidence}"
        names = set(re.findall(r"\bself\.(\w+)", text))
        source = getattr(c.detection_source, "value", c.detection_source)
        if source == "llm" and names and re.search(r"AttributeError|défini|undefined|not defined", text, re.IGNORECASE):
            try:
                tree = ast.parse((Path(repo_path) / c.file_path).read_text(encoding="utf-8-sig", errors="ignore"))
            except (OSError, SyntaxError, ValueError):
                tree = ast.Module([], [])
            members = {m for n in ast.walk(tree)
                       if isinstance(n, ast.ClassDef) and n.lineno <= c.line_start <= (n.end_lineno or n.lineno)
                       for m in _members(n)}
            if names <= members:
                c = c.model_copy(update={"triage_verdict": NOISE, "triage_reason":
                                         f"{', '.join(sorted(names))} : bien défini dans la classe, hors du morceau lu par l'IA."})
        out.append(c)
    return out


def crosscheck_properties(repo_path: str, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
    """« Parenthèses oubliées sur job.should_run » alors que should_run est une @property du fichier : bruit."""
    import ast
    out = []
    for c in candidates:
        text = f"{c.description} {c.evidence}"
        source = getattr(c.detection_source, "value", c.detection_source)
        if source == "llm" and re.search(r"parenth[eè]s|bound method|always truthy", text, re.IGNORECASE):
            try:
                tree = ast.parse((Path(repo_path) / c.file_path).read_text(encoding="utf-8-sig", errors="ignore"))
            except (OSError, SyntaxError, ValueError):
                tree = ast.Module([], [])
            # Dans les classes seulement : une fonction du module peut porter le nom de la propriété (schedule.idle_seconds)
            methods = [n for k in ast.walk(tree) if isinstance(k, ast.ClassDef) for n in k.body
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            props = {n.name for n in methods if any(ast.unparse(d).endswith("property") for d in n.decorator_list)}
            # Le même nom, simple méthode dans une autre classe : impossible de trancher
            props -= {n.name for n in methods if not n.decorator_list}
            named = {m for m in re.findall(r"\.(\w+)", c.code_snippet) if re.search(rf"\b{m}\b", text)} & props
            if named:
                c = c.model_copy(update={"triage_verdict": NOISE, "triage_reason":
                                         f"{', '.join(sorted(named))} : propriété (@property), à lire sans parenthèses."})
        out.append(c)
    return out


def _members(cls) -> list[str]:
    """Méthodes et attributs déclarés dans le corps d'une classe."""
    import ast
    out = []
    for n in cls.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(n.name)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            out += [t.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)]
    return out


def file_context(code: str, limit: int = 1500) -> str:
    """Imports et noms définis au niveau module (via ast), pour éclairer l'IA qui ne lit qu'un morceau du fichier."""
    import ast
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return ""
    imported, defined, members = [], [], []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported += [(a.asname or a.name).split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported += [a.asname or a.name for a in node.names]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.append(node.name)
            if isinstance(node, ast.ClassDef):
                members.append(f"Membres de la classe {node.name} : {', '.join(_members(node))}\n")
        elif isinstance(node, ast.Assign):
            defined += [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.append(node.target.id)
    text = ""
    if imported:
        text += "Importés : " + ", ".join(dict.fromkeys(imported)) + "\n"
    if defined:
        text += "Définis au niveau du module : " + ", ".join(dict.fromkeys(defined)) + "\n"
    return (text + "".join(members))[:limit]


TRIAGE_PROMPT = """Tu es un relecteur de code Python senior. Pour chaque défaut CANDIDAT ci-dessous, décide s'il s'agit
d'un VRAI BUG.

- REAL   : le code produit un comportement incorrect observable (plantage, mauvais résultat, message d'erreur faux, fuite de ressource,
           faille exploitable) dans un usage réaliste.
- NOISE  : le code est correct, ou l'avertissement ne correspond à aucun bug (style, avertissement de sécurité
           générique, usage voulu, cas protégé ailleurs, hypothèse invraisemblable).
- UNSURE : impossible de trancher avec cet extrait.

Si un commentaire ou une docstring du code décrit le comportement signalé comme VOULU (ex. « pour des octets, rien ne se passe »), c'est NOISE.
Une valeur à remplir par l'utilisateur (chemin vide « put your file path here », clé factice) ou un module réservé au système visé
par le script (winsound dans un outil Windows), c'est NOISE.
Sois PRUDENT : si tu n'es pas certain, réponds UNSURE. Ne réponds jamais REAL par défaut.
Réponds UNIQUEMENT par un JSON, sans texte autour :
{{"verdicts": [{{"id": "<id>", "verdict": "REAL|NOISE|UNSURE", "reason": "une phrase"}}]}}

CANDIDATS :
{blocks}
"""


class DefectTriager:
    def __init__(self, router=None, max_candidates: int | None = None, batch_size: int | None = None, strong_router=None):
        self._router = router
        self._strong = strong_router
        self._only_judge = router is not None and strong_router is None   # juge imposé par l'appelant : tous ses avis comptent
        if router is None and strong_router is None:
            from llm.llm_router import LLMRouter
            strong = LLMRouter(task="strong_triage")
            self._strong = strong if strong.use_cloud else None
        self.max_candidates = settings.TRIAGE_MAX_CANDIDATES if max_candidates is None else max_candidates
        self.batch_size = max(1, settings.TRIAGE_BATCH if batch_size is None else batch_size)

    @property
    def router(self):
        if self._router is None:
            from llm.llm_router import LLMRouter
            self._router = LLMRouter(task="triage")   # même juge que la détection : un modèle faible ne doit pas l'annuler
        return self._router

    def _ask_strong(self, prompt: str) -> tuple[str | None, str]:
        """Réponse du modèle fort, ou rien une fois STRONG_BUDGET dépassé : le modèle rapide prend alors le relais."""
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(self._strong.chat, prompt=prompt).result(
                timeout=max(0.0, self._strong.deadline - time.monotonic()))
        except TimeoutError:
            return None, "délai dépassé"
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _judge(self, prompt: str, batch: list[DefectCandidate]) -> dict[str, tuple[str, str]]:
        """Avis du modèle fort, sinon du modèle rapide. Mesuré sur 12 vrais bugs : le rapide en classe 8 en bruit.
        Son « bruit » n'écarte donc pas un défaut trouvé par l'IA : il devient un doute."""
        ids = {c.id for c in batch}
        for router, tag in ((self._strong, "\nstrong"), (self.router, "")):
            if router is None:
                continue
            if router is self._strong:
                router.should_stop = getattr(self.router, "should_stop", lambda: False)
            raw, source = detection_cache.get(prompt + tag), "cache"   # même code, même verdict d'une analyse à l'autre
            if raw is None and router is self._strong:
                raw, source = self._ask_strong(prompt)
            elif raw is None:
                raw, source = router.chat(prompt=prompt)
            parsed = self._parse(raw, ids)
            if not parsed:
                continue
            detection_cache.put(prompt + tag, raw, source, empty=False)
            if router is not self._strong and not self._only_judge:
                from_ai = {c.id for c in batch if getattr(c.detection_source, "value", c.detection_source) == "llm"}
                parsed = {i: (UNSURE, f"À vérifier, avis d'un modèle rapide : {why}") if v == NOISE and i in from_ai else (v, why)
                          for i, (v, why) in parsed.items()}
            return parsed
        return {}

    # ------------------------------------------------------------------
    def triage(self, repo_path: str, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Retourne la même liste (même ordre) avec triage_verdict / triage_reason renseignés quand le LLM a tranché."""
        # Un recoupement déterministe a déjà conclu (bruit, ou vulnérabilité publiée) : l'avis de l'IA l'écrasait
        chosen = [c for c in candidates if triage_class(c) != "hygiene" and c.triage_verdict is None]
        # Les bugs « de sens » trouvés par l'IA passent avant les avertissements de sécurité du linter (S603...) :
        # ce sont eux qui contiennent les vrais bugs, ils ne doivent pas être écartés par le plafond.
        chosen.sort(key=lambda c: triage_class(c) == "audit")
        if self.max_candidates:
            chosen = chosen[: self.max_candidates]
        verdicts: dict[str, tuple[str, str]] = {}

        def judge(batch: list[DefectCandidate]) -> dict[str, tuple[str, str]]:
            try:
                return self._judge(self._prompt(repo_path, batch), batch)
            except Exception as exc:   # le tri est une aide : jamais bloquant
                print(f"⚠️ Vérification IA des défauts impossible : {exc}")
                return {}
        if self._strong is not None:
            self._strong.deadline = time.monotonic() + settings.STRONG_BUDGET
        # Le modèle fort met 30 à 60 s par lot (mesuré) : les lots partent ensemble
        with ThreadPoolExecutor(max_workers=settings.LLM_DETECT_WORKERS) as pool:
            for found in pool.map(judge, [chosen[i:i + self.batch_size] for i in range(0, len(chosen), self.batch_size)]):
                verdicts.update(found)
        if not verdicts:
            return candidates
        return [c.model_copy(update={"triage_verdict": verdicts[c.id][0], "triage_reason": verdicts[c.id][1]})
                if c.id in verdicts else c for c in candidates]

    # ------------------------------------------------------------------
    def _prompt(self, repo_path: str, batch: list[DefectCandidate]) -> str:
        blocks = []
        for c in batch:
            blocks.append(
                f"### {c.id} | {c.file_path}:{c.line_start} | source={c.detection_source.value} | "
                f"règle={c.linter_rule or '-'} | {c.description}\n{self._context(repo_path, c)}")
        return TRIAGE_PROMPT.format(blocks="\n\n".join(blocks))

    @staticmethod
    def _context(repo_path: str, c: DefectCandidate, radius: int = 6, max_lines: int = 80) -> str:
        """Lignes numérotées : la fonction entière qui contient le défaut (sa docstring est le contrat que le
        détecteur a vérifié), sinon ±radius lignes ; repli sur l'extrait du candidat."""
        import ast
        try:
            text = (Path(repo_path) / c.file_path).read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            return c.code_snippet
        lines = text.splitlines()
        lo, hi = max(0, c.line_start - 1 - radius), min(len(lines), c.line_end + radius)
        try:
            spans = [(n.lineno - 1, n.end_lineno) for n in ast.walk(ast.parse(text))
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and n.lineno <= c.line_start <= (n.end_lineno or n.lineno)]
        except (SyntaxError, ValueError):
            spans = []
        if spans:
            a, b = min(spans, key=lambda s: s[1] - s[0])   # la fonction la plus interne
            if b - a <= max_lines:
                lo, hi = min(lo, a), max(hi, b)
        return "\n".join(f"{n + 1:>5}| {lines[n]}" for n in range(lo, hi))

    @staticmethod
    def _parse(raw: str | None, allowed: set[str]) -> dict[str, tuple[str, str]]:
        items = parse_json_object(raw).get("verdicts", [])
        out: dict[str, tuple[str, str]] = {}
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            cid, verdict = str(it.get("id", "")), str(it.get("verdict", "")).upper().strip()
            if cid in allowed and verdict in VERDICTS:
                out[cid] = (verdict, str(it.get("reason", ""))[:300])
        return out
