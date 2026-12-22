
import os
import shutil
import re
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import TestRunResult
from validation.python_env import SUPPORTED_VERSIONS, pick_python_version
import contextlib

_JUNIT_MAX_BYTES = 20 * 1024 * 1024   # un rapport JUnit légitime reste très en dessous

SANDBOX_IMAGE = "sandbox-python:latest"
OUTPUT_TAIL_CHARS = 4000

# Fichiers de dépendances reconnus (installés dans cet ordre s'ils existent)
REQUIREMENT_FILES = [
    "requirements.txt",
    "requirements-dev.txt",
    "requirements_dev.txt",
    "requirements-test.txt",
    "requirements_test.txt",
    "test-requirements.txt",
]


def _partial_output(exc: subprocess.TimeoutExpired) -> str:
    """Sortie déjà lue avant l'interruption : des octets sous Linux, même avec text=True."""
    out = exc.stdout or ""
    return out.decode("utf-8", errors="replace") if isinstance(out, bytes) else out


class SandboxUnavailableError(RuntimeError):
    """Docker n'est pas disponible alors que le mode docker est exigé."""


class InstallResult(BaseModel):
    """Résultat de l'installation des dépendances du dépôt dans la sandbox."""
    success  : bool
    deps_dir : str | None = None
    message  : str
    output   : str = ""


