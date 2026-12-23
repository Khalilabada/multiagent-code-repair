"""
backend/analyzer/llm_detector.py
Tâche A3.3 : Détection de défauts assistée par LLM et enrichie par le RAG statique.
Utilise le routeur centralisé LLMRouter (Cloud -> Ollama -> Fallback gracieux).
Responsable : Azza Jaziri & Khalil Ben Abada
"""

import sys
import re
from pathlib import Path

# Ajouter backend au path pour importer core, rag et llm
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import DefectCandidate, DefectType, DetectionSource
from core.config import settings
from rag.retriever import StaticRAGRetriever
from llm.json_reply import parse_json_objects
from llm.llm_router import LLMRouter
from analyzer import detection_cache


TRACE_STEPS = """1. D'abord, sous le titre RAISONNEMENT : pour CHAQUE fonction ou méthode du morceau, note son contrat en une ligne, puis exécute-la
   à la main sur 3 à 5 entrées limites qui la concernent (vide, un seul élément, valeur égale à la limite, 0, objet valide mais « faux »
   au sens booléen, itérateur à usage unique, casse différente, plus d'éléments que prévu, argument optionnel fourni ou absent).
   Écris le résultat obtenu et le résultat attendu. Sois bref.
2. Ensuite, sous le titre JSON : le tableau des seuls écarts RÉELS entre obtenu et attendu, au format ci-dessous :"""


