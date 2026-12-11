"""
backend/skills/base.py
T1.1 - Template d'une Skill.

Une skill encapsule UN outil d'agent derriere un contrat strict :
  - entree et sortie decrites par des modeles Pydantic ;
  - des instructions en langage naturel (quand et comment l'utiliser) ;
  - une execution qui ne leve jamais : elle retourne un SkillResult.
Le catalogue (registry.py) expose ces contrats sous forme de specifications d'outils
utilisables par un agent ou, plus tard, par un serveur MCP.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, Field, ValidationError

InT = TypeVar("InT", bound=BaseModel)
OutT = TypeVar("OutT", bound=BaseModel)


class SkillResult(BaseModel):
    """Resultat uniforme de l'execution d'une skill (jamais d'exception cote appelant)."""
    skill: str
    ok: bool
    output: Optional[dict[str, Any]] = Field(None, description="Sortie validee (dict JSON), si ok")
    error: Optional[str] = Field(None, description="Message d'erreur lisible, si echec")
    error_kind: Optional[str] = Field(None, description="invalid_input | execution_error | invalid_output")
    duration_s: float = 0.0


class SkillSpec(BaseModel):
    """Description d'une skill sous forme de specification d'outil (JSON schema)."""
    name: str
    owner: str
    category: str
    description: str
    instructions: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]


class Skill(ABC, Generic[InT, OutT]):
    """Classe de base : une sous-classe renseigne les attributs et implemente `execute`."""

    name: str = ""
    owner: str = ""         # Azza / Khalil / Commun
    category: str = ""      # detection | retrieval | analysis | repair | validation
    description: str = ""   # une phrase : ce que fait la skill
    instructions: str = ""  # quand l'utiliser, pre-conditions, limites
    input_model: type[BaseModel]
    output_model: type[BaseModel]

    @abstractmethod
    def execute(self, data: InT) -> OutT:
        """Logique metier. Peut lever une exception : `run` la convertit en SkillResult."""

    def run(self, payload: "InT | dict[str, Any]") -> SkillResult:
        """Valide l'entree, execute, valide la sortie, mesure la duree. Ne leve jamais."""
        start = time.perf_counter()

        def done(**kw) -> SkillResult:
            return SkillResult(skill=self.name, duration_s=round(time.perf_counter() - start, 3), **kw)

        try:
            data = payload if isinstance(payload, self.input_model) else self.input_model.model_validate(payload)
        except ValidationError as e:
            return done(ok=False, error_kind="invalid_input", error=_short_validation_error(e))
        try:
            result = self.execute(data)  # type: ignore[arg-type]
        except Exception as e:  # noqa: BLE001 - frontiere de skill : tout est converti
            return done(ok=False, error_kind="execution_error", error=f"{type(e).__name__}: {e}")
        try:
            out = result if isinstance(result, self.output_model) else self.output_model.model_validate(result)
        except ValidationError as e:
            return done(ok=False, error_kind="invalid_output", error=_short_validation_error(e))
        return done(ok=True, output=out.model_dump(mode="json"))

    def spec(self) -> SkillSpec:
        return SkillSpec(
            name=self.name,
            owner=self.owner,
            category=self.category,
            description=self.description,
            instructions=self.instructions,
            input_schema=self.input_model.model_json_schema(),
            output_schema=self.output_model.model_json_schema(),
        )


def _short_validation_error(e: ValidationError) -> str:
    parts = []
    for err in e.errors()[:5]:
        loc = ".".join(str(x) for x in err["loc"]) or "(racine)"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)
