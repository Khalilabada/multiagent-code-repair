
import os
import shutil
import re
import shlex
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
# Outils de style et de mise en forme : jamais nécessaires pour exécuter les tests d'un dépôt
STYLE_TOOLS = r"^[[:space:]]*(black|isort|flake8|pylint|ruff|pre-commit)([^a-z0-9_-]|$)"

REQUIREMENT_FILES = [
    "requirements.txt",
    "requirements-dev.txt",
    "requirements_dev.txt",
    "requirements-test.txt",
    "requirements_test.txt",
    "test-requirements.txt",
]


# pytest qui refuse de démarrer à cause d'un plugin du dépôt (ex. pytest-flake8, abandonné, incompatible avec pytest 8)
BROKEN_PLUGIN = re.compile(r"PluginValidationError: Plugin '([\w.-]+)'|Error importing plugin \"([\w.-]+)\"")


def python_root(ws: Path) -> Path:
    """Dossier des dépendances Python : la racine, ou l'unique sous-dossier qui en a (dépôt « backend/ + frontend/ »)."""
    def declares(d: Path) -> bool:
        return any((d / f).is_file() for f in (*REQUIREMENT_FILES, "pyproject.toml", "setup.py"))
    if declares(ws):
        return ws
    subs = [d for d in ws.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith(".") and declares(d)]
    return subs[0] if len(subs) == 1 else ws


def broken_plugin(output: str) -> str | None:
    m = BROKEN_PLUGIN.search(output or "")
    return (m.group(1) or m.group(2)) if m else None


def _partial_output(exc: subprocess.TimeoutExpired) -> str:
    """Sortie déjà lue avant l'interruption : des octets sous Linux, même avec text=True."""
    out = exc.stdout or ""
    return out.decode("utf-8", errors="replace") if isinstance(out, bytes) else out


