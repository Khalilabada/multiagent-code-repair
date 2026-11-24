"""
backend/repair/defect_analyzer.py
US04 — Analyse et Classification des défauts.

Tâches :
  K1.2 — Analyse de cause racine (Root Cause Analysis) via LLM + RAG
  K1.3 — Classification selon la taxonomie TaxonomyCategory
  K1.4 — Priorisation des défauts selon sévérité, impact et confiance

Responsable : Khalil Ben Abada
"""

import sys
import json
import re
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from core.config import settings
from core.schemas import (
    DefectCandidate, DefectAnalysis,
    DefectType, Severity, TaxonomyCategory,
)
from rag.retriever import StaticRAGRetriever


# =============================================================================
# MAPPAGES STATIQUES (sans LLM)
# =============================================================================

# K1.3 — Mapping DefectType → TaxonomyCategory
TYPE_TO_TAXONOMY: dict[DefectType, TaxonomyCategory] = {
    DefectType.RUNTIME_ERROR:    TaxonomyCategory.INITIALIZATION_ERROR,
    DefectType.LOGIC_ERROR:      TaxonomyCategory.LOGIC_FLAW,
    DefectType.RESOURCE_LEAK:    TaxonomyCategory.RESOURCE_MANAGEMENT,
    DefectType.SECURITY:         TaxonomyCategory.SECURITY_VULNERABILITY,
    DefectType.TYPE_ERROR:       TaxonomyCategory.TYPE_MISMATCH,
    DefectType.STYLE_VIOLATION:  TaxonomyCategory.CODE_STYLE,
}

# K1.4 — Mapping DefectType → Severity de base
TYPE_TO_SEVERITY: dict[DefectType, Severity] = {
    DefectType.SECURITY:         Severity.CRITICAL,
    DefectType.RUNTIME_ERROR:    Severity.HIGH,
    DefectType.RESOURCE_LEAK:    Severity.HIGH,
    DefectType.LOGIC_ERROR:      Severity.MEDIUM,
    DefectType.TYPE_ERROR:       Severity.MEDIUM,
    DefectType.STYLE_VIOLATION:  Severity.LOW,
}

# K1.4 — Priorité numérique (1=urgent, 10=faible) selon sévérité
SEVERITY_TO_PRIORITY: dict[Severity, int] = {
    Severity.CRITICAL: 1,
    Severity.HIGH:     3,
    Severity.MEDIUM:   5,
    Severity.LOW:      8,
}

