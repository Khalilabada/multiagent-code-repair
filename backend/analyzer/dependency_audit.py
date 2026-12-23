"""
backend/analyzer/dependency_audit.py
Bibliothèques vulnérables : les versions fixées (« nom==1.2.3 ») des fichiers requirements sont comparées à la base
publique OSV (osv.dev). Sans IA. Seuls le nom et la version de chaque bibliothèque sont envoyés (DEPS_AUDIT=false pour couper).
La correction est la plus petite version sans vulnérabilité connue ; l'agent de validation l'installe et relance les tests.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from packaging.version import InvalidVersion, Version

from core.schemas import DefectCandidate, DefectType
from validation.sandbox_runner import REQUIREMENT_FILES, python_root

OSV_URL = "https://api.osv.dev/v1/query"
PINNED = re.compile(r"\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*==\s*([\w.!+-]+)\s*(?=$|[;#\\]|--)")
SEVERITIES = {"LOW": "LOW", "MODERATE": "MEDIUM", "HIGH": "HIGH", "CRITICAL": "CRITICAL"}   # nom OSV -> nom du projet


def _query(name: str, version: str) -> list[dict]:
    res = httpx.post(OSV_URL, json={"version": version, "package": {"name": name, "ecosystem": "PyPI"}}, timeout=15)
    res.raise_for_status()
    return [v for v in res.json().get("vulns", []) if not v.get("withdrawn")]


def _next_fix(vuln: dict, current: Version) -> Version | None:
    """Plus petite version stable, après `current`, qui corrige cette vulnérabilité."""
    fixes = []
    for affected in vuln.get("affected", []):
        for r in affected.get("ranges", []):
            for event in r.get("events", []) if r.get("type") == "ECOSYSTEM" else []:
                try:
                    fixes.append(Version(event.get("fixed", "")))
                except InvalidVersion:
                    continue
    return min((f for f in fixes if f > current and not f.is_prerelease), default=None)


def _safe_version(name: str, version: str, vulns: list[dict]) -> str | None:
    """Version sans aucune vulnérabilité connue, revérifiée auprès d'OSV ; None s'il n'y en a pas."""
    for _ in range(5):   # une version corrigée peut avoir ses propres vulnérabilités, plus récentes
        fixes = [_next_fix(v, Version(version)) for v in vulns
                 if any(a.get("ranges") for a in v.get("affected", []))]
        if not fixes or None in fixes:
            return None
        version = str(max(fixes))
        vulns = _query(name, version)
        if not vulns:
            return version
    return None


def audit(repo_path: str) -> tuple[list[DefectCandidate], str]:
    """(bibliothèques vulnérables, phrase pour le rapport)."""
    # shortcut: requirements*.txt seulement ; pyproject.toml et les versions non fixées sont signalés, pas vérifiés
    root, base = Path(repo_path), python_root(Path(repo_path))
    pinned, loose = [], 0
    for file in (base / name for name in REQUIREMENT_FILES):
        if not file.is_file() or file.is_symlink():
            continue
        for number, line in enumerate(file.read_text(encoding="utf-8-sig", errors="ignore").splitlines(), 1):
            if m := PINNED.match(line):
                pinned.append((file.relative_to(root).as_posix(), number, line, m[1], m[2]))
            elif re.match(r"\s*[A-Za-z0-9]", line):
                loose += 1
    if not pinned:
        return [], f"Bibliothèques : aucune version fixée à vérifier ({loose} sans version exacte)." if loose else ""

    def check(item) -> DefectCandidate | None:
        path, number, line, name, version = item
        Version(version)
        vulns = _query(name, version)
        if not vulns:
            return None
        fixed = _safe_version(name, version, vulns)
        # Une même faille a plusieurs fiches (GHSA, PYSEC) : on compte les CVE
        ids = sorted({next((a for a in v.get("aliases", []) if a.startswith("CVE-")), v["id"]) for v in vulns}, reverse=True)
        levels = [v.get("database_specific", {}).get("severity") for v in vulns]
        worst = max((s for s in levels if s in SEVERITIES), key=list(SEVERITIES).index, default=None)
        hashed = "\\" in line or "--hash" in line   # changer la version sans l'empreinte casserait l'installation
        return DefectCandidate(
            id="DEP", language="text", file_path=path, line_start=number, line_end=number, code_snippet=line,
            defect_type=DefectType.SECURITY, linter_rule=f"OSV:{ids[0]}",
            description=(f"{name} {version} : {len(ids)} vulnérabilité(s) connue(s), gravité max {SEVERITIES.get(worst, 'non précisée')}. "
                         + (f"Corrigé à partir de la version {fixed}." if fixed else "Aucune version corrigée trouvée.")),
            evidence=f"Base OSV : {', '.join(ids[:10])}", confidence=0.95, fixed_version=None if hashed else fixed,
            severity=SEVERITIES.get(worst),
            triage_verdict="REAL", triage_reason="Vulnérabilité publiée dans la base OSV pour cette version exacte.")

    def safe_check(item):
        try:
            return check(item)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(safe_check, pinned))
    found = [a for a in answers if isinstance(a, DefectCandidate)]
    failed = sum(isinstance(a, Exception) for a in answers)
    note = f"Bibliothèques : {len(pinned) - failed} version(s) vérifiée(s) dans la base OSV, {len(found)} vulnérable(s)"
    note += f", {failed} non vérifiée(s) (OSV injoignable ou version illisible)" if failed else ""
    note += f", {loose} sans version exacte donc non vérifiable(s)" if loose else ""
    return found, note + "."


def upgrade(candidate: DefectCandidate) -> tuple[str, str] | None:
    """(ligne d'origine, ligne avec la version corrigée)."""
    if not candidate.fixed_version:
        return None
    return candidate.code_snippet, re.sub(r"==\s*[\w.!+-]+", f"=={candidate.fixed_version}", candidate.code_snippet, count=1)
