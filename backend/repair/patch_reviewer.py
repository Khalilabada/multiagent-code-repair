"""
backend/repair/patch_reviewer.py
Tâche K2.4 (US05) : Revue automatique du patch avant validation Docker.
Vérifie :
  1. Cohérence (syntaxe valide, bon défaut/fichier, pas de no-op)
  2. Portée minimale (pas de réécriture massive du fichier)
  3. Risque de régression (patterns dangereux, changement de signature, suppression)
Responsable : Khalil Ben Abada
"""

import re
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    PatchReview,
    PatchReviewStatus,
    RepairPatch,
)


DANGEROUS_PATTERNS: list[tuple[str, str]] = [
    (r"\bexcept\s*:", "Bloc 'except:' nu risquant de masquer des erreurs"),
    (r"\beval\s*\(", "Appel dangereux à eval() introduit dans le patch"),
    (r"\bexec\s*\(", "Appel dangereux à exec() introduit dans le patch"),
    (r"shell\s*=\s*True", "Exécution shell=True potentiellement vulnérable"),
    (r"DEBUG\s*=\s*True", "Activation de DEBUG=True détectée dans le correctif"),
]


def touches_defect_line(search_block: str, snippet: str, rule: str = "", description: str = "") -> bool:
    """
    Garde-fou déterministe contre le patch « décoratif » : un bloc fait UNIQUEMENT de lignes d'import, alors que la
    ligne signalée n'est pas un import, ne peut pas corriger le défaut (il laisse le code fautif intact).
    Sans extrait exploitable, on ne juge pas.
    """
    # Un nom non défini / non importé se corrige justement en ajoutant un import : ce patch est légitime
    if (rule or "").upper() in {"F821", "F822", "F823"} or re.search(
            r"undefined name|non défini|non importé|pas importé|not defined|not imported|NameError",
            description or "", re.IGNORECASE):
        return True
    first = next((ln.strip() for ln in (snippet or "").splitlines() if ln.strip()), "")
    lines = [ln.strip() for ln in search_block.splitlines() if ln.strip()]
    if not first or not lines:
        return True
    is_import = lambda ln: bool(re.match(r"(from\s+\S+\s+import\s|import\s)", ln))
    return is_import(first) or not all(is_import(ln) for ln in lines)


class PatchReviewer:
    """
    Auditeur automatique statique de RepairPatch (K2.4).
    Déterministe et rapide (ne consomme pas de quota LLM).
    """

    def __init__(self, max_changed_lines: int = 40):
        self.max_changed_lines = max_changed_lines

    def review(
        self,
        patch: RepairPatch,
        analysis: DefectAnalysis,
        candidate: Optional[DefectCandidate] = None,
    ) -> PatchReview:
        """Évalue un RepairPatch et retourne un PatchReview structuré."""
        issues: list[str] = []
        score = 1.0

        # --------------------------------------------------------------
        # 1. Cohérence technique
        # --------------------------------------------------------------
        is_coherent = True

        if not patch.is_syntax_valid:
            is_coherent = False
            issues.append("Syntaxe invalide après simulation du patch.")
            score -= 0.50

        if not patch.search_block.strip() or not patch.replace_block.strip():
            is_coherent = False
            issues.append("Bloc search ou replace vide.")
            score -= 0.50

        if patch.search_block.strip() == patch.replace_block.strip():
            is_coherent = False
            issues.append("Patch identique (aucune modification réelle).")
            score -= 0.50

        if patch.defect_id != analysis.defect_id:
            is_coherent = False
            issues.append(
                f"Incohérence defect_id : patch={patch.defect_id}, analysis={analysis.defect_id}"
            )
            score -= 0.30

        if candidate and patch.file_path != candidate.file_path:
            is_coherent = False
            issues.append(
                f"Fichier ciblé différent : patch={patch.file_path}, candidate={candidate.file_path}"
            )
            score -= 0.30

        if candidate is not None and not touches_defect_line(patch.search_block, candidate.code_snippet,
                                                         candidate.linter_rule, candidate.description):
            is_coherent = False
            issues.append("Le patch ne modifie pas la ligne signalée (il touche un autre endroit du fichier) : "
                          "le défaut resterait présent.")
            score -= 0.40

        for problem in patch.static_issues:          # garde-fous déterministes (patch_guards)
            is_coherent = False
            issues.append(problem)
            score -= 0.40

        # --------------------------------------------------------------
        # 2. Portée minimale
        # --------------------------------------------------------------
        search_lines = patch.search_block.splitlines()
        replace_lines = patch.replace_block.splitlines()
        delta_lines = abs(len(replace_lines) - len(search_lines))
        total_touched = max(len(search_lines), len(replace_lines))

        is_minimal_scope = True
        if total_touched > self.max_changed_lines or delta_lines > self.max_changed_lines:
            is_minimal_scope = False
            issues.append(
                f"Portée trop large ({total_touched} lignes touchées, max={self.max_changed_lines})."
            )
            score -= 0.25

        # Suppression suspecte de code (>70% supprimé sur un bloc de plus de 5 lignes)
        if len(search_lines) > 5 and len(replace_lines) < len(search_lines) * 0.3:
            is_minimal_scope = False
            issues.append("Suppression massive de code détectée dans replace_block.")
            score -= 0.30

        # --------------------------------------------------------------
        # 3. Risque de régression
        # --------------------------------------------------------------
        regression_risk = "LOW"

        # Vérifier si des patterns dangereux sont NOUVELLEMENT introduits
        for regex, msg in DANGEROUS_PATTERNS:
            in_replace = bool(re.search(regex, patch.replace_block))
            in_search = bool(re.search(regex, patch.search_block))
            if in_replace and not in_search:
                issues.append(msg)
                regression_risk = "HIGH"
                score -= 0.35

        # Vérifier modification accidentelle de signature Python (def ...)
        search_defs = re.findall(r"^\s*def\s+(\w+)\s*\([^)]*\)", patch.search_block, re.MULTILINE)
        replace_defs = re.findall(r"^\s*def\s+(\w+)\s*\([^)]*\)", patch.replace_block, re.MULTILINE)
        if search_defs and search_defs != replace_defs:
            issues.append(f"Signature de fonction modifiée ({search_defs} -> {replace_defs}).")
            if regression_risk == "LOW":
                regression_risk = "MEDIUM"
            score -= 0.20

        if not patch.repro_test_code.strip():
            issues.append("Aucun test unitaire de reproduction (TDD) fourni.")
            score -= 0.10

        # --------------------------------------------------------------
        # 4. Verdict final
        # --------------------------------------------------------------
        score = round(max(0.0, min(1.0, score)), 2)

        if not is_coherent or regression_risk == "HIGH" or score < 0.50:
            status = PatchReviewStatus.REJECTED
        elif not is_minimal_scope or regression_risk == "MEDIUM" or score < 0.75:
            status = PatchReviewStatus.NEEDS_REVISION
        else:
            status = PatchReviewStatus.APPROVED

        summary = (
            f"Revue {status.value} (score={score:.2f}, risque={regression_risk}) — "
            f"{len(issues)} remarque(s)."
        )

        return PatchReview(
            patch_id=patch.patch_id,
            defect_id=patch.defect_id,
            status=status,
            is_coherent=is_coherent,
            is_minimal_scope=is_minimal_scope,
            regression_risk=regression_risk,
            issues_found=issues,
            review_score=score,
            summary=summary,
        )