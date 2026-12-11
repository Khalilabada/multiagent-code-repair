"""
backend/skills/registry.py
Catalogue des skills : decouverte, invocation par nom, specifications d'outils.
"""

from __future__ import annotations

from typing import Any

from skills.base import Skill, SkillResult, SkillSpec


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, Skill] = {}

    def register(self, skill: Skill) -> Skill:
        if not skill.name:
            raise ValueError("Une skill doit avoir un nom")
        if skill.name in self._skills:
            raise ValueError(f"Skill deja enregistree : {skill.name}")
        self._skills[skill.name] = skill
        return skill

    def get(self, name: str) -> Skill:
        try:
            return self._skills[name]
        except KeyError:
            raise KeyError(f"Skill inconnue : {name} (disponibles : {', '.join(self.names())})") from None

    def names(self) -> list[str]:
        return list(self._skills)

    def invoke(self, name: str, payload: "dict[str, Any] | Any") -> SkillResult:
        """Execute une skill par nom. Une skill inconnue donne un SkillResult en echec."""
        if name not in self._skills:
            return SkillResult(skill=name, ok=False, error_kind="unknown_skill",
                               error=f"Skill inconnue : {name}")
        return self._skills[name].run(payload)

    def catalog(self) -> list[SkillSpec]:
        return [s.spec() for s in self._skills.values()]

    def tool_specs(self) -> list[dict[str, Any]]:
        """Format 'outil' generique (nom, description, schema JSON) pour un agent LLM / MCP."""
        return [
            {
                "name": s.name,
                "description": f"{s.description} {s.instructions}".strip(),
                "input_schema": s.input_schema,
            }
            for s in self.catalog()
        ]
