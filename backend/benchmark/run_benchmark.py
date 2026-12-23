"""
backend/benchmark/run_benchmark.py
Exécute le pipeline réel (LLM + Docker) sur les cas du benchmark et calcule les métriques du CdC §15.

  cd backend
  python -m benchmark.run_benchmark                       # tous les cas
  python -m benchmark.run_benchmark --cases c01 c03       # une sélection
  python -m benchmark.run_benchmark --no-tdd              # ablation : sans « test d'abord »
  python -m benchmark.run_benchmark --rag none            # ablation : none | static | full (statique + dynamique)
  python -m benchmark.run_benchmark --single-agent        # comparaison : un seul appel IA, sans agents ni preuve
  python -m benchmark.run_benchmark --no-validate         # sans Docker (aucune preuve possible)

La mémoire dynamique part VIDE à chaque passage et vit dans un dossier temporaire : le benchmark ne lit ni
n'écrit jamais celle de l'application (sinon il y retrouverait les réponses de ses propres cas).
"""

import argparse
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmark.harness import aggregate, copy_repo, judge, load_cases
from core.config import settings

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def run_case(case, workdir: Path, args, memory=None) -> dict:
    from orchestrator.orchestrator import RepairOrchestrator
    from repair.patch_generator import PatchGenerator

    repo = copy_repo(case, workdir / "input")
    orch = RepairOrchestrator(
        max_defects=args.max_defects, max_iterations=args.iterations, validate=not args.no_validate,
        generator=PatchGenerator(memory=memory, use_dynamic_rag=memory is not None),
        pipeline_timeout=args.timeout, workspace_dir=str(workdir / "pipeline_ws"),
        symptom=case.oracle.read_text(encoding="utf-8") if args.symptom else "",
        on_event=(lambda stage, msg, pct: print(f"   [{pct:>3}%] {msg}")) if args.verbose else (lambda *a: None),
    )
    t0 = time.time()
    report = orch.run(str(repo))
    seconds = round(time.time() - t0, 1)
    row = judge(case, report.outcomes, workdir / "judge", detected=orch.detected, any_line=args.symptom)
    if report.status.value in ("REJECTED", "FAILED"):   # pas un « bug manqué » : le pipeline n'a pas tourné
        row["verdict"] = f"PIPELINE_{report.status.value}"
        row["reason"] = report.message
    row.update(case=case.id, seconds=seconds, pipeline_status=report.status.value,
               defects_detected=report.defects_detected, errors=report.errors,
               models=(report.llm_usage or {}).get("by_model"), notes=report.diagnostics)   # qui a répondu, et ce qui n'a pas été lu
    return row


SINGLE_PROMPT = """Tu es un expert Python. Trouve les vrais bugs de ce fichier et corrige-les (au plus {limit}, le plus sûr d'abord).
Réponds UNIQUEMENT avec ce JSON :
{{"defects": [{{"line": <numéro de ligne>, "type": "LOGIC_ERROR|RUNTIME_ERROR|TYPE_ERROR|SECURITY|...", "description": "...",
"search_block": "<lignes EXACTES à remplacer, sans numéro>", "replace_block": "<nouvelles lignes>"}}]}}

FICHIER {path} (numéros de ligne ajoutés) :
{code}"""


def run_single_agent(case, workdir: Path, args, router=None) -> dict:
    """Référence « agent unique » (CdC §17) : un appel, un fichier, aucune validation.
    Avantage laissé à l'agent unique : on lui donne le bon fichier, le pipeline doit le trouver."""
    from types import SimpleNamespace

    from core.schemas import DefectStatus, RepairPatch
    from llm.json_reply import parse_json_object
    from llm.llm_router import LLMRouter

    source = (case.repo / case.file).read_text(encoding="utf-8")
    code = "\n".join(f"{i}: {line}" for i, line in enumerate(source.splitlines(), 1))
    t0 = time.time()
    raw, model = (router or LLMRouter(task="patch")).chat(
        SINGLE_PROMPT.format(limit=args.max_defects, path=case.file, code=code))
    found = parse_json_object(raw).get("defects") if raw else None
    outcomes = []
    for i, d in enumerate([d for d in found or [] if isinstance(d, dict)][: args.max_defects], 1):
        try:
            line = max(1, int(d.get("line") or 1))
        except (TypeError, ValueError):
            continue
        defect = SimpleNamespace(id=f"DEF-{i:03d}", file_path=case.file, line_start=line,
                                 defect_type=SimpleNamespace(value=str(d.get("type"))))
        search = str(d.get("search_block") or "")
        patch = RepairPatch(defect_id=defect.id, file_path=case.file, search_block=search, line_start=line, line_end=line,
                            replace_block=str(d.get("replace_block") or ""), explanation="agent unique") if search else None
        outcomes.append(SimpleNamespace(defect=defect, final_patch=patch, reason=str(d.get("description") or ""),
                                        status=DefectStatus.AUDIT_ONLY))   # jamais « prouvé » : rien n'est exécuté
    seconds = round(time.time() - t0, 1)
    row = judge(case, outcomes, workdir / "judge")
    if found is None:   # quota ou réponse illisible : pas un bug manqué
        row["verdict"] = "NO_ANSWER"
    row.update(case=case.id, seconds=seconds, defects_detected=len(outcomes), model=model, errors=[])
    return row


