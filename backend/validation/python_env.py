"""
backend/validation/python_env.py
US06 (K3.2) — Choix de la version de Python de la sandbox selon le dépôt analysé.

Sources lues, par ordre de priorité :
  1. pyproject.toml  [project] requires-python            (PEP 621)
  2. pyproject.toml  [tool.poetry.dependencies] python     (Poetry : ^, ~, ||)
  3. setup.cfg       [options] python_requires
  4. setup.py        python_requires="..."
  5. .python-version (pyenv)

Responsable : Khalil Ben Abada
"""

import configparser
import re
import tomllib
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet

# Versions pour lesquelles une image sandbox-python:<version> peut être construite
SUPPORTED_VERSIONS = ["3.10", "3.11", "3.12", "3.13"]
DEFAULT_VERSION = "3.11"


def read_python_requirement(repo: Path) -> tuple[str | None, str | None]:
    """Retourne (contrainte brute, fichier source) ou (None, None) si rien n'est déclaré."""
    repo = Path(repo)

    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            data = {}
        spec = data.get("project", {}).get("requires-python")
        if spec:
            return str(spec), "pyproject.toml [project] requires-python"
        poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python")
        if isinstance(poetry, str) and poetry.strip():
            return poetry, "pyproject.toml [tool.poetry] python"

    setup_cfg = repo / "setup.cfg"
    if setup_cfg.is_file():
        cfg = configparser.ConfigParser()
        try:
            cfg.read(setup_cfg, encoding="utf-8")
            spec = cfg.get("options", "python_requires", fallback=None)
            if spec:
                return spec.strip(), "setup.cfg python_requires"
        except configparser.Error:
            pass

    setup_py = repo / "setup.py"
    if setup_py.is_file():
        match = re.search(r"python_requires\s*=\s*['\"]([^'\"]+)['\"]",
                          setup_py.read_text(encoding="utf-8", errors="ignore"))
        if match:
            return match.group(1), "setup.py python_requires"

    pyver = repo / ".python-version"
    if pyver.is_file():
        first = pyver.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        if first and re.match(r"^\d+\.\d+", first[0].strip()):
            return first[0].strip(), ".python-version"

    return None, None


def to_specifier_sets(raw: str) -> list[SpecifierSet]:
    """
    Convertit une contrainte (PEP 440, Poetry ou pyenv) en une liste de SpecifierSet
    (plusieurs en cas de '||' Poetry : il suffit qu'UN des ensembles soit satisfait).
    """
    sets: list[SpecifierSet] = []
    for alternative in raw.split("||"):
        parts = []
        alternative = re.sub(r"([<>=!~^])\s+", r"\1", alternative)   # cas réel (schedule) : « >= 3.7 » était ignoré
        for token in re.split(r"[,\s]+(?=[<>=!~^\d*])", alternative.strip()):
            token = token.strip().rstrip(",")  # noqa: S105 - fragment de version, pas un mot de passe
            if not token or token == "*":
                continue
            if token.startswith("^"):                      # Poetry ^3.12 -> >=3.12,<4.0
                base = token[1:]
                major = base.split(".")[0]
                parts += [f">={base}", f"<{int(major) + 1}.0"]
            elif token.startswith("~") and not token.startswith("~="):   # Poetry ~3.12 -> >=3.12,<3.13
                base = token[1:]
                nums = base.split(".")
                upper = f"{nums[0]}.{int(nums[1]) + 1}" if len(nums) > 1 else f"{int(nums[0]) + 1}.0"
                parts += [f">={base}", f"<{upper}"]
            elif re.match(r"^\d+(\.\d+)*$", token):        # pyenv / Poetry nu : 3.12 ou 3.12.1
                nums = token.split(".")
                parts.append(f"=={'.'.join(nums[:2])}.*" if len(nums) <= 2 else f"=={token}")
            else:
                parts.append(token)
        try:
            sets.append(SpecifierSet(",".join(parts)))
        except InvalidSpecifier:
            continue
    return sets


def version_satisfies(version: str, sets: list[SpecifierSet]) -> bool:
    """Une version mineure (ex: '3.12') convient si l'un de ses correctifs satisfait la contrainte."""
    if not sets:
        return True
    # La sandbox fournit UN correctif de la version mineure : on accepte la version
    # mineure si au moins un correctif (3.12.0 … 3.12.40) satisfait la contrainte.
    candidates = [f"{version}.{patch}" for patch in range(0, 41)]
    return any(any(c in s for c in candidates) for s in sets)


def pick_python_version(repo: Path, available: list[str]) -> tuple[str, str]:
    """
    Choisit la version de sandbox à utiliser pour `repo` parmi les images `available`.
    Retourne (version, explication lisible).
    """
    raw, source = read_python_requirement(repo)
    available = [v for v in SUPPORTED_VERSIONS if v in available] or [DEFAULT_VERSION]

    if raw is None:
        version = DEFAULT_VERSION if DEFAULT_VERSION in available else available[-1]
        return version, f"Aucune contrainte Python déclarée : Python {version} par défaut."

    sets = to_specifier_sets(raw)
    matching = [v for v in available if version_satisfies(v, sets)]
    if matching:
        # La plus récente compatible : meilleure chance d'installer les dépendances actuelles
        version = matching[-1]
        return version, f"Le dépôt exige Python '{raw}' ({source}) : sandbox Python {version}."

    # Aucune image locale compatible : on indique laquelle construire
    buildable = [v for v in SUPPORTED_VERSIONS if version_satisfies(v, sets)]
    fallback = DEFAULT_VERSION if DEFAULT_VERSION in available else available[-1]
    hint = (f" Construisez l'image : docker build -f docker/sandboxes/Dockerfile.python "
            f"--build-arg PYTHON_VERSION={buildable[-1]} -t sandbox-python:{buildable[-1]} docker/sandboxes"
            if buildable else " Aucune version supportée (3.10-3.13) ne convient.")
    return fallback, (f"Le dépôt exige Python '{raw}' ({source}) mais aucune image compatible "
                      f"n'est disponible : tentative avec Python {fallback}.{hint}")
