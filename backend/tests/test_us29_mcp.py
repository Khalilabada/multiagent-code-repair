"""US29 : les skills sont utilisables par un agent via MCP (vrai processus, vrai protocole)."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_un_agent_liste_et_appelle_les_skills(tmp_path):
    (tmp_path / "m.py").write_text("print(inconnu)\n", encoding="utf-8")
    calls = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "static_analysis", "arguments": {"repo_path": str(tmp_path)}}},
        {"id": 4, "method": "tools/call", "params": {"name": "absente"}},
        {"id": 5, "method": "autre"},
    ]
    script = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["code-repair-skills"]["args"]
    out = subprocess.run([sys.executable, *script], cwd=ROOT, capture_output=True, timeout=90,
                         input="".join(json.dumps({"jsonrpc": "2.0", **c}) + "\n" for c in calls).encode())
    replies = [json.loads(line) for line in out.stdout.decode("utf-8").splitlines()]   # rien d'autre que du JSON
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5]
    assert len(replies[1]["result"]["tools"]) == 6 and all(t["inputSchema"]["type"] == "object" for t in replies[1]["result"]["tools"])
    assert not replies[2]["result"]["isError"] and "F821" in replies[2]["result"]["content"][0]["text"]
    assert replies[3]["result"]["isError"] and replies[4]["error"]["code"] == -32601