# CWE par type de défaut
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

    Pipeline :
      1. Récupération du contexte RAG (K1.2)
      2. Appel LLM pour RCA approfondie (K1.2) avec failover Ollama
      3. Classification taxonomique (K1.3)
      4. Calcul de sévérité et priorité (K1.4)
      5. Retourne un DefectAnalysis Pydantic complet
    """

    def __init__(self, retriever: Optional[StaticRAGRetriever] = None):
        self.retriever = retriever or StaticRAGRetriever()
        self.use_cloud = bool(
            settings.OPENROUTER_API_KEY and settings.OPENROUTER_API_KEY.strip()
        )
        if self.use_cloud:
            self.api_url = f"{settings.OPENROUTER_BASE_URL}/chat/completions"
            self.model   = settings.OPENROUTER_MODEL
            self.api_key = settings.OPENROUTER_API_KEY
        else:
            self.api_url = f"{settings.OLLAMA_BASE_URL}/api/chat"
            self.model   = settings.OLLAMA_MODEL_LIGHT
            self.api_key = None

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def analyze(self, candidate: DefectCandidate) -> DefectAnalysis:
        """
        Analyse complète d'un DefectCandidate → DefectAnalysis.

        Args:
            candidate: Le candidat défaut issu du pipeline US03.

        Returns:
            DefectAnalysis: Analyse complète avec RCA, taxonomie et priorité.
        """
        # 1. Contexte RAG (K1.2)
        rag_docs = self.retriever.retrieve(
            query=f"{candidate.defect_type.value} {candidate.description} {candidate.code_snippet[:200]}",
            language=candidate.language,
            n_results=2,
        )
        rag_context = self.retriever.format_context_for_prompt(rag_docs)
        rag_used = len(rag_docs) > 0

        # 2. Appel LLM pour RCA (K1.2)
        llm_result = self._call_llm_for_rca(candidate, rag_context)

        # 3. Classification taxonomique (K1.3)
        taxonomy = TYPE_TO_TAXONOMY.get(candidate.defect_type, TaxonomyCategory.UNKNOWN)

        # 4. Sévérité et priorité (K1.4)
        severity = self._compute_severity(candidate)
        priority = self._compute_priority(candidate, severity)
        cwe_id   = TYPE_TO_CWE.get(candidate.defect_type)

        # 5. Construction du DefectAnalysis
        return DefectAnalysis(
            defect_id         = candidate.id,
            root_cause        = llm_result.get("root_cause", self._fallback_root_cause(candidate)),
            probable_cause    = llm_result.get("probable_cause", candidate.description),
            affected_function = llm_result.get("affected_function", self._extract_function(candidate)),
            impact            = llm_result.get("impact", self._fallback_impact(candidate)),
            taxonomy          = taxonomy,
            cwe_id            = cwe_id,
            severity          = severity,
            priority          = priority,
            confidence        = min(1.0, candidate.confidence + (0.05 if rag_used else 0.0)),
            suggested_fix     = llm_result.get("suggested_fix", self._fallback_fix(candidate)),
            fix_complexity    = llm_result.get("fix_complexity", "MEDIUM"),
            model_used        = self.model,
            rag_context_used  = rag_used,
        )

    def analyze_batch(
        self, candidates: list[DefectCandidate]
    ) -> list[DefectAnalysis]:
        """
        Analyse une liste de candidats triés par priorité décroissante.
        K1.4 : les CRITICAL/HIGH sont analysés en premier.
        """
        # Tri K1.4 : SECURITY > RUNTIME > RESOURCE > LOGIC > TYPE > STYLE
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
            key=lambda c: (priority_order.get(c.defect_type, 9), -c.confidence)
        )
        results = []
        for candidate in sorted_candidates:
            analysis = self.analyze(candidate)
            results.append(analysis)
        return results

    # ------------------------------------------------------------------
    # K1.2 — Appel LLM pour Root Cause Analysis
    # ------------------------------------------------------------------

    def _call_llm_for_rca(
        self, candidate: DefectCandidate, rag_context: str
    ) -> dict:
        """
        Appel LLM avec failover Cloud → Ollama pour la RCA.
        Retourne un dict JSON ou {} si LLM indisponible.
        """
        prompt = self._build_rca_prompt(candidate, rag_context)

        # Tentative Cloud
        if self.use_cloud:
            try:
                with httpx.Client(timeout=20.0) as client:
                    headers = {
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    }
                    payload = {
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": "Tu réponds uniquement en JSON strict sans markdown."},
                            {"role": "user",   "content": prompt},
                        ],
                        "temperature": 0.1,
                    }
                    res = client.post(self.api_url, headers=headers, json=payload)
                    if res.status_code == 200:
                        raw = res.json()["choices"][0]["message"]["content"]
                        return self._parse_llm_json(raw)
                    print(f"⚠️ Cloud non disponible ({res.status_code}). Bascule Ollama...")
            except Exception as e:
                print(f"⚠️ Échec Cloud ({e}). Bascule Ollama...")

        # Fallback Ollama
        try:
            with httpx.Client(timeout=60.0) as client:
                payload = {
                    "model":   settings.OLLAMA_MODEL_LIGHT,
                    "messages": [
                        {"role": "system", "content": "Tu réponds uniquement en JSON strict."},
                        {"role": "user",   "content": prompt},
                    ],
                    "stream":  False,
                    "options": {"temperature": 0.1},
                }
                res = client.post(
                    f"{settings.OLLAMA_BASE_URL}/api/chat", json=payload
                )
                if res.status_code == 200:
                    raw = res.json().get("message", {}).get("content", "")
                    print(f"🟢 [Secours] RCA générée par Ollama ({settings.OLLAMA_MODEL_LIGHT})")
                    return self._parse_llm_json(raw)
        except Exception:
            pass

        return {}

    def _build_rca_prompt(
        self, candidate: DefectCandidate, rag_context: str
    ) -> str:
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

Réponds UNIQUEMENT avec ce JSON (sans texte autour) :
{{
  "root_cause": "<cause technique précise en 1 phrase>",
  "probable_cause": "<hypothèse principale sur l'origine>",
  "affected_function": "<nom de la fonction/méthode impactée>",
  "impact": "<conséquence concrète : crash / faille / comportement erroné>",
  "suggested_fix": "<stratégie de correction précise>",
  "fix_complexity": "LOW" | "MEDIUM" | "HIGH"
}}"""

    # ------------------------------------------------------------------
    # K1.3 — Helpers de classification
    # ------------------------------------------------------------------

    def _extract_function(self, candidate: DefectCandidate) -> str:
        """Extrait le nom de la fonction depuis le snippet."""
        match = re.search(r"def\s+(\w+)\s*\(", candidate.code_snippet)
        if match:
            return match.group(1) + "()"
        return "Fonction inconnue"

    # ------------------------------------------------------------------
    # K1.4 — Calcul de sévérité et priorité
    # ------------------------------------------------------------------

    def _compute_severity(self, candidate: DefectCandidate) -> Severity:
        """
        Sévérité basée sur le type de défaut et la confiance.
        Si confiance >= 0.90 sur un défaut MEDIUM → promouvoir à HIGH.
        """
        base = TYPE_TO_SEVERITY.get(candidate.defect_type, Severity.LOW)
        # Promotion si très haute confiance
        if candidate.confidence >= 0.90 and base == Severity.MEDIUM:
            return Severity.HIGH
        return base

    def _compute_priority(
        self, candidate: DefectCandidate, severity: Severity
    ) -> int:
        """
        Priorité 1-10 : 1 = urgent, 10 = faible.
        Ajustement selon la confiance du candidat.
        """
        base_priority = SEVERITY_TO_PRIORITY.get(severity, 5)
        # Réduction de priorité si confiance faible (moins certain = moins urgent)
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

    def _parse_llm_json(self, raw: str) -> dict:
        """Extrait le premier objet JSON valide depuis la réponse LLM."""
        try:
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except Exception:
            pass
        return {}