class LLMDetector:
    """
    Détecteur de défauts intelligent exploitant LLMRouter
    (Cloud en priorité avec failover automatique sur Ollama local).
    """
    cache_tag = ""   # non vide = modèle fort : raisonnement écrit et cache séparé

    def __init__(
        self,
        retriever: StaticRAGRetriever | None = None,
        router: LLMRouter | None = None,
    ):
        self.retriever = retriever or StaticRAGRetriever()
        self.router = router or LLMRouter(task="detection")
        # Un même prompt a deux réponses en cache : celle des modèles rapides et celle des modèles forts
        self.cache_tag = "\nstrong" if getattr(self.router, "task", "") == "strong_detection" else ""
        self.use_cloud = self.router.use_cloud
        self.model = self.router.cloud_model if self.use_cloud else self.router.ollama_model
        # Qui a répondu à chaque morceau (modèle, cache, personne) : rapporté tel quel, sans embellir
        import threading
        from collections import Counter
        self.sources: Counter = Counter()
        self._sources_lock = threading.Lock()

    def _note_source(self, source: str, answered: bool) -> None:
        label = "cache" if source == "cache" else (source.replace(" [Cloud]", "").replace(" [Ollama]", " (local)")
                                                     if answered else "aucune réponse")
        with self._sources_lock:
            self.sources[label] += 1

    def detect_in_code(
        self,
        file_path: str,
        code: str,
        language: str = "python",
        static_signals: list[DefectCandidate] | None = None,
        file_context: str = "",
    ) -> list[DefectCandidate]:
        """
        Analyse un fichier de code pour détecter les défauts sémantiques et logiques.
        """
        # 1. Récupération du contexte RAG (A2.4)
        # Désactivé par défaut en détection : aucun bénéfice mesuré (7/7 avec et sans RAG) et une fiche qui
        # « ressemble » a déjà fait inventer un défaut (KB-PY-034). Le RAG reste actif pour la réparation.
        rag_context = ""
        if settings.RAG_IN_DETECTION:
            rag_query = f"Bugs et erreurs courantes dans du code {language} :\n{code[:300]}"
            retrieved_docs = self.retriever.retrieve(query=rag_query, language=language, n_results=2)
            rag_context = self.retriever.format_context_for_prompt(retrieved_docs)

        # 2. Construction du prompt
        prompt = self._build_detection_prompt(
            file_path=file_path,
            code=code,
            language=language,
            static_signals=static_signals or [],
            rag_context=rag_context,
            file_context=file_context,
        )

        # 3. Appel du modèle LLM via le routeur unifié, sauf si ce prompt exact a déjà reçu une réponse fiable
        cached = detection_cache.get(prompt + self.cache_tag)
        if cached is not None:
            raw_response, source = cached, "cache"
        else:
            raw_response, source = self._call_llm_with_source(prompt)
        self._note_source(source, bool(raw_response))
        if not raw_response:
            return []

        # 4. Conversion de la réponse JSON en objets DefectCandidate
        found = self._parse_llm_response(
            raw_response=raw_response,
            file_path=file_path,
            language=language,
            rag_context=rag_context,
            code=code,
        )
        if cached is None:
            detection_cache.put(prompt + self.cache_tag, raw_response, source, empty=not found)
        return found

    def _build_detection_prompt(
        self,
        file_path: str,
        code: str,
        language: str,
        static_signals: list[DefectCandidate],
        rag_context: str,
        file_context: str = "",
    ) -> str:
        if static_signals:
            signals_summary = (
                "DÉJÀ SIGNALÉS par le linter (inutile de les répéter, sauf pour corriger leur type) :\n"
            )
            for s in static_signals:
                signals_summary += f"- Ligne {s.line_start}: [{s.linter_rule}] {s.description}\n"
        else:
            signals_summary = "Aucun signal statique préliminaire."

        # Lignes numérotées : le LLM ne compte plus les lignes lui-même (source d'erreurs ±1)
        context_block = ""
        if file_context:
            context_block = (
                "CONTEXTE DU FICHIER : le code ci-dessous n'est qu'UN MORCEAU du fichier. Ces noms sont déjà importés "
                "ou définis AILLEURS dans le fichier ; ne les signale JAMAIS comme « non définis » ou « non importés » :\n"
                f"{file_context}\n")
        # Bloc RAG envoyé seulement s'il contient quelque chose (RAG désactivé en détection par défaut : ~60 jetons par appel)
        rag_block = ""
        if rag_context.strip():
            rag_block = ("CONNAISSANCES DE RÉFÉRENCE (RAG) — documentation générale, PAS une preuve : ne signale JAMAIS un défaut "
                         "parce qu'une fiche y ressemble ; il doit être visible dans le code ci-dessous :\n"
                         f"{rag_context}\n\n")
        numbered = "\n".join(f"{i:>4} | {line}" for i, line in enumerate(code.splitlines(), start=1))

        # Les modèles forts raisonnent par écrit avant de conclure ; les rapides répondent directement
        steps = TRACE_STEPS if self.cache_tag else "Réponds UNIQUEMENT avec un tableau JSON valide (sans aucun texte d'accompagnement) :"
        nothing = "S'il n'y a aucun écart, le tableau est []." if self.cache_tag else "Si aucun défaut avéré n'est présent, réponds : []."
        return f"""Tu es un expert mondial en ingénierie logicielle et détection de défauts (APR).
Analyse le code suivant pour identifier les anomalies logiques, de sécurité ou d'exécution.

FICHIER : {file_path}
LANGAGE : {language}

{rag_block}{signals_summary}

{context_block}CODE SOURCE (chaque ligne est préfixée de son numéro et de " | ", qui ne font PAS partie du code) :
```
{numbered}
```

MISSION : trouve surtout ce qu'un linter NE VOIT PAS, en suivant chaque chemin d'exécution :
- variable utilisée sans être initialisée sur une branche (if/elif sans else, boucle vide) ;
- erreurs de bornes (range(len(x) - 1), <= au lieu de <), division par zéro ou liste vide ;
- None non géré, mauvaise condition, résultat incorrect pour une entrée valide ;
- code qui CONTREDIT sa propre spécification : lis chaque docstring, commentaire et nom de fonction comme un
  contrat, puis vérifie que le code le respecte, y compris aux valeurs limites (ex. « insensible à la casse »
  mais comparaison stricte ; « 65 ans et plus » mais `> 65` ; page « 1-indexée » mais indice partant de 0 ;
  « 0 si absent » mais KeyError) ;
- ressources non fermées, failles de sécurité (eval, injection, secrets en dur).
Ne signale que des défauts AVÉRÉS, avec le numéro de ligne exact indiqué à gauche.
"code_snippet" = la ligne fautive SANS son numéro.

INSTRUCTIONS :
{steps}
[
  {{
    "line_start": <int>,
    "line_end": <int>,
    "code_snippet": "<extrait exact>",
    "defect_type": "LOGIC_ERROR" | "RUNTIME_ERROR" | "RESOURCE_LEAK" | "SECURITY" | "TYPE_ERROR" | "STYLE_VIOLATION",
    "description": "<explication courte et précise>",
    "evidence": "<preuve technique>",
    "confidence": <float entre 0.5 et 1.0>
  }}
]

{nothing}
"""

    def _call_llm_with_source(self, prompt: str) -> tuple[str | None, str]:
        """Comme _call_llm, avec le nom du modèle qui a répondu (utile au cache)."""
        # La consigne système par défaut (« uniquement du JSON ») interdirait le raisonnement demandé
        extra = {"system_prompt": "Tu es un relecteur de code rigoureux."} if self.cache_tag else {}
        try:
            raw, source = self.router.chat(prompt=prompt, **extra)
        except (TypeError, ValueError):   # routeur de test qui ne renvoie que le texte
            return self._call_llm(prompt), ""
        return raw, source or ""

    def _call_llm(self, prompt: str) -> str | None:
        """Délègue l'appel avec failover au routeur centralisé."""
        raw, _ = self.router.chat(prompt=prompt)
        return raw

    def _parse_llm_response(
        self,
        raw_response: str,
        file_path: str,
        language: str,
        rag_context: str,
        code: str = "",
    ) -> list[DefectCandidate]:
        candidates: list[DefectCandidate] = []
        code_lines = code.splitlines()
        # Ce qui précède le dernier titre JSON (« ## JSON », « 2. JSON : », « ```json ») est du raisonnement, brouillons compris
        answer = re.split(r"(?mi)^[ \t#*`\d.]*JSON[ \t:*`]*(?=\[|$)", raw_response or "")[-1]
        items = [i for i in parse_json_objects(answer) if "line_start" in i or "description" in i]
        valid_types = {e.value for e in DefectType}

        for idx, item in enumerate(items, start=1):
            try:   # un élément mal formé est ignoré, les autres défauts du morceau restent
                snippet = str(item.get("code_snippet") or "N/A")
                line_start = max(1, int(item.get("line_start", 1)))
                line_end = max(line_start, int(item.get("line_end", line_start)))
                # Recaler la ligne sur l'extrait réel si le LLM s'est trompé de quelques lignes
                fixed = self._snap_line(code_lines, snippet, line_start)
                if fixed is not None and fixed != line_start:
                    line_end, line_start = fixed + (line_end - line_start), fixed
                raw_type = item.get("defect_type", "LOGIC_ERROR")
                d_type = DefectType(raw_type) if raw_type in valid_types else DefectType.LOGIC_ERROR

                candidates.append(
                    DefectCandidate(
                        id=f"DEF-LLM-{idx:03d}",
                        language=language,
                        file_path=file_path,
                        line_start=line_start,
                        line_end=line_end,
                        code_snippet=snippet,
                        defect_type=d_type,
                        linter_rule="LLM_DETECT",
                        description=item.get("description", "Anomalie logique détectée par LLM"),
                        evidence=item.get("evidence", "Raisonnement sémantique LLM"),
                        confidence=min(1.0, max(0.0, float(item.get("confidence", 0.85)))),
                        detection_source=DetectionSource.LLM,
                        rag_context=rag_context[:300],
                    )
                )
            except (TypeError, ValueError):   # ValidationError de pydantic hérite de ValueError
                continue

        return candidates

    @staticmethod
    def _snap_line(code_lines: list[str], snippet: str, hint: int, radius: int = 5) -> int | None:
        """Ligne (1-indexée) la plus proche de `hint` dont le contenu correspond à la 1re ligne de l'extrait."""
        first = next((l.strip() for l in snippet.splitlines() if l.strip()), "")
        first = re.sub(r"^\d+\s*\|\s?", "", first)  # numéro recopié par erreur
        if not first or first == "N/A" or not code_lines:
            return None
        matches = [i for i, l in enumerate(code_lines, start=1) if l.strip() == first]
        close = [i for i in matches if abs(i - hint) <= radius]
        return min(close, key=lambda i: abs(i - hint)) if close else None