class SandboxRunner:
    """
    Exécute pytest sur un workspace isolé.

    mode="docker" (défaut, conforme au CdC) : conteneur sans réseau.
    mode="local"  : interpréteur courant, sans isolation — réservé au développement.
    """

    def __init__(
        self,
        mode: str | None = None,
        image: str = SANDBOX_IMAGE,
        test_timeout: int | None = None,
        suite_timeout: int | None = None,
        install_timeout: int | None = None,
    ):
        self.mode = (mode or settings.SANDBOX_MODE).lower()
        if self.mode not in ("docker", "local"):
            raise ValueError(f"Mode sandbox inconnu : {self.mode}")
        self.image = image
        self.test_timeout = test_timeout or settings.TEST_TIMEOUT
        self.suite_timeout = suite_timeout or settings.SUITE_TIMEOUT
        self.install_timeout = install_timeout or settings.INSTALL_TIMEOUT
        self._image_ok: dict[str, bool] = {}

    # ------------------------------------------------------------------
    # Disponibilité
    # ------------------------------------------------------------------

    def is_docker_available(self) -> bool:
        """Vrai si le démon Docker répond et que l'image sandbox courante existe."""
        if self.image not in self._image_ok:
            try:
                info = subprocess.run(
                    ["docker", "image", "inspect", self.image],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                )
                self._image_ok[self.image] = info.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                self._image_ok[self.image] = False
        return self._image_ok[self.image]

    def available_python_versions(self) -> list[str]:
        """Versions de Python pour lesquelles une image sandbox-python:<version> existe."""
        if self.mode != "docker":
            return []
        repo = self.image.split(":")[0]
        try:
            res = subprocess.run(
                ["docker", "images", repo, "--format", "{{.Tag}}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        return sorted({t.strip() for t in res.stdout.splitlines() if t.strip() in SUPPORTED_VERSIONS})

    def select_image_for(self, workspace: str) -> str:
        """
        Choisit l'image sandbox selon la version de Python exigée par le dépôt.
        Retourne une explication lisible (affichée dans la baseline).
        """
        if self.mode != "docker":
            return f"Mode local : Python {sys.version.split()[0]} de l'environnement courant."
        available = self.available_python_versions()
        if not available:
            return f"Images versionnées absentes : utilisation de {self.image}."
        version, explanation = pick_python_version(Path(workspace), available)
        self.image = f"{self.image.split(':')[0]}:{version}"
        return explanation

    def ensure_ready(self) -> None:
        if self.mode == "docker" and not self.is_docker_available():
            raise SandboxUnavailableError(
                f"Docker ou l'image '{self.image}' est indisponible (Docker Desktop est-il démarré ?). "
                "Construisez l'image avec :\n"
                "  docker build -f docker/sandboxes/Dockerfile.python --build-arg PYTHON_VERSION=3.11 "
                "-t sandbox-python:3.11 -t sandbox-python:latest docker/sandboxes"
            )

    # ------------------------------------------------------------------
    # Installation des dépendances (une fois par dépôt)
    # ------------------------------------------------------------------

    def prepare_dependencies(self, workspace: str, deps_dir: str, timeout: int | None = None) -> InstallResult:
        """
        Installe les dépendances du dépôt dans `deps_dir` (pip --target).
        Seule étape exécutée AVEC réseau ; les tests tournent ensuite sans réseau.
        """
        ws = Path(workspace).resolve()
        deps = Path(deps_dir).resolve()
        deps.mkdir(parents=True, exist_ok=True)

        steps = self._install_steps(ws)
        if not steps:
            return InstallResult(success=True, deps_dir=str(deps),
                                 message="Aucun fichier de dépendances : rien à installer.")

        if self.mode == "local":
            # En local on réutilise l'environnement courant (pas d'installation)
            return InstallResult(success=True, deps_dir=str(deps),
                                 message="Mode local : dépendances supposées présentes dans l'environnement.")

        self.ensure_ready()
        # Cache pip dans /deps : un seul paquet non compilable faisait tout retélécharger 4 fois, et une installation
        # interrompue repartait de zéro. Propre à CE dépôt : un dépôt ne peut pas piéger les paquets d'un autre.
        prepare = ("find /deps -mindepth 1 -maxdepth 1 ! -name .pip-cache -exec rm -rf {} + ; "
                   "unset PIP_NO_CACHE_DIR ; export PIP_CACHE_DIR=/deps/.pip-cache")
        script = f"{prepare} ; " + " ; ".join(steps) + " ; [ $FAIL -ne 0 ] || rm -rf /deps/.pip-cache ; exit $FAIL"
        name = f"mcr-install-{uuid.uuid4().hex[:8]}"
        cmd = [
            "docker", "run", "--rm", "--name", name,
            "--memory", "2g", "--cpus", settings.SANDBOX_CPUS, "--pids-limit", "512",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            *self._host_user(),
            "--mount", f"type=bind,source={ws},target=/sandbox",
            "--mount", f"type=bind,source={deps},target=/deps",
            "-e", "PIP_DISABLE_PIP_VERSION_CHECK=1",
            "-w", "/sandbox",
            self.image, "sh", "-c", f"FAIL=0 ; {script}",
        ]
        start = time.time()
        install_timeout = timeout or self.install_timeout
        try:
            res = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", timeout=install_timeout,
            )
        except subprocess.TimeoutExpired:
            self._kill(name)
            return InstallResult(
                success=False, deps_dir=str(deps),
                message=(f"Installation interrompue après {install_timeout}s (INSTALL_TIMEOUT) : connexion lente ou "
                         "dépendances volumineuses. Les paquets déjà téléchargés sont gardés : relancez l'analyse"),
            )
        ok = res.returncode == 0
        return InstallResult(
            success=ok,
            deps_dir=str(deps),
            message=(f"Dépendances installées en {time.time() - start:.0f}s." if ok
                     else self._explain_install_failure(res.stdout)),
            output=res.stdout[-OUTPUT_TAIL_CHARS:],
        )

    @staticmethod
    def _explain_install_failure(output: str) -> str:
        """Résume la cause d'échec pip la plus utile pour l'utilisateur."""
        for line in output.splitlines():
            if "requires a different Python" in line:
                return ("Installation impossible : le dépôt exige une autre version de Python que la "
                        f"sandbox ({line.split('requires a different Python:')[-1].strip()}).")
        errors = [l.strip() for l in output.splitlines() if l.strip().startswith("ERROR:")]
        if errors:
            return f"Installation partielle : {errors[-1][:200]}"
        return "Installation partielle : certaines dépendances ont échoué."

    def _install_steps(self, ws: Path) -> list[str]:
        steps = []
        for req in REQUIREMENT_FILES:
            if (ws / req).is_file():
                # pip -r est atomique : un seul paquet en échec n'installe rien. En repli,
                # on installe ligne par ligne pour récupérer un maximum de dépendances.
                steps.append(
                    f"pip install -q --target /deps -r {req} || {{ FAIL=1 ; "
                    f"sed -e 's/\\r$//' -e 's/[[:space:]]#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' {req} "
                    f"| grep -vE '^(#|-|$)' | while IFS= read -r l ; do "
                    f"pip install -q --target /deps \"$l\" || true ; done ; }}"
                )
        if (ws / "pyproject.toml").is_file() or (ws / "setup.py").is_file():
            # Extras de test usuels ; pip ignore (avec un avertissement) ceux qui n'existent pas
            steps.append(
                "pip install -q --target /deps '/sandbox[test,tests,dev]' "
                "|| pip install -q --target /deps /sandbox || FAIL=1"
            )
        return steps

    # ------------------------------------------------------------------
    # Exécution de pytest
    # ------------------------------------------------------------------

    def run_pytest(
        self,
        workspace: str,
        deps_dir: str | None = None,
        targets: list[str] | None = None,
        ignore: list[str] | None = None,
        timeout: int | None = None,
    ) -> TestRunResult:
        """
        Lance pytest dans `workspace` (sur `targets` si fourni, sinon toute la suite,
        en excluant les fichiers `ignore`) et retourne un TestRunResult structuré.
        `timeout` remplace SUITE_TIMEOUT pour cette exécution (sans jamais le dépasser).
        """
        limit = min(timeout, self.suite_timeout) if timeout else self.suite_timeout
        ws = Path(workspace).resolve()
        junit_name = f".sandbox_junit_{uuid.uuid4().hex[:8]}.xml"
        junit_host = ws / junit_name
        rel_targets = [Path(t).as_posix() for t in (targets or [])]
        ignore_args = [f"--ignore={Path(p).as_posix()}" for p in (ignore or [])]

        pytest_args = [
            "-q", "-p", "no:cacheprovider",
            "-o", "addopts=",               # ignore les options du dépôt (--cov, etc.) qui exigent des plugins
            "--junitxml", junit_name,
            *ignore_args,
            *rel_targets,
        ]

        start = time.time()
        if self.mode == "docker":
            self.ensure_ready()
            exit_code, output, timed_out = self._run_docker(ws, deps_dir, pytest_args, limit)
        else:
            exit_code, output, timed_out = self._run_local(ws, deps_dir, pytest_args, limit)
        duration = time.time() - start

        result = self._parse_junit(junit_host)
        with contextlib.suppress(OSError):
            junit_host.unlink(missing_ok=True)

        result.exit_code = exit_code
        result.timed_out = timed_out
        result.mode = self.mode
        result.duration_seconds = round(duration, 2)
        if timed_out and result.total == 0:
            # Le rapport junit n'est écrit qu'à la fin : sur timeout on récupère ce qui s'est déjà exécuté
            # (points de progression de pytest) au lieu d'annoncer « 0 test » pour une suite saine mais lente.
            partial = self._parse_progress(output)
            result.passed, result.failed, result.errors = partial.passed, partial.failed, partial.errors
            result.skipped, result.progress_percent = partial.skipped, partial.progress_percent
            if partial.failed or partial.errors:
                result.failed_tests.append("<échec observé avant l'interruption : nom inconnu>")
        result.output = output[-OUTPUT_TAIL_CHARS:]
        if timed_out and not result.failed_tests and result.total == 0:
            result.errors += 1
            result.failed_tests.append("<suite interrompue : timeout global>")
        return result

    @staticmethod
    def _parse_progress(output: str) -> TestRunResult:
        """Compte les résultats affichés par pytest -q (lignes de points « ..F.s [ 57%] ») dans une sortie partielle."""
        res = TestRunResult()
        for line in (output or "").splitlines():
            m = re.match(r"^([.FEsxX]+)(?:\s+\[\s*(\d+)%\])?\s*$", line.strip())
            if not m:
                continue
            marks = m.group(1)
            res.passed += marks.count(".")
            res.failed += marks.count("F")
            res.errors += marks.count("E")
            res.skipped += marks.count("s") + marks.count("x") + marks.count("X")
            if m.group(2):
                res.progress_percent = int(m.group(2))
        return res

    def _pythonpath(self, ws: Path, root: str, deps_root: str | None, sep: str) -> str:
        # Le code du workspace (donc le code PATCHÉ) passe toujours avant les dépendances
        parts = [root]
        if (ws / "src").is_dir():
            parts.append(f"{root}/src" if root.startswith("/") else str(ws / "src"))
        if deps_root:
            parts.append(deps_root)
        return sep.join(parts)

    def _run_docker(self, ws: Path, deps_dir: str | None, pytest_args: list[str], limit: int):
        name = f"mcr-test-{uuid.uuid4().hex[:8]}"
        cmd = [
            "docker", "run", "--rm", "--name", name,
            "--network", "none",                       # aucun accès réseau pendant les tests
            "--memory", settings.SANDBOX_MEMORY, "--cpus", settings.SANDBOX_CPUS,
            "--pids-limit", "256",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            *self._host_user(),
            "--mount", f"type=bind,source={ws},target=/sandbox",
        ]
        if deps_dir:
            cmd += ["--mount", f"type=bind,source={Path(deps_dir).resolve()},target=/deps,readonly"]
        cmd += [
            "-e", f"PYTHONPATH={self._pythonpath(ws, '/sandbox', '/deps' if deps_dir else None, ':')}",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-w", "/sandbox",
            self.image, "python", "-m", "pytest", f"--timeout={self.test_timeout}", *pytest_args,
        ]
        try:
            res = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", timeout=limit,
            )
            return res.returncode, res.stdout, False
        except subprocess.TimeoutExpired as e:
            self._kill(name)
            out = _partial_output(e)
            return -1, out + f"\n[TIMEOUT] Suite interrompue après {limit}s.", True

    def _run_local(self, ws: Path, deps_dir: str | None, pytest_args: list[str], limit: int):
        args = [sys.executable, "-m", "pytest"]
        try:
            import pytest_timeout  # noqa: F401
            args.append(f"--timeout={self.test_timeout}")
        except ImportError:
            pass
        env = dict(os.environ)
        env["PYTHONPATH"] = self._pythonpath(ws, str(ws), deps_dir, os.pathsep)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            res = subprocess.run(
                args + pytest_args, cwd=str(ws), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", timeout=limit,
            )
            return res.returncode, res.stdout, False
        except subprocess.TimeoutExpired as e:
            out = _partial_output(e)
            return -1, out + f"\n[TIMEOUT] Suite interrompue après {limit}s.", True

    @staticmethod
    def _host_user() -> list[str]:
        """Linux : le conteneur écrit avec l'utilisateur de l'hôte, sinon le dossier monté (rapport JUnit,
        dépendances) peut être interdit en écriture. Windows / macOS (Docker Desktop) : rien à faire."""
        return ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") and sys.platform.startswith("linux") else []

    @staticmethod
    def _kill(container_name: str) -> None:
        subprocess.run(["docker", "rm", "-f", container_name],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------------
    # Lecture du rapport JUnit
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_junit(junit_path: Path) -> TestRunResult:
        result = TestRunResult()
        if not junit_path.is_file():
            return result
        # Ce fichier est écrit PAR LES TESTS du dépôt analysé (code non fiable) : on borne sa taille et on refuse
        # toute déclaration DOCTYPE/ENTITY (attaque « XML bomb ») avant de l'analyser.
        try:
            if junit_path.stat().st_size > _JUNIT_MAX_BYTES:
                return result
            raw = junit_path.read_bytes()
            if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                return result
            root = ET.fromstring(raw)  # noqa: S314 - DOCTYPE/ENTITY refusés ci-dessus
        except (ET.ParseError, OSError):
            return result

        for case in root.iter("testcase"):
            classname = case.get("classname", "")
            name = case.get("name", "")
            test_id = f"{classname}::{name}" if classname else name
            if case.find("skipped") is not None:
                result.skipped += 1
            elif case.find("failure") is not None:
                result.failed += 1
                result.failed_tests.append(test_id)
            elif case.find("error") is not None:
                result.errors += 1
                result.failed_tests.append(test_id)
            else:
                result.passed += 1
                result.passed_tests.append(test_id)
        return result


def make_temp_dir(prefix: str, base: str = "workspace_temp") -> str:
    """Crée un dossier temporaire sous workspace_temp (utilitaire partagé)."""
    import tempfile
    Path(base).mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=base)


def remove_dir(path: str | None) -> None:
    if path and Path(path).exists():
        shutil.rmtree(path, ignore_errors=True)
