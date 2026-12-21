"""
backend/llm/compare.py
T2.2 - Mesure et comparaison local vs cloud : temps, tokens, cout et taux de reussite sur un
jeu de taches fixe aux resultats verifiables automatiquement.

  - classification : le modele doit choisir la bonne categorie (comparaison exacte)
  - patch          : le modele corrige une fonction ; le code est EXECUTE contre des assertions

Usage :  python -m llm.compare --tiers local cloud --out comparaison.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

for _stream in (sys.stdout, sys.stderr):   # console Windows cp1252 : les emojis des journaux ne doivent pas planter
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from llm.llm_router import LLMRouter
from llm.usage import UsageTracker

CATEGORIES = ["NULL_DEREFERENCE", "SECURITY_VULNERABILITY", "RESOURCE_LEAK", "LOGIC_ERROR", "STYLE_VIOLATION"]


@dataclass
class BenchTask:
    id: str
    kind: str                  # classification | patch
    prompt: str
    expected: str = ""         # classification : categorie attendue
    check_code: str = ""       # patch : assertions executees apres le code genere


CLASSIFICATION_PROMPT = (
    "Classe ce defaut dans UNE categorie parmi " + ", ".join(CATEGORIES) + ".\n"
    'Reponds uniquement par un JSON {{"category": "..."}}.\n\nCode :\n{code}\n'
)
PATCH_PROMPT = (
    "Cette fonction Python est boguee. Corrige-la.\n"
    'Reponds uniquement par un JSON {{"code": "<definition complete de la fonction corrigee>"}}.\n\n'
    "Probleme : {problem}\n\nCode :\n{code}\n"
)

TASKS: list[BenchTask] = [
    BenchTask("cls-eval", "classification", CLASSIFICATION_PROMPT.format(code="def f(x):\n    return eval(x)"),
              expected="SECURITY_VULNERABILITY"),
    BenchTask("cls-open", "classification",
              CLASSIFICATION_PROMPT.format(code="def read(p):\n    f = open(p)\n    return f.read()"),
              expected="RESOURCE_LEAK"),
    BenchTask("cls-none", "classification",
              CLASSIFICATION_PROMPT.format(code="def name(u):\n    return u.get('profile').get('name')\n# u.get('profile') peut valoir None"),
              expected="NULL_DEREFERENCE"),
    BenchTask("cls-unused", "classification",
              CLASSIFICATION_PROMPT.format(code="import os\nimport sys\nprint('x')  # os et sys jamais utilises"),
              expected="STYLE_VIOLATION"),
    BenchTask("patch-avg", "patch",
              PATCH_PROMPT.format(problem="plante sur liste vide (division par zero) : doit retourner 0",
                                  code="def avg(l):\n    return sum(l) / len(l)"),
              check_code="assert avg([]) == 0\nassert avg([2, 4]) == 3"),
    BenchTask("patch-mutable", "patch",
              PATCH_PROMPT.format(problem="argument par defaut mutable : les appels partagent la meme liste",
                                  code="def add(x, acc=[]):\n    acc.append(x)\n    return acc"),
              check_code="assert add(1) == [1]\nassert add(2) == [2]\nassert add(3, [9]) == [9, 3]"),
    BenchTask("patch-offbyone", "patch",
              PATCH_PROMPT.format(problem="doit retourner les n premiers elements, or il en retourne n-1",
                                  code="def first(l, n):\n    return l[:n - 1]"),
              check_code="assert first([1,2,3,4], 2) == [1, 2]\nassert first([1], 1) == [1]"),
    BenchTask("patch-is", "patch",
              PATCH_PROMPT.format(problem="compare une chaine avec `is` au lieu de `==`",
                                  code="def is_admin(r):\n    return r is 'admin'"),
              check_code="assert is_admin('adm' + 'in') is True\nassert is_admin('user') is False"),
]


def _extract_json(raw: str) -> Optional[dict]:
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


def _run_code(code: str, checks: str, timeout: int = 10) -> bool:
    """Execute le code genere + les assertions dans un sous-processus isole et borne dans le temps."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "case.py"
        f.write_text(code + "\n\n" + checks + "\n", encoding="utf-8")
        try:
            r = subprocess.run([sys.executable, "-I", str(f)], capture_output=True, timeout=timeout, cwd=d)
            return r.returncode == 0
        except Exception:
            return False


def evaluate(task: BenchTask, raw: Optional[str]) -> bool:
    data = _extract_json(raw or "")
    if not isinstance(data, dict):
        return False
    if task.kind == "classification":
        return str(data.get("category", "")).strip().upper() == task.expected
    code = data.get("code")
    return isinstance(code, str) and bool(code.strip()) and _run_code(code, task.check_code)


