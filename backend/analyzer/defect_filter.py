"""
backend/analyzer/defect_filter.py
Tâche A3.4 : Filtrage, déduplication et scoring des candidats défauts.
Responsable : Azza Jaziri & Khalil Ben Abada
"""

import re
import sys
from pathlib import Path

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
# Règles « hygiène » : réelles mais rarement un bug en pratique (S311 sur des données de simulation,
# S110 sur un nettoyage, assert dans les tests...). Elles passent après les vrais bugs, jamais avant.
# Avertissements de sécurité « à auditer » : aucun changement de code ne les fait disparaître, ou ils signalent
# un usage qu'un humain doit juger. Classe « audit » : après les vrais bugs, avant l'hygiène.
AUDIT_RULES = frozenset({"S603", "S606", "S607", "S404", "S104", "S105", "S106", "S107", "S108", "S311", "S301", "S324"})

HYGIENE_RULES = frozenset({
    "S110", "S112", "S311", "S101", "S105", "S106", "S107", "S108", "S104",
    # Avertissements « à auditer » : le message reste tant que l'API est utilisée, aucun changement de code ne le supprime
    *(AUDIT_RULES - {"S301", "S324"}),   # S301 (pickle) et S324 (hachage faible) restent des défauts plausibles
    "F403", "F405",   # import * : les vrais noms absents sont reclassés F821 par l'analyseur statique
    "E722", "B007", "B018", "F841", "E731", "B904", "PLR", "C4", "UP", "SIM", "RUF", "T20", "ERA",
})


# Règles dont le préfixe est « hygiène » mais qui signalent un vrai bug
REAL_BUG_RULES = frozenset({"SIM115", "RUF012", "RUF006", "RUF024", "SIM401"})


def is_hygiene(c) -> bool:
    """Vrai pour un défaut de style/hygiène, ou un signal de linter classé hygiène."""
    if c.defect_type == DefectType.STYLE_VIOLATION:
        return True
    rule = (c.linter_rule or "").upper()
    if not rule or c.detection_source == "llm" or rule in REAL_BUG_RULES:
        return False
    return rule in HYGIENE_RULES or any(rule.startswith(p) for p in ("PLR", "C4", "UP", "SIM", "RUF", "T20", "ERA"))


DEFAULT_CONFIDENCE_THRESHOLD: float = 0.55

# Nom non défini : Ruff F821/F822/F823 et mypy name-defined ; le nom est entre accents graves ou guillemets
_UNDEFINED_RULES = {"F821", "F822", "F823", "MYPY:NAME-DEFINED"}
_UNDEFINED_WORDS = re.compile(r"not defined|undefined|non d[ée]fini|not imported|non import[ée]|manque l'import|missing import",
                              re.IGNORECASE)
_UNDEFINED_NAME = re.compile(r"[`'\"]([A-Za-z_][A-Za-z0-9_.]*)[`'\"]")


def is_test_file(file_path: str) -> bool:
    """
    Vrai pour un fichier de tests (Python, JS, Java, Go). Les tests sont le juge de la
    validation (US06) : on ne les « répare » pas, et leurs assert ne sont pas des défauts.
    """
    parts = file_path.replace("\\", "/").lower().split("/")
    name = parts[-1]
    if any(d in ("tests", "test", "__tests__", "testing") for d in parts[:-1]):
        return True
    return (
        name.startswith("test_") or name.endswith(("_test.py", "_test.go", ".test.js", ".spec.js",
                                                    ".test.ts", ".spec.ts", "test.java"))
        or name == "conftest.py"
    )


def is_example_file(file_path: str) -> bool:
    """Exemples, démos, documentation et tutoriels : du code d'illustration, pas le produit.
    Cas réel (click) : 7 des 9 défauts traités venaient de examples/imagepipe, sans test ni preuve possible."""
    parts = file_path.replace("\\", "/").lower().split("/")
    return any(d in ("examples", "example", "docs", "doc", "docs_src", "tutorial", "tutorials", "demo", "demos")
               for d in parts[:-1])


