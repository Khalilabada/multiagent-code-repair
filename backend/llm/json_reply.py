"""
backend/llm/json_reply.py
Lecture tolérante du JSON renvoyé par un LLM, partagée par tous les agents (analyse, patch, tri).
"""

import json
import re

# Saut de ligne brut dans une chaîne : interdit en JSON strict, fréquent quand un LLM recopie du code
_DECODER = json.JSONDecoder(strict=False)
_ESCAPE = re.compile(r'\\(["\\/bfnrt]|u[0-9a-fA-F]{4})?')


def parse_json_object(raw: str | None) -> dict:
    """Premier objet JSON non vide de la réponse, quel que soit le texte autour ; {} si aucun n'est lisible."""
    raw = raw or ""
    # 2e lecture seulement si la 1re échoue : `\d` (expression régulière recopiée) devient `\\d`
    for text in (raw, _ESCAPE.sub(lambda m: m.group(0) if m.group(1) else r"\\", raw)):
        for m in re.finditer(r"\{", text):
            try:
                value, _ = _DECODER.raw_decode(text, m.start())
            except ValueError:
                continue
            if value:
                return value
    return {}