def run_tier(tier: str, tasks: list[BenchTask], router_factory: Optional[Callable[..., LLMRouter]] = None) -> dict:
    """Execute toutes les taches sur un seul palier ('local' ou 'cloud') et agrege les mesures."""
    policy = "local_only" if tier == "local" else "cloud_only"
    tracker = UsageTracker()
    factory = router_factory or LLMRouter
    results = []
    start = time.perf_counter()
    for t in tasks:
        router = factory(task=t.kind if t.kind != "classification" else "classification", policy=policy,
                         tracker=tracker)
        t0 = time.perf_counter()
        raw, source = router.chat(prompt=t.prompt, temperature=0.0)
        results.append({"id": t.id, "kind": t.kind, "ok": evaluate(t, raw), "source": source,
                        "seconds": round(time.perf_counter() - t0, 2)})
    summary = tracker.summary(settings.CLOUD_PRICE_IN_PER_M, settings.CLOUD_PRICE_OUT_PER_M).get(tier, {})
    ref = tracker.summary(settings.REFERENCE_PRICE_IN_PER_M, settings.REFERENCE_PRICE_OUT_PER_M).get(tier, {})
    # pour le local, le cout "equivalent" est ce que couteraient les memes tokens chez un cloud payant
    tin, tout = summary.get("tokens_in", 0), summary.get("tokens_out", 0)
    equivalent = round((tin * settings.REFERENCE_PRICE_IN_PER_M + tout * settings.REFERENCE_PRICE_OUT_PER_M) / 1e6, 6)
    n_ok = sum(r["ok"] for r in results)
    return {
        "tier": tier,
        "tasks": len(tasks),
        "success": n_ok,
        "success_rate": round(n_ok / len(tasks), 3) if tasks else 0.0,
        "total_seconds": round(time.perf_counter() - start, 2),
        "avg_seconds": round((time.perf_counter() - start) / len(tasks), 2) if tasks else 0.0,
        "tokens_in": tin, "tokens_out": tout,
        "cost_paid_usd": summary.get("cost_usd", 0.0) if tier == "cloud" else 0.0,
        "cost_equivalent_usd": equivalent,
        "by_kind": {k: {"ok": sum(r["ok"] for r in results if r["kind"] == k),
                        "n": sum(1 for r in results if r["kind"] == k)} for k in {r["kind"] for r in results}},
        "details": results,
    }


def render_markdown(rows: list[dict]) -> str:
    out = [
        "# Comparaison local vs cloud",
        "",
        f"Jeu de {rows[0]['tasks'] if rows else 0} taches verifiables automatiquement "
        "(classification : categorie exacte ; patch : code execute contre des assertions).",
        f"Cout equivalent = tokens x prix de reference ({settings.REFERENCE_PRICE_IN_PER_M} $/M entree, "
        f"{settings.REFERENCE_PRICE_OUT_PER_M} $/M sortie) : ce que couterait le meme usage chez un cloud payant.",
        "",
        "| Palier | Reussite | Temps total (s) | Temps moyen (s) | Tokens in/out | Cout paye ($) | Cout equivalent ($) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        out.append(f"| {r['tier']} | {r['success']}/{r['tasks']} ({r['success_rate']:.0%}) | {r['total_seconds']} | "
                   f"{r['avg_seconds']} | {r['tokens_in']}/{r['tokens_out']} | {r['cost_paid_usd']} | "
                   f"{r['cost_equivalent_usd']} |")
    out += ["", "## Detail par tache", "", "| Tache | " + " | ".join(r["tier"] for r in rows) + " |",
            "|---|" + "---|" * len(rows)]
    for i, t in enumerate(rows[0]["details"] if rows else []):
        cells = [("OK" if r["details"][i]["ok"] else "ECHEC") + f" ({r['details'][i]['seconds']}s)" for r in rows]
        out.append(f"| {t['id']} | " + " | ".join(cells) + " |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Compare local (Ollama) et cloud sur un jeu de taches verifiables")
    ap.add_argument("--tiers", nargs="+", default=["local", "cloud"], choices=["local", "cloud"])
    ap.add_argument("--out", default=None, help="Ecrire le tableau Markdown dans ce fichier")
    ap.add_argument("--json", default=None, help="Ecrire les mesures brutes en JSON")
    args = ap.parse_args()
    rows = [run_tier(t, TASKS) for t in args.tiers]
    md = render_markdown(rows)
    print(md)
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
