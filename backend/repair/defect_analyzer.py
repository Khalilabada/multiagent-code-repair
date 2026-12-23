"""
backend/repair/defect_analyzer.py
US04 — Analyse et Classification des défauts.

Tâches :
  K1.2 — Analyse de cause racine (Root Cause Analysis) via LLMRouter + RAG
  K1.3 — Classification selon la taxonomie TaxonomyCategory
  K1.4 — Priorisation des défauts selon sévérité, impact et confiance

Responsable : Khalil Ben Abada
"""

import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectCandidate, DefectAnalysis,
    DefectType, Severity, TaxonomyCategory,
)
from rag.retriever import StaticRAGRetriever
from llm.json_reply import parse_json_object
from llm.llm_router import LLMRouter
from repair.patch_guards import is_dependency, is_tool_only


# =============================================================================
# MAPPAGES STATIQUES (sans LLM)
# =============================================================================

TYPE_TO_TAXONOMY: dict[DefectType, TaxonomyCategory] = {
    DefectType.RUNTIME_ERROR:    TaxonomyCategory.INITIALIZATION_ERROR,
    DefectType.LOGIC_ERROR:      TaxonomyCategory.LOGIC_FLAW,
    DefectType.RESOURCE_LEAK:    TaxonomyCategory.RESOURCE_MANAGEMENT,
    DefectType.SECURITY:         TaxonomyCategory.SECURITY_VULNERABILITY,
    DefectType.TYPE_ERROR:       TaxonomyCategory.TYPE_MISMATCH,
    DefectType.STYLE_VIOLATION:  TaxonomyCategory.CODE_STYLE,
}

TYPE_TO_SEVERITY: dict[DefectType, Severity] = {
    DefectType.SECURITY:         Severity.CRITICAL,
    DefectType.RUNTIME_ERROR:    Severity.HIGH,
    DefectType.RESOURCE_LEAK:    Severity.HIGH,
    DefectType.LOGIC_ERROR:      Severity.MEDIUM,
    DefectType.TYPE_ERROR:       Severity.MEDIUM,
    DefectType.STYLE_VIOLATION:  Severity.LOW,
}

SEVERITY_TO_PRIORITY: dict[Severity, int] = {
    Severity.CRITICAL: 1,
    Severity.HIGH:     3,
    Severity.MEDIUM:   5,
    Severity.LOW:      8,
}

TYPE_TO_CWE: dict[DefectType, str] = {
    DefectType.SECURITY:      "CWE-89",
    DefectType.RUNTIME_ERROR: "CWE-476",
    DefectType.RESOURCE_LEAK: "CWE-772",
    DefectType.LOGIC_ERROR:   "CWE-670",
    DefectType.TYPE_ERROR:    "CWE-704",
}


# =============================================================================
# AGENT D'ANALYSE PRINCIPAL
# =============================================================================

