"""
backend/skills/catalog.py
T1.4 - Generation de la documentation du catalogue de skills depuis le code (jamais ecrite a la main :
elle ne peut donc pas diverger). Regeneration :  python -m skills.catalog
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skills import default_registry
from skills.base import SkillSpec

CATALOG_PATH = Path(__file__).resolve().parent / "CATALOG.md"


def _fields(schema: dict[str, Any]) -> list[tuple[str, str, bool, str]]:
    """(nom, type, requis, description) des champs de premier niveau d'un schema JSON."""
    required = set(schema.get("required", []))
    rows = []
    for name, prop in schema.get("properties", {}).items():
        if "$ref" in prop:
            typ = prop["$ref"].split("/")[-1]
        elif "anyOf" in prop:
            typ = " | ".join(p.get("type") or p.get("$ref", "?").split("/")[-1] for p in prop["anyOf"])
        elif prop.get("type") == "array":
            item = prop.get("items", {})
            typ = "list[" + (item.get("$ref", "").split("/")[-1] or item.get("type", "?")) + "]"
        else:
            typ = prop.get("type", "?")
        rows.append((name, typ, name in required, " ".join(prop.get("description", "").split())))
    return rows


def _table(schema: dict[str, Any]) -> str:
    lines = ["| Champ | Type | Requis | Description |", "|---|---|---|---|"]
    for name, typ, req, desc in _fields(schema):
        lines.append(f"| `{name}` | {typ} | {'oui' if req else 'non'} | {desc} |")
    return "\n".join(lines)


def render_markdown(specs: list[SkillSpec]) -> str:
    out = [
        "# Catalogue de skills",
        "",
        "Genere par `python -m skills.catalog` : ne pas editer a la main.",
        "",
        "Une skill est un outil d'agent derriere un contrat Pydantic. `run()` ne leve jamais : il retourne un "
        "`SkillResult` (`ok`, `output`, `error`, `error_kind`, `duration_s`).",
        "",
        "| Skill | Categorie | Responsable | Role |",
        "|---|---|---|---|",
    ]
    for s in specs:
        out.append(f"| [`{s.name}`](#{s.name}) | {s.category} | {s.owner} | {s.description} |")
    for s in specs:
        out += ["", f"## {s.name}", "", s.description, "", f"**Instructions** : {s.instructions}", "",
                "**Entree**", "", _table(s.input_schema), "", "**Sortie**", "", _table(s.output_schema)]
    out += [
        "",
        "## Utilisation",
        "",
        "```python",
        "from skills import default_registry",
        "",
        "reg = default_registry()",
        'res = reg.invoke("static_analysis", {"repo_path": "chemin/du/depot"})',
        "if res.ok:",
        '    print(res.output["count"])',
        "else:",
        "    print(res.error_kind, res.error)",
        "```",
        "",
        "`reg.tool_specs()` retourne les specifications (nom, description, schema JSON) a donner a un agent LLM.",
        "",
    ]
    return "\n".join(out)


def build() -> str:
    return render_markdown(default_registry().catalog())


if __name__ == "__main__":
    CATALOG_PATH.write_text(build(), encoding="utf-8", newline="\n")
    print(f"Catalogue ecrit : {CATALOG_PATH}")
