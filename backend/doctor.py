"""
backend/doctor.py — Diagnostic « tout est prêt ? » avant de lancer une analyse.

    python doctor.py

Vérifie, sans jamais afficher le contenu des clés : dépendances Python, fournisseurs LLM configurés,
Docker + image sandbox, Ruff, git, ports 8000/5173, dossier de résultats. Chaque échec indique le correctif.
"""

import importlib.util
import shutil
import socket
import subprocess
import sys
from pathlib import Path
import contextlib

for _stream in (sys.stdout, sys.stderr):   # console Windows cp1252 : évite UnicodeEncodeError
    with contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core.config import settings  # noqa: E402

OK, WARN, KO = "OK ", "!! ", "KO "


def port_free(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):   # Vite écoute parfois en IPv6 seulement
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(family) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return False
    return True


def run(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def check() -> list[tuple[str, str, str]]:
    """Retourne [(niveau, libellé, correctif)]."""
    out: list[tuple[str, str, str]] = []

    v = sys.version_info
    out.append((OK if v >= (3, 10) else KO, f"Python {v.major}.{v.minor}", "Installer Python 3.10 ou plus"))

    missing = [m for m in ("fastapi", "uvicorn", "pydantic", "chromadb", "httpx") if importlib.util.find_spec(m) is None]
    out.append((KO if missing else OK, "Dépendances Python" + (f" manquantes : {', '.join(missing)}" if missing else ""),
                "pip install -r requirements.txt (dans le venv)"))

    providers = [n for n in dir(settings) if n.endswith("API_KEY") and getattr(settings, n, "")]
    out.append((OK if providers else KO, f"Fournisseurs LLM configurés : {len(providers)}",
                "Renseigner au moins une clé gratuite dans backend/.env (GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY...)"))

    ruff = shutil.which("ruff") or (Path(sys.executable).parent / "ruff.exe").exists() or (Path(sys.executable).parent / "ruff").exists()
    out.append((OK if ruff else KO, "Ruff (analyse statique)", "pip install ruff"))
    out.append((OK if shutil.which("git") else KO, "git", "Installer git (clonage des dépôts)"))
    out.append((WARN if settings.SANDBOX_MODE.lower() == "local" else OK, f"Sandbox : {settings.SANDBOX_MODE}",
                "SANDBOX_MODE=local exécute le code analysé SANS isolation : réservé au développement (CdC §12)"))

    docker_ok = False
    if shutil.which("docker"):
        try:
            docker_ok = run(["docker", "info"], 20).returncode == 0
        except Exception:
            docker_ok = False
    out.append((OK if docker_ok else WARN, "Docker démarré",
                "Lancer Docker Desktop. Sans lui : détection seule, aucun patch ne sera PROUVÉ"))
    if docker_ok:
        try:
            img = run(["docker", "image", "inspect", "sandbox-python:latest"]).returncode == 0
        except Exception:
            img = False
        out.append((OK if img else KO, "Image sandbox-python:latest",
                    "docker build -t sandbox-python:latest docker/sandboxes (voir README)"))

    for port, name in ((8000, "API"), (5173, "interface web")):
        out.append((OK if port_free(port) else WARN, f"Port {port} ({name}) " + ("libre" if port_free(port) else "déjà utilisé"),
                    f"Une instance tourne peut-être déjà ; sinon libérer le port {port}"))

    if settings.JOBS_DIR:
        try:
            d = Path(settings.JOBS_DIR)
            d.mkdir(parents=True, exist_ok=True)
            (d / ".w").write_text("x")
            (d / ".w").unlink()
            out.append((OK, f"Résultats conservés dans {settings.JOBS_DIR}/", ""))
        except OSError as exc:
            out.append((WARN, f"Dossier de résultats non inscriptible ({exc})", "Les résultats seront perdus au redémarrage"))
    return out


def main() -> int:
    results = check()
    print("\nDiagnostic Multi-Agent Code Repair\n" + "-" * 40)
    for level, label, fix in results:
        print(f"[{level}] {label}")
        if level != OK and fix:
            print(f"       -> {fix}")
    bad = [r for r in results if r[0] == KO]
    print("-" * 40)
    print("Prêt." if not bad else f"{len(bad)} problème(s) bloquant(s) à corriger avant de lancer.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