# Exécuté dans un conteneur séparé qui possède le réseau : le dépôt, lui, n'a pas le droit de défaire ces routes.
# Routes « refus » (ioctl SIOCADDRT) plutôt qu'iptables : absent de l'image. Le DNS et Internet (PyPI) restent ouverts.
_NETWORK_FILTER = """
import fcntl, ipaddress as ip, socket, struct
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
address = lambda a: struct.pack("=HH4s8x", socket.AF_INET, 0, a.packed)
def route(net, gateway=None):
    flags = 0x3 if gateway else 0x201   # UP|GATEWAY, ou UP|REJECT
    fcntl.ioctl(sock, 0x890B, struct.pack("@L16s16s16sHhLPhPLLH", 0, address(net.network_address),
        address(gateway or ip.ip_address(0)), address(net.netmask), flags, 0, 0, 0, 0, 0, 0, 0, 0))
rows = [line.split() for line in open("/proc/net/route").readlines()[1:]]
decode = lambda h: ip.ip_address(struct.pack("=L", int(h, 16)))
gateway = next(decode(r[2]) for r in rows if r[1] == "00000000")
own = [ip.ip_network(f"{decode(r[1])}/{decode(r[7])}") for r in rows if r[1] != "00000000"]
private = [ip.ip_network(n) for n in
           ("10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16")]
for line in open("/etc/resolv.conf"):
    if line.startswith("nameserver") and ":" not in line:
        dns = ip.ip_address(line.split()[1])
        if dns != gateway and any(dns in n for n in private):
            route(ip.ip_network(dns), gateway)
for net in private + [half for n in own for half in n.subnets()]:   # deux moitiés : plus précises que la route locale
    route(net)
"""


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
        self._volumes: set[str] = set()   # volumes de dépendances dont l'existence est confirmée
        self._broken_plugins: dict[str, set[str]] = {}   # par dossier de dépendances : plugins pytest désactivés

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
        version, explanation = pick_python_version(python_root(Path(workspace)), available)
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

    # Les paquets vivent dans un volume Docker, pas dans un dossier Windows : la suite de `schedule` passe de 15 s à 2,5 s.
    # Le dossier deps_dir ne garde que le repère « .ok » ; son nom sert de clé au volume.

    @staticmethod
    def _volume(deps_dir: str) -> str:
        return f"mcr-deps-{Path(deps_dir).name}"

    def _has_volume(self, deps_dir: str) -> bool:
        name = self._volume(deps_dir)
        if name not in self._volumes:
            try:
                found = subprocess.run(["docker", "volume", "inspect", name], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=20).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                found = False
            if not found:
                return False
            self._volumes.add(name)
        return True

    def deps_ready(self, deps_dir: str) -> bool:
        """Faux si les paquets ont disparu alors que le repère « .ok » existe (ex. docker volume prune)."""
        if self.mode != "docker" or self._has_volume(deps_dir):
            return True
        return any(p.name not in (".ok", ".pip-cache") for p in Path(deps_dir).glob("*"))   # ancien cache sur disque

    def remove_deps(self, deps_dir: str | None) -> None:
        """Supprime les dépendances installées : dossier et volume Docker."""
        if deps_dir and self.mode == "docker":
            self._remove_volume(deps_dir)
        remove_dir(deps_dir)

    def _remove_volume(self, deps_dir: str) -> None:
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["docker", "volume", "rm", self._volume(deps_dir)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=20)
        self._volumes.discard(self._volume(deps_dir))

    def _create_volume(self, deps_dir: str) -> None:
        # Un volume neuf appartient à root ; la sandbox tourne sans privilège et doit pouvoir y écrire
        subprocess.run(["docker", "run", "--rm", "--network", "none", "--user", "0", "--cap-drop", "ALL",
                        "--security-opt", "no-new-privileges", "-v", f"{self._volume(deps_dir)}:/deps",
                        self.image, "chmod", "777", "/deps"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, check=True)
        self._volumes.add(self._volume(deps_dir))

    @contextlib.contextmanager
    def filtered_network(self, lifetime: int):
        """Conteneur dont le réseau atteint Internet mais ni ce PC ni le réseau local (API, Ollama, box...).
        Donne son nom, à passer à « --network container: ». Lève SubprocessError si le filtre ne peut pas être posé.
        shortcut: un miroir PyPI ou un proxy sur le réseau local devient injoignable, prévoir une exception si besoin."""
        name = f"mcr-net-{uuid.uuid4().hex[:8]}"
        quiet = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True,
                 "encoding": "utf-8", "errors": "replace", "timeout": 60, "check": False}
        try:
            for cmd in (["docker", "run", "-d", "--rm", "--name", name, "--user", "0", "--cap-drop", "ALL",
                         "--cap-add", "NET_ADMIN", "--security-opt", "no-new-privileges", "--memory", "64m",
                         "--sysctl", "net.ipv6.conf.all.disable_ipv6=1",
                         # Sans rp_filter=0, le conteneur ne répond plus à la passerelle (ARP) : 1 connexion sur 4 échouait
                         "--sysctl", "net.ipv4.conf.all.rp_filter=0", "--sysctl", "net.ipv4.conf.default.rp_filter=0",
                         self.image, "sleep", str(lifetime)],
                        ["docker", "exec", name, "python", "-I", "-c", _NETWORK_FILTER]):
                res = subprocess.run(cmd, **quiet)
                if res.returncode != 0:
                    raise subprocess.SubprocessError((res.stdout or "")[-300:].strip())
            yield name
        finally:
            self._kill(name)

    def prepare_dependencies(self, workspace: str, deps_dir: str, timeout: int | None = None) -> InstallResult:
        """
        Installe les dépendances du dépôt dans `deps_dir` (pip --target).
        Seule étape exécutée AVEC réseau (Internet seulement, voir filtered_network) ; les tests tournent sans réseau.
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
            "--mount", f"type=volume,source={self._volume(deps_dir)},target=/deps",
            "-e", "PIP_DISABLE_PIP_VERSION_CHECK=1",
            "-w", "/sandbox",
            self.image, "sh", "-c", f"FAIL=0 ; {script}",
        ]
        start = time.time()
        install_timeout = timeout or self.install_timeout
        if not self._has_volume(deps_dir):
            try:
                self._create_volume(deps_dir)
            except (OSError, subprocess.SubprocessError) as exc:
                self._remove_volume(deps_dir)   # un volume mal initialisé ne serait pas accessible en écriture
                return InstallResult(success=False, deps_dir=str(deps),
                                     message=f"Volume Docker des dépendances impossible à créer : {exc}")
        installing = False
        try:
            with self.filtered_network(install_timeout + 60) as guard:
                installing = True
                res = subprocess.run(
                    [*cmd[:3], "--network", f"container:{guard}", *cmd[3:]],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", timeout=install_timeout,
                )
        except (OSError, subprocess.SubprocessError) as exc:
            if not installing:   # sans filtre, setup.py du dépôt pourrait appeler l'API de ce PC : on n'installe rien
                return InstallResult(success=False, deps_dir=str(deps),
                                     message=f"Dépendances non installées : réseau protégé impossible à créer ({exc})")
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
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
        steps, root = [], ws
        ws = python_root(ws)
        target = "/sandbox" if ws == root else f"/sandbox/{ws.name}"
        for req in REQUIREMENT_FILES:
            if (ws / req).is_file():
                # pip -r est atomique : un seul paquet en échec n'installe rien. 1er repli : le même fichier sans les
                # outils de style, inutiles aux tests (un vieux black exige typed-ast, qui ne compile plus).
                # 2e repli : ligne par ligne, lent, pour récupérer un maximum de dépendances.
                steps.append(
                    f"pip install -q --target /deps -r {req} || {{ "
                    f"grep -viE '{STYLE_TOOLS}' {req} > .mcr-{req} ; ! cmp -s {req} .mcr-{req} "
                    f"&& pip install -q --target /deps -r .mcr-{req} ; }} || {{ FAIL=1 ; "
                    f"sed -e 's/\\r$//' -e 's/[[:space:]]#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' {req} "
                    f"| grep -vE '^(#|-|$)' | while IFS= read -r l ; do "
                    f"pip install -q --target /deps \"$l\" || true ; done ; }}"
                )
        if (ws / "pyproject.toml").is_file() or (ws / "setup.py").is_file():
            # Extras de test usuels ; pip ignore (avec un avertissement) ceux qui n'existent pas
            # pip --target n'ajoute rien à un dossier bin déjà créé par les requirements : la commande du dépôt manquait
            # et ses tests échouaient (python-dotenv : 51). On met bin de côté, puis on réunit les deux.
            steps.append(
                "{ [ ! -d /deps/bin ] || mv /deps/bin /deps/.bin ; } ; "
                f"pip install -q --target /deps {shlex.quote(target + '[test,tests,dev]')} "
                f"|| pip install -q --target /deps {shlex.quote(target)} || FAIL=1 ; "
                "[ ! -d /deps/.bin ] || { mkdir -p /deps/bin ; cp -n /deps/.bin/* /deps/bin/ ; rm -rf /deps/.bin ; }"
            )
        return [f"cd {shlex.quote(target)}", *steps] if steps and ws != root else steps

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
        run = self._run_docker if self.mode == "docker" else self._run_local
        disabled = self._broken_plugins.setdefault(str(deps_dir), set())
        while True:
            off = [arg for name in sorted(disabled) for arg in ("-p", f"no:{name}")]
            exit_code, output, timed_out = run(ws, deps_dir, off + pytest_args, limit)
            name = None if timed_out else broken_plugin(output)
            # Un plugin cassé empêche TOUS les tests de tourner : on le désactive et on relance (3 au plus)
            if not name or name in disabled or len(disabled) >= 3:
                break
            disabled.add(name)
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
        if disabled:
            result.output = (f"[sandbox] Plugin(s) pytest incompatible(s) désactivé(s) : {', '.join(sorted(disabled))}\n"
                             + result.output)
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
        parts = []
        for d in dict.fromkeys((ws, python_root(ws))):
            base = root if d == ws else f"{root}/{d.name}" if root.startswith("/") else str(d)
            parts.append(base)
            if (d / "src").is_dir():
                parts.append(f"{base}/src" if root.startswith("/") else str(d / "src"))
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
            source = (f"type=volume,source={self._volume(deps_dir)}" if self._has_volume(deps_dir)
                      else f"type=bind,source={Path(deps_dir).resolve()}")
            cmd += ["--mount", f"{source},target=/deps,readonly"]
        cmd += [
            "-e", f"PYTHONPATH={self._pythonpath(ws, '/sandbox', '/deps' if deps_dir else None, ':')}",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-w", "/sandbox",
            # Commandes installées par le dépôt (/deps/bin), en dernier : elles ne remplacent ni python ni pytest
            self.image, "sh", "-c", 'PATH="$PATH:/deps/bin" exec "$@"', "sh",
            "python", "-m", "pytest", f"--timeout={self.test_timeout}", *pytest_args,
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
