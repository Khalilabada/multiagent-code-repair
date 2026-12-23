"""
Catalogue de skills (US09) : outils d'agents encapsules derriere des contrats Pydantic.

    from skills import default_registry
    reg = default_registry()
    reg.invoke("static_analysis", {"repo_path": "..."})
"""

from skills.base import Skill, SkillResult, SkillSpec
from skills.registry import SkillRegistry


def default_registry() -> SkillRegistry:
    """Catalogue complet des skills du projet (composants metier construits a la demande)."""
    from skills.detection_skills import KnowledgeSearchSkill, PreflightSkill, StaticAnalysisSkill
    from skills.repair_skills import ApplyPatchSkill, ProveFixSkill, RootCauseSkill, RunTestsSkill

    reg = SkillRegistry()
    for skill in (
        PreflightSkill(), StaticAnalysisSkill(), KnowledgeSearchSkill(),
        RootCauseSkill(), ApplyPatchSkill(), RunTestsSkill(), ProveFixSkill(),
    ):
        reg.register(skill)
    return reg


__all__ = ["Skill", "SkillResult", "SkillSpec", "SkillRegistry", "default_registry"]
