"""
backend/skills/mcp_server.py
Expose les skills comme outils MCP : un agent compatible MCP peut analyser un dépôt, chercher une
fiche ou lancer les tests en sandbox. Protocole : une requête JSON-RPC par ligne sur l'entrée standard.
Lancé par le client, d'après .mcp.json à la racine du projet.
"""

import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def handle(request: dict, registry) -> dict | None:
    """Réponse JSON-RPC, ou None pour une notification (sans id)."""
    if "id" not in request:
        return None
    method, params = request.get("method"), request.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                  "serverInfo": {"name": "code-repair-skills", "version": "1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": s["name"], "description": s["description"], "inputSchema": s["input_schema"]}
                            for s in registry.tool_specs()]}
    elif method == "tools/call":
        done = registry.invoke(params.get("name", ""), params.get("arguments") or {})
        text = json.dumps(done.output, ensure_ascii=False, default=str) if done.ok else str(done.error)
        result = {"content": [{"type": "text", "text": text}], "isError": not done.ok}
    else:
        return {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": f"Méthode inconnue : {method}"}}
    return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def main() -> None:
    # Les canaux du protocole sont mis à l'abri : nos print() et les programmes lancés (Ruff, Docker) les pollueraient
    requests = os.fdopen(os.dup(0), encoding="utf-8")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(2, 1)
    os.chdir(BACKEND)   # .env et workspace_temp sont relatifs à backend/
    from skills import default_registry
    registry = default_registry()
    for line in requests:
        try:
            request = json.loads(line)
        except ValueError:
            continue
        reply = handle(request, registry) if isinstance(request, dict) else None
        if reply is not None:
            replies.write(json.dumps(reply, ensure_ascii=False) + "\n")
            replies.flush()


if __name__ == "__main__":
    main()
