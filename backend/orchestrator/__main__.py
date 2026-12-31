"""
Point d'entrée en ligne de commande de l'orchestrateur (US08).

  cd backend
  python -m orchestrator --url https://github.com/<user>/<repo>.git
  python -m orchestrator --url <URL> --max-defects 5 --report rapport.md --json rapport.json
  python -m orchestrator --url <URL> --no-validate        # sans Docker (patchs non prouvés)
"""

import argparse
import sys
from pathlib import Path
import contextlib

for _stream in (sys.stdout, sys.stderr):   # console Windows cp1252 : jamais d'UnicodeEncodeError
    with contextlib.suppress(AttributeError, ValueError):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import PipelineStatus  # noqa: E402
from orchestrator.orchestrator import RepairOrchestrator  # noqa: E402
from orchestrator.report import render_markdown, save_json  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Orchestrateur multi-agent : détection -> réparation -> validation")
    parser.add_argument("--url", required=True, help="URL GitHub (ou chemin local) du dépôt à réparer")
    parser.add_argument("--symptom", default=None, help="Fichier contenant un test qui échoue ou un message d'erreur : seul ce défaut est cherché")
    parser.add_argument("--modernize", action="store_true", help="Moderniser le code ancien (règles Ruff, sans IA) au lieu de chercher des bugs")
    parser.add_argument("--failing-tests", action="store_true", help="Réparer d'abord les tests du dépôt déjà en échec ; sans test à réparer, recherche habituelle")
    parser.add_argument("--max-defects", type=int, default=None, help="Défauts traités (défaut : MAX_DEFECTS, 0 = tous)")
    parser.add_argument("--max-iterations", type=int, default=None, help="Itérations par défaut (défaut : 3)")
    parser.add_argument("--max-llm-files", type=int, default=None, help="Fichiers envoyés au LLM (0 = tous)")
    parser.add_argument("--timeout", type=int, default=None, help="Budget global en secondes (défaut : PIPELINE_TIMEOUT)")
    parser.add_argument("--no-validate", action="store_true", help="Ne pas valider en sandbox Docker")
    parser.add_argument("--report", default=None, help="Écrire le rapport Markdown dans ce fichier")
    parser.add_argument("--json", default=None, help="Écrire le rapport JSON dans ce fichier")
    args = parser.parse_args()

    orchestrator = RepairOrchestrator(
        validate=not args.no_validate,
        max_iterations=args.max_iterations,
        max_defects=args.max_defects,
        max_llm_files=args.max_llm_files,
        pipeline_timeout=args.timeout,
        symptom=Path(args.symptom).read_text(encoding="utf-8") if args.symptom else "",
        modernize=args.modernize,
        failing_tests=args.failing_tests,
    )
    report = orchestrator.run(args.url)

    text = render_markdown(report)
    print("\n" + text)
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
        print(f"Rapport Markdown : {args.report}")
    if args.json:
        print(f"Rapport JSON     : {save_json(report, args.json)}")
    return 0 if report.status in (PipelineStatus.COMPLETED, PipelineStatus.PARTIAL) else 1


if __name__ == "__main__":
    sys.exit(main())