class DefectAnalyzer:
    """
    Agent d'analyse de cause racine, de classification et de priorisation.
    Trace exactement le moteur utilisé : [Cloud], [Ollama] ou [STATIC_FALLBACK].
    """

    def __init__(
        self,
        retriever: StaticRAGRetriever | None = None,
        router: LLMRouter | None = None,
    ):
        self.retriever = retriever or StaticRAGRetriever()
        self.router = router or LLMRouter(task="analysis")
        self.use_cloud = self.router.use_cloud
        self.model = self.router.cloud_model if self.use_cloud else self.router.ollama_model

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def analyze(self, candidate: DefectCandidate, feedback: str = "") -> DefectAnalysis:
        """
        Analyse complète d'un DefectCandidate -> DefectAnalysis.
        `feedback` (US08, K4.3) : retour de l'itération précédente (patch refusé, trace pytest)
        pour réviser le diagnostic au lieu de répéter le même.
        """
        # 1. Contexte RAG (K1.2)
        rag_docs = self.retriever.retrieve(
            query=f"{candidate.linter_rule or ''} {candidate.defect_type.value} {candidate.description} {candidate.code_snippet[:200]}",
            language=candidate.language,
            n_results=2,
        )
        rag_context = self.retriever.format_context_for_prompt(rag_docs)
        rag_used = len(rag_docs) > 0

        # 2. Appel LLM pour RCA (retourne aussi la source réelle)
        if is_dependency(candidate):
            llm_result, actual_model = {
                "root_cause": candidate.description, "impact": candidate.evidence, "fix_complexity": "LOW",
                "suggested_fix": f"Passer à la version {candidate.fixed_version}." if candidate.fixed_version
                else "Remplacer la bibliothèque ou limiter son usage."}, "Déterministe [OSV]"
        elif is_tool_only(candidate):   # mise en forme : pas de cause à chercher, pas d'appel IA
            llm_result, actual_model = {}, "Déterministe [Ruff]"
        else:
            llm_result, actual_model = self._call_llm_for_rca(candidate, rag_context, feedback)

        # 3. Classification taxonomique (K1.3)
        taxonomy = TYPE_TO_TAXONOMY.get(candidate.defect_type, TaxonomyCategory.UNKNOWN)

        # 4. Sévérité, priorité et CWE dynamique (K1.4)
        severity = self._compute_severity(candidate)
        priority = self._compute_priority(candidate, severity)
        # Le LLM a répondu « aucun CWE » : on le croit. Le CWE par type (ex. toute faille = injection SQL)
        # n'est qu'un secours quand aucun LLM n'a répondu.
        cwe_id = self._valid_cwe(llm_result.get("cwe_id")) or (
            None if llm_result else TYPE_TO_CWE.get(candidate.defect_type))

        fix_complexity = str(llm_result.get("fix_complexity") or "").strip().upper()
        if fix_complexity not in ("LOW", "MEDIUM", "HIGH"):
            fix_complexity = "MEDIUM"

        # 5. Construction du DefectAnalysis
        # _text() garantit une chaîne non vide : un LLM qui renvoie null, un nombre
        # ou "" ne doit pas faire échouer la validation Pydantic.
        return DefectAnalysis(
            defect_id         = candidate.id,
            root_cause        = self._text(llm_result, "root_cause", self._fallback_root_cause(candidate)),
            probable_cause    = self._text(llm_result, "probable_cause", candidate.description),
            affected_function = self._text(llm_result, "affected_function", self._extract_function(candidate)),
            impact            = self._text(llm_result, "impact", self._fallback_impact(candidate)),
            taxonomy          = taxonomy,
            cwe_id            = cwe_id,
            severity          = severity,
            priority          = priority,
            confidence        = min(1.0, candidate.confidence + (0.05 if rag_used else 0.0)),
            suggested_fix     = self._text(llm_result, "suggested_fix", self._fallback_fix(candidate)),
            fix_complexity    = fix_complexity,
            model_used        = actual_model,
            rag_context_used  = rag_used,
        )

    def analyze_batch(self, candidates: list[DefectCandidate]) -> list[DefectAnalysis]:
        """Analyse une liste de candidats triés par priorité décroissante (K1.4)."""
        priority_order = {
            DefectType.SECURITY:        0,
            DefectType.RUNTIME_ERROR:   1,
            DefectType.RESOURCE_LEAK:   2,
            DefectType.LOGIC_ERROR:     3,
            DefectType.TYPE_ERROR:      4,
            DefectType.STYLE_VIOLATION: 5,
        }
        sorted_candidates = sorted(
            candidates,
            key=lambda c: (priority_order.get(c.defect_type, 9), -c.confidence),
        )
        return [self.analyze(c) for c in sorted_candidates]

    # ------------------------------------------------------------------
    # K1.2 — Appel LLM pour Root Cause Analysis
    # ------------------------------------------------------------------

    def _call_llm_for_rca(
        self, candidate: DefectCandidate, rag_context: str, feedback: str = ""
    ) -> tuple[dict, str]:
        prompt = self._build_rca_prompt(candidate, rag_context, feedback)
        raw, source = self.router.chat(prompt=prompt)
        if not raw:
            return {}, "STATIC_FALLBACK [Non-LLM]"

        parsed = self._parse_llm_json(raw)
        if not parsed:
            return {}, "STATIC_FALLBACK [JSON Invalide]"
        return parsed, source

    def _build_rca_prompt(self, candidate: DefectCandidate, rag_context: str, feedback: str = "") -> str:
        feedback_section = (
            "\nTENTATIVE PRÉCÉDENTE ÉCHOUÉE (révise ton diagnostic en conséquence) :\n"
            f"{feedback}\n"
            if feedback else ""
        )
        return f"""Tu es un expert en ingénierie logicielle spécialisé en analyse de défauts (Root Cause Analysis).

DÉFAUT DÉTECTÉ :
  ID          : {candidate.id}
  Fichier     : {candidate.file_path} (ligne {candidate.line_start})
  Type        : {candidate.defect_type.value}
  Description : {candidate.description}
  Extrait     : {candidate.code_snippet}
  Règle       : {candidate.linter_rule}

CONTEXTE RAG :
{rag_context}
{feedback_section}
Réponds UNIQUEMENT avec ce JSON (sans texte autour) :
{{
  "root_cause": "<cause technique précise en 1 phrase>",
  "probable_cause": "<hypothèse principale sur l'origine>",
  "affected_function": "<nom de la fonction/méthode impactée>",
  "impact": "<conséquence concrète : crash / faille / comportement erroné>",
  "cwe_id": "<identifiant CWE (format CWE-<numéro>) qui décrit PRÉCISÉMENT ce défaut, ou null si aucun ne correspond>",
  "suggested_fix": "<stratégie de correction précise>",
  "fix_complexity": "<LOW, MEDIUM ou HIGH>"
}}"""

    # ------------------------------------------------------------------
    # K1.3 — Helpers de classification
    # ------------------------------------------------------------------

    def _extract_function(self, candidate: DefectCandidate) -> str:
        match = re.search(r"def\s+(\w+)\s*\(", candidate.code_snippet)
        if match:
            return match.group(1) + "()"
        return "Fonction inconnue"

    # ------------------------------------------------------------------
    # K1.4 — Calcul de sévérité et priorité
    # ------------------------------------------------------------------

    def _compute_severity(self, candidate: DefectCandidate) -> Severity:
        if candidate.severity:
            return candidate.severity
        base = TYPE_TO_SEVERITY.get(candidate.defect_type, Severity.LOW)
        if candidate.confidence >= 0.90 and base == Severity.MEDIUM:
            return Severity.HIGH
        return base

    def _compute_priority(self, candidate: DefectCandidate, severity: Severity) -> int:
        base_priority = SEVERITY_TO_PRIORITY.get(severity, 5)
        if candidate.confidence < 0.70:
            base_priority = min(10, base_priority + 2)
        return base_priority

    # ------------------------------------------------------------------
    # Fallbacks sans LLM
    # ------------------------------------------------------------------

    def _fallback_root_cause(self, candidate: DefectCandidate) -> str:
        causes = {
            DefectType.RUNTIME_ERROR:   "Variable ou ressource non initialisée avant utilisation.",
            DefectType.LOGIC_ERROR:     "Condition ou branche logique incorrecte dans le flux d'exécution.",
            DefectType.RESOURCE_LEAK:   "Ressource ouverte non fermée en fin de portée.",
            DefectType.SECURITY:        "Données non sécurisées exposées ou exécutées directement.",
            DefectType.TYPE_ERROR:      "Incompatibilité de type entre les opérandes.",
            DefectType.STYLE_VIOLATION: "Non-conformité aux conventions de style du projet.",
        }
        return causes.get(candidate.defect_type, candidate.description)

    def _fallback_impact(self, candidate: DefectCandidate) -> str:
        impacts = {
            DefectType.RUNTIME_ERROR:   "Crash de l'application ou exception non gérée en production.",
            DefectType.LOGIC_ERROR:     "Résultat incorrect retourné, comportement imprévisible.",
            DefectType.RESOURCE_LEAK:   "Épuisement des descripteurs de fichiers ou mémoire.",
            DefectType.SECURITY:        "Exposition de données sensibles ou exécution de code arbitraire.",
            DefectType.TYPE_ERROR:      "Erreur de type à l'exécution ou résultat incorrect.",
            DefectType.STYLE_VIOLATION: "Lisibilité réduite, maintenance complexifiée.",
        }
        return impacts.get(candidate.defect_type, "Impact non déterminé.")

    def _fallback_fix(self, candidate: DefectCandidate) -> str:
        fixes = {
            DefectType.RUNTIME_ERROR:   "Initialiser la variable avant utilisation ou ajouter une vérification.",
            DefectType.LOGIC_ERROR:     "Ajouter la branche manquante ou corriger la condition.",
            DefectType.RESOURCE_LEAK:   "Utiliser un bloc 'with' ou appeler explicitement .close().",
            DefectType.SECURITY:        "Paramétrer les requêtes et ne jamais exécuter de code utilisateur.",
            DefectType.TYPE_ERROR:      "Vérifier et convertir les types avant l'opération.",
            DefectType.STYLE_VIOLATION: "Appliquer le formateur automatique (ruff format / prettier).",
        }
        return fixes.get(candidate.defect_type, "Revoir la logique du code.")

    @staticmethod
    def _text(data: dict, key: str, fallback: str) -> str:
        """Valeur texte non vide du LLM, sinon le fallback statique."""
        value = data.get(key)
        if value is None or isinstance(value, (dict, list)):
            return fallback
        value = str(value).strip()
        if not value or value.lower() in ("null", "none", "n/a"):
            return fallback
        return value

    @staticmethod
    def _valid_cwe(value) -> str | None:
        """Normalise un identifiant CWE ('cwe-22', 'CWE 22' -> 'CWE-22'), sinon None."""
        if not value:
            return None
        match = re.search(r"CWE[\s\-_]*(\d+)", str(value), re.IGNORECASE)
        return f"CWE-{match.group(1)}" if match else None

    def _parse_llm_json(self, raw: str) -> dict:
        return parse_json_object(raw)
