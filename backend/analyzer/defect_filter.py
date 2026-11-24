"""
backend/analyzer/defect_filter.py
Tâche A3.4 : Filtrage, déduplication et scoring des candidats défauts.
Responsable : Azza Jaziri & Khalil Ben Abada
"""

import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import DefectCandidate, DefectType, DetectionSource

# Priorité de sévérité pour le tri final
SEVERITY_ORDER: dict[DefectType, int] = {
    DefectType.SECURITY:         0,
    DefectType.RUNTIME_ERROR:    1,
    DefectType.RESOURCE_LEAK:    2,
    DefectType.LOGIC_ERROR:      3,
    DefectType.TYPE_ERROR:       4,
    DefectType.STYLE_VIOLATION:  5,
}

# Seuil minimal de confiance pour qu'un candidat soit conservé
DEFAULT_CONFIDENCE_THRESHOLD: float = 0.55


class DefectFilter:
    """
    Filtre, déduplique et score la liste combinée de DefectCandidate
    provenant de l'analyseur statique (A3.2) et du LLM (A3.3).

    Algorithme :
      1. Déduplication   — même fichier + même ligne + même type → fusion
      2. Hybridisation   — candidat présent dans les deux sources → DetectionSource.HYBRID + bonus confiance
      3. Filtrage        — confidence < threshold → rejeté
      4. Tri             — sévérité ASC, puis confidence DESC
      5. Renumérotation  — IDs canoniques DEF-001, DEF-002, …
    """

    def __init__(self, confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD):
        self.confidence_threshold = confidence_threshold

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def filter_and_score(
        self,
        candidates: list[DefectCandidate],
        static_candidates: Optional[list[DefectCandidate]] = None,
        llm_candidates: Optional[list[DefectCandidate]] = None,
    ) -> list[DefectCandidate]:
        """
        Filtre et score une liste unifiée (ou deux listes séparées).

        Params
        ------
        candidates        : liste déjà fusionnée (utilisée si les deux autres sont None)
        static_candidates : candidats issus de l'analyseur statique (A3.2)
        llm_candidates    : candidats issus du LLM (A3.3)
        """
        # Fusion en entrée unique si nécessaire
        if static_candidates is not None or llm_candidates is not None:
            all_candidates = list(static_candidates or []) + list(llm_candidates or [])
        else:
            all_candidates = list(candidates)

        # Pipeline de traitement
        merged   = self._deduplicate_and_merge(all_candidates)
        filtered = self._apply_threshold(merged)
        sorted_  = self._sort(filtered)
        numbered = self._renumber(sorted_)

        return numbered

    # ------------------------------------------------------------------
    # Étapes internes
    # ------------------------------------------------------------------

    def _deduplicate_and_merge(
        self, candidates: list[DefectCandidate]
    ) -> list[DefectCandidate]:
        """
        Clé de déduplication : (file_path, line_start, defect_type).
        Si deux candidats partagent la même clé, ils sont fusionnés :
          - source → HYBRID
          - confidence → max + bonus 0.05 (plafonné à 1.0)
          - description, evidence → préférence LINTER > LLM pour la lisibilité
        """
        buckets: dict[tuple, list[DefectCandidate]] = {}
        for c in candidates:
            key = (c.file_path, c.line_start, c.defect_type)
            buckets.setdefault(key, []).append(c)

        merged: list[DefectCandidate] = []
        for key, group in buckets.items():
            if len(group) == 1:
                merged.append(group[0])
                continue

            # Plusieurs candidats pour la même position : fusion
            sources = {c.detection_source for c in group}
            is_hybrid = len(sources) > 1

            # Meilleur candidat = confiance max
            best = max(group, key=lambda c: c.confidence)

            # Candidat linter préféré pour description/evidence (si disponible)
            linter_candidate = next(
                (c for c in group if c.detection_source == DetectionSource.LINTER),
                None
            )
            primary = linter_candidate or best

            confidence_boost = 0.05 if is_hybrid else 0.0
            new_confidence   = min(1.0, best.confidence + confidence_boost)
            new_source       = DetectionSource.HYBRID if is_hybrid else best.detection_source

            fused = best.model_copy(update={
                "id":               best.id,
                "confidence":       new_confidence,
                "detection_source": new_source,
                "description":      primary.description,
                "evidence":         primary.evidence,
                "linter_rule":      primary.linter_rule,
            })
            merged.append(fused)

        return merged

    def _apply_threshold(
        self, candidates: list[DefectCandidate]
    ) -> list[DefectCandidate]:
        """Élimine les candidats sous le seuil de confiance."""
        return [c for c in candidates if c.confidence >= self.confidence_threshold]

    def _sort(self, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Tri : sévérité ASC (SECURITY first), puis confidence DESC."""
        return sorted(
            candidates,
            key=lambda c: (
                SEVERITY_ORDER.get(c.defect_type, 99),
                -c.confidence,
            ),
        )

    def _renumber(self, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Attribue des IDs canoniques DEF-001, DEF-002, …"""
        result: list[DefectCandidate] = []
        for idx, c in enumerate(candidates, start=1):
            result.append(c.model_copy(update={"id": f"DEF-{idx:03d}"}))
        return result