class DefectFilter:
    """
    Filtre, déduplique et score la liste combinée de DefectCandidate
    provenant de l'analyseur statique (A3.2) et du LLM (A3.3).

    Algorithme :
      0. Exclusion       — fichiers de tests ignorés (ils jugent les patchs, on ne les modifie pas)
      1. Déduplication   — même fichier + même ligne + même type → fusion
      2. Hybridisation   — candidat présent dans les deux sources → DetectionSource.HYBRID + bonus confiance
      3. Filtrage        — confidence < threshold → rejeté
      4. Tri             — sévérité ASC, puis confidence DESC
      5. Renumérotation  — IDs canoniques DEF-001, DEF-002, …
    """

    def __init__(self, confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
                 include_tests: bool = False):
        self.confidence_threshold = confidence_threshold
        self.include_tests = include_tests

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def filter_and_score(
        self,
        candidates: list[DefectCandidate],
        static_candidates: list[DefectCandidate] | None = None,
        llm_candidates: list[DefectCandidate] | None = None,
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
        if not self.include_tests:
            all_candidates = [c for c in all_candidates if not is_test_file(c.file_path)]
        merged   = self._deduplicate_and_merge(all_candidates)
        merged   = self._merge_same_cause(merged)
        filtered = self._apply_threshold(merged)
        sorted_  = self._sort(filtered)
        numbered = self._renumber(sorted_)

        return numbered

    
    @staticmethod
    def _merge_same_cause(candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Un même nom non défini signalé à plusieurs lignes d'un fichier = UNE cause, UN correctif (l'import).
        Cas réel : `timedelta` non importé, signalé lignes 45 et 63 -> deux défauts, deux réparations pour un seul import.
        Le premier signalement est conservé ; les autres lignes sont citées dans sa description et sa preuve."""
        out: list[DefectCandidate] = []
        first_by_key: dict[tuple[str, str], int] = {}
        extra_lines: dict[int, list[int]] = {}
        for c in candidates:
            rule = (c.linter_rule or "").upper()
            name = _UNDEFINED_NAME.search(c.description or "")
            undefined = rule in _UNDEFINED_RULES or (not rule and _UNDEFINED_WORDS.search(c.description or ""))
            if undefined and name:
                key = (c.file_path.replace("\\", "/"), name.group(1))
                if key in first_by_key:
                    extra_lines.setdefault(first_by_key[key], []).append(c.line_start)
                    continue
                first_by_key[key] = len(out)
            out.append(c)
        for idx, lines in extra_lines.items():
            c = out[idx]
            others = ", ".join(str(n) for n in sorted(set(lines)))
            out[idx] = c.model_copy(update={
                "description": f"{c.description} (même cause aussi ligne(s) {others})",
                "evidence": f"{c.evidence} | même nom non défini aussi ligne(s) {others}",
            })
        return out

    def _deduplicate_and_merge(
        self, candidates: list[DefectCandidate]
    ) -> list[DefectCandidate]:
        """
        Deux candidats du même fichier désignent le même défaut si :
          - même ligne et même type (quelle que soit la source) ;
          - ou, dès qu'un LLM est impliqué : même ligne (le LLM et le linter peuvent
            classer différemment, ex. F632 RUNTIME vs LOGIC), ou ligne voisine (±1)
            avec le même type (le LLM se trompe parfois d'une ligne).
        Fusion :
          - source → HYBRID si linter + LLM, confidence → max + bonus 0.05 (plafonné à 1.0)
          - position, type, règle, description → préférence LINTER (plus précis)
        """
        def same_defect(a: DefectCandidate, b: DefectCandidate) -> bool:
            if a.file_path != b.file_path:
                return False
            # Un bug du LLM et un signal d'hygiène du linter (E501, SIM...) sur la même ligne sont deux défauts :
            # fusionnés, le bug prendrait le type STYLE du linter et sortirait de la file de réparation.
            if DetectionSource.LLM in (a.detection_source, b.detection_source) and is_hygiene(a) != is_hygiene(b):
                return False
            if a.line_start == b.line_start and a.defect_type == b.defect_type:
                return True
            llm_involved = DetectionSource.LLM in (a.detection_source, b.detection_source)
            if not llm_involved:
                return False
            return a.line_start == b.line_start or (
                abs(a.line_start - b.line_start) <= 1 and a.defect_type == b.defect_type
            )

        groups: list[list[DefectCandidate]] = []
        for c in candidates:
            target = next((g for g in groups if any(same_defect(c, m) for m in g)), None)
            if target is None:
                groups.append([c])
            else:
                target.append(c)

        merged: list[DefectCandidate] = []
        for group in groups:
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

            update = {
                "id":               best.id,
                "confidence":       new_confidence,
                "detection_source": new_source,
                "description":      primary.description,
                "evidence":         primary.evidence,
                "linter_rule":      primary.linter_rule,
            }
            if linter_candidate is not None:  # localisation et type exacts du linter
                update.update({
                    "line_start":   linter_candidate.line_start,
                    "line_end":     linter_candidate.line_end,
                    "defect_type":  linter_candidate.defect_type,
                    "code_snippet": linter_candidate.code_snippet,
                })
            fused = best.model_copy(update=update)
            merged.append(fused)

        return merged

    def _apply_threshold(
        self, candidates: list[DefectCandidate]
    ) -> list[DefectCandidate]:
        """Élimine les candidats sous le seuil de confiance."""
        return [c for c in candidates if c.confidence >= self.confidence_threshold]

    def _sort(self, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Tri : vrais bugs d'abord, hygiène ensuite ; puis sévérité ASC, puis confiance DESC.
        Un défaut trouvé par le LLM (raisonnement sur le code) passe avant un signal de linter seul
        à gravité égale : les linters sont déjà bruyants, le LLM voit ce qu'ils ne voient pas."""
        return sorted(
            candidates,
            key=lambda c: (
                1 if is_hygiene(c) else 0,
                SEVERITY_ORDER.get(c.defect_type, 99),
                0 if c.detection_source != "linter" else 1,
                -c.confidence,
            ),
        )

    def _renumber(self, candidates: list[DefectCandidate]) -> list[DefectCandidate]:
        """Attribue des IDs canoniques DEF-001, DEF-002, …"""
        result: list[DefectCandidate] = []
        for idx, c in enumerate(candidates, start=1):
            result.append(c.model_copy(update={"id": f"DEF-{idx:03d}"}))
        return result
