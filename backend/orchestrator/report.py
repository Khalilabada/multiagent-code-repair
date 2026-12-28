"""
backend/orchestrator/report.py
US08 (K4.4) — Restitution du PipelineReport : texte lisible (console / Markdown) et JSON.

Responsable : Khalil Ben Abada
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import DefectStatus, PipelineReport
from orchestrator.plan import action_plan

STATUS_LABEL = {
    DefectStatus.FIXED:      "CORRIGÉ (prouvé)",
    DefectStatus.AUDIT_ONLY: "À REVOIR (non prouvé)",
    DefectStatus.FAILED:     "ÉCHEC",
    DefectStatus.SKIPPED:    "NON TRAITÉ",
}


def render_markdown(report: PipelineReport, max_diff_lines: int = 20) -> str:
    """Rapport final lisible (Markdown, s'affiche aussi correctement en console)."""
    lines = [
        f"# Rapport de réparation — {report.repo_url}",
        "",
        f"- **Exécution** : {report.run_id} | statut **{report.status.value}** "
        f"(étape atteinte : {report.stage_reached.value})",
        f"- **Commit** : {report.commit_hash[:10] or 'N/A'} | langage : {report.language or 'N/A'}",
        f"- **Durée** : {report.duration_seconds:.0f} s "
        + ("(" + ", ".join(f"{k} {v:.0f}s" for k, v in report.stage_durations.items()) + ")"
           if report.stage_durations else ""),
        f"- **Bilan** : {report.message}",
        *[f"- {note}" for note in report.diagnostics],
    ]
    if report.python_info:
        lines.append(f"- **Sandbox** : {report.python_info}")
    if report.baseline_passed is not None:
        lines.append(f"- **Tests d'origine** : {report.baseline_passed} réussi(s), "
                     f"{report.baseline_failed} en échec")
        if getattr(report, "baseline_failures", None):
            lines.append("- **Tests déjà en échec avant toute modification** (à examiner en priorité) :")
            lines += [f"  - `{t}`" for t in report.baseline_failures]
    lines += [
        f"- **Défauts** : {report.defects_detected} détecté(s), {len(report.outcomes)} traité(s) — "
        f"corrigés {report.count(DefectStatus.FIXED)}, à revoir {report.count(DefectStatus.AUDIT_ONLY)}, "
        f"échecs {report.count(DefectStatus.FAILED)}, non traités {report.count(DefectStatus.SKIPPED)} "
        f"| {report.total_attempts} itération(s) au total (max {report.max_iterations} par défaut)",
    ]
    if plan := action_plan(report):
        lines += ["", "## Plan d'action"]
        for n, step in enumerate(plan, 1):
            lines += ["", f"{n}. **{step['title']}** : {step['why']}", *[f"   - {item}" for item in step["items"]]]
    u = getattr(report, "llm_usage", None) or {}
    if u.get("totals", {}).get("calls"):
        t = u["totals"]
        approx = " (tokens estimés)" if t.get("tokens_estimated") else ""
        lines += ["", "## Usage LLM", "",
                  f"- **{t['calls']} appel(s)** ({t['failed']} en échec), {t['tokens_in']} tokens en entrée, "
                  f"{t['tokens_out']} en sortie{approx}, {t['latency_s']} s cumulées",
                  "", "| Tâche | Appels | Tokens (in/out) | Latence |", "|---|---|---|---|"]
        for task, v in sorted(u.get("by_task", {}).items(), key=lambda kv: -kv[1]["latency_s"]):
            lines.append(f"| {task} | {v['calls']} | {v['tokens_in']}/{v['tokens_out']} | {v['latency_s']} s |")
        lines += ["", "| Modèle | Appels | Échecs | Latence |", "|---|---|---|---|"]
        for model, v in sorted(u.get("by_model", {}).items(), key=lambda kv: -kv[1]["calls"]):
            lines.append(f"| {model} | {v['calls']} | {v['failed']} | {v['latency_s']} s |")
    if report.errors:
        lines += ["", "## Incidents", *[f"- {e.splitlines()[0]}" for e in report.errors]]

    for o in report.outcomes:
        d = o.defect
        lines += [
            "",
            f"## {d.id} — {STATUS_LABEL[o.status]}",
            f"`{d.file_path}:{d.line_start}` | {d.defect_type.value}"
            + (f" | {d.linter_rule}" if d.linter_rule else "")
            + (f" | {o.analysis.cwe_id}" if o.analysis and o.analysis.cwe_id else ""),
            f"- Défaut : {d.description}",
        ]
        if o.analysis:
            lines.append(f"- Cause racine : {o.analysis.root_cause}")
        lines.append(f"- Résultat : {o.reason}")
        for a in o.attempts:
            lines.append(f"  - itération {a.iteration} ({a.duration_seconds:.0f}s"
                         + (f", {a.model_used}" if a.model_used else "") + f") : {a.outcome}")
        if o.experience_id:
            lines.append(f"- Mémorisé dans le RAG dynamique : {o.experience_id}")
        if o.final_patch and o.final_patch.unified_diff:
            diff = o.final_patch.unified_diff.splitlines()
            shown = diff[:max_diff_lines] + (["..."] if len(diff) > max_diff_lines else [])
            lines += ["", "```diff", *shown, "```"]
    return "\n".join(lines) + "\n"


def save_json(report: PipelineReport, path: str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
    return out