def new_memory(directory: Path):
    """Mémoire dynamique vierge, isolée de celle de l'application."""
    from rag.dynamic_memory import DynamicRepairMemory
    return DynamicRepairMemory(persist_dir=str(directory))


def render_markdown(rows: list[dict], summary: dict, meta: dict) -> str:
    out = [f"# Benchmark — {meta['date']}", "",
           f"Configuration : agent={meta.get('agent', 'multi')}, TDD d'abord={meta['tdd_first']}, RAG={meta['rag']}, validation={meta['validate']}, "
           f"max_defects={meta['max_defects']}, itérations={meta['iterations']}", "",
           "| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |",
           "|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['case']} | **{r['verdict']}** | {r.get('status')} | {r.get('patch_correct')} | "
                   f"{r.get('extra_defects')} | {r['seconds']} s |")
    out += ["", "## Métriques", ""] + [f"- **{k}** : {v}" for k, v in summary.items()]
    out += ["", "_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._"]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*", help="préfixes d'identifiants (ex. c01 c03)")
    ap.add_argument("--max-defects", type=int, default=6)
    ap.add_argument("--iterations", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--no-tdd", action="store_true")
    ap.add_argument("--rag", choices=("none", "static", "full"), default="full",
                    help="ablation : aucun RAG, statique seul, statique + dynamique")
    ap.add_argument("--no-validate", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--label", default="")
    ap.add_argument("--repeat", type=int, default=1, help="nombre de passages complets (mesure de la variance)")
    ap.add_argument("--real", action="store_true", help="cas réels extraits de dépôts publics (cases_real/)")
    ap.add_argument("--symptom", action="store_true", help="départ par symptôme : le test de l'auteur est donné au système (mesure la réparation, pas la détection)")
    ap.add_argument("--single-agent", action="store_true", help="référence : un seul appel IA au lieu du pipeline")
    args = ap.parse_args()

    settings.TDD_FIRST = not args.no_tdd
    settings.RAG_ENABLED = args.rag != "none"
    settings.DYNAMIC_RAG_ENABLED = args.rag == "full"
    settings.DETECT_CACHE = False   # sinon le 2e passage relit les réponses du 1er : mesures non indépendantes
    cases = load_cases(args.cases, real=args.real)
    if not cases:
        print("Aucun cas trouvé.")
        return 2

    rows = []
    with tempfile.TemporaryDirectory(prefix="bench_", ignore_cleanup_errors=True) as tmp:   # ChromaDB garde son fichier ouvert (Windows)
        for run in range(1, max(1, args.repeat) + 1):
            memory = new_memory(Path(tmp) / f"memory_r{run}") if settings.DYNAMIC_RAG_ENABLED else None
            for case in cases:
                print(f"▶ [passage {run}] {case.id} : {case.description}")
                try:
                    work = Path(tmp) / f"{case.id}_r{run}"
                    row = run_single_agent(case, work, args) if args.single_agent else run_case(case, work, args, memory)
                except Exception as exc:   # un cas qui plante ne doit pas arrêter le benchmark
                    row = {"case": case.id, "verdict": "ERROR", "detected": False, "status": None,
                           "patch_correct": None, "seconds": 0, "error": f"{type(exc).__name__}: {exc}"}
                row["run"] = run
                rows.append(row)
                print(f"   → {row['verdict']} ({row.get('seconds')} s)")

    summary = aggregate(rows)
    if args.repeat > 1:
        import statistics
        per_run = [aggregate([r for r in rows if r["run"] == k])["proven_fix_rate"] for k in range(1, args.repeat + 1)]
        summary["runs"] = args.repeat
        summary["proven_fix_rate_per_run"] = per_run
        summary["proven_fix_rate_std"] = round(statistics.pstdev(per_run), 3)
    meta = {"date": datetime.now().strftime("%Y-%m-%d %H:%M"), "tdd_first": settings.TDD_FIRST, "rag": args.rag,
            "validate": not args.no_validate, "max_defects": args.max_defects, "iterations": args.iterations,
            "repeat": args.repeat, "agent": "unique" if args.single_agent else "multi, test fourni" if args.symptom else "multi"}
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S") + (f"_{args.label}" if args.label else "")
    (RESULTS_DIR / f"benchmark_{stamp}.json").write_text(
        json.dumps({"meta": meta, "summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    md = render_markdown(rows, summary, meta)
    (RESULTS_DIR / f"benchmark_{stamp}.md").write_text(md, encoding="utf-8")
    print("\n" + md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
