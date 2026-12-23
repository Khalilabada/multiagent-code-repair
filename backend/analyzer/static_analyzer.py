import ast
import importlib
import os
import re
import sys
import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

# Ajouter backend au path pour importer core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import DefectCandidate, DefectType, DetectionSource


@lru_cache(maxsize=64)
def _stdlib_exports(module: str) -> "frozenset[str] | None":
    """Noms donnés par `from module import *`. Bibliothèque standard seulement : le code du dépôt n'est jamais exécuté."""
    root = module.split(".")[0]
    if root not in sys.stdlib_module_names or root in {"antigravity", "this", "idlelib", "test", "__main__"}:
        return None
    try:
        mod = importlib.import_module(module)
    except Exception:   # module d'un autre système, tkinter absent...
        return None
    return frozenset(getattr(mod, "__all__", None) or [n for n in dir(mod) if not n.startswith("_")])


def star_import_exports(path: Path, name: str) -> "bool | None":
    """Le nom vient-il d'un `import *` du fichier ? True / False, ou None si un module n'est pas vérifiable."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return None
    exports = [_stdlib_exports(n.module) if n.level == 0 and n.module else None for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)]
    if any(e and name in e for e in exports):
        return True
    return None if not exports or None in exports else False


class StaticAnalyzer:
    """
    Exécute et extrait les défauts logiciels via analyseurs statiques.
    """

    def __init__(self):
        # Mappage des règles de linter vers DefectType
        self.rule_type_map = {
            # Python (Ruff / Flake8 / Bandit)
            "B006": DefectType.LOGIC_ERROR,      # Mutable default argument
            "B": DefectType.LOGIC_ERROR,         # Bugbear logic issues
            "RUF024": DefectType.LOGIC_ERROR,    # dict.fromkeys(cles, []) : une seule liste partagée
            "F821": DefectType.RUNTIME_ERROR,    # Undefined name
            "F401": DefectType.STYLE_VIOLATION,  # Unused import
            "F841": DefectType.STYLE_VIOLATION,  # Unused local variable
            "F": DefectType.RUNTIME_ERROR,       # Pyflakes runtime/syntax
            "SIM115": DefectType.RESOURCE_LEAK,  # Unclosed file
            "SIM": DefectType.STYLE_VIOLATION,   # Simplifications (pas des bugs)
            "S101": DefectType.STYLE_VIOLATION,  # assert (normal dans les tests)
            "S": DefectType.SECURITY,            # Bandit security flaws
            "E": DefectType.STYLE_VIOLATION,     # PEP 8 errors
            "W": DefectType.STYLE_VIOLATION,     # PEP 8 warnings

            # JavaScript (ESLint)
            "eqeqeq": DefectType.TYPE_ERROR,
            "no-undef": DefectType.RUNTIME_ERROR,
            "no-unused-vars": DefectType.STYLE_VIOLATION,

            # Java & Go
            "NullPointerException": DefectType.RUNTIME_ERROR,
            "errcheck": DefectType.LOGIC_ERROR,
            "govet": DefectType.LOGIC_ERROR,
            "staticcheck": DefectType.LOGIC_ERROR,
            "gosec": DefectType.SECURITY,
        }

    def analyze(self, repo_path: str, language: str = "python") -> list[DefectCandidate]:
        """
        Lance l'analyse statique sur le dépôt et retourne les DefectCandidate identifiés.
        """
        path = Path(repo_path).resolve()
        lang = language.lower()

        if lang == "python":
            # Outils indépendants : lancés ensemble, on n'attend que le plus lent
            passes = (self._analyze_python_ruff, self._analyze_python_mypy, self._analyze_python_semgrep,
                      self._audit_dependencies)
            with ThreadPoolExecutor(max_workers=len(passes)) as pool:
                return [c for found in pool.map(lambda run: run(path), passes) for c in found]
        elif lang == "javascript":
            return self._analyze_javascript_eslint(path)
        elif lang == "java":
            return self._analyze_java_checkstyle(path)
        elif lang == "go":
            return self._analyze_go_golangci(path)
        else:
            print(f"⚠️ Langage '{language}' non supporté par l'analyseur statique.")
            return []

    dependency_note = ""   # une phrase pour le rapport : bibliothèques vérifiées ou non

    def _audit_dependencies(self, path: Path) -> list[DefectCandidate]:
        self.dependency_note = ""
        if not settings.DEPS_AUDIT:
            return []
        from analyzer.dependency_audit import audit
        found, self.dependency_note = audit(str(path))
        return found

    # =========================================================================
    # LINTER PYTHON : RUFF
    # =========================================================================
    def _analyze_python_ruff(self, path: Path) -> list[DefectCandidate]:
        """Exécute Ruff en sortie JSON et transforme les résultats en DefectCandidate."""
        ruff_cmd = self._ruff_command()
        if ruff_cmd is None:
            print("⚠️ Ruff n'est pas installé dans l'environnement. Lancez : pip install ruff")
            return []

        cmd = [
            *ruff_cmd, "check",
            "--output-format=json",
            "--isolated",   # une configuration Ruff du dépôt, invalide ou très permissive, masquait les défauts
            "--select=E,F,B,SIM,S,RUF024",   # Pylint, Pyright et tout Ruff mesurés : 0 vrai bug de plus sur 4, sauf RUF024 (quiz)
            str(path),
        ]

        try:
            res = subprocess.run(
                cmd,
                cwd=str(path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=60,
            )

            raw_json = res.stdout.strip()
            if not raw_json:
                return []

            issues = json.loads(raw_json)
            candidates = []

            for idx, issue in enumerate(issues, start=1):
                rule_code = issue.get("code", "UNKNOWN")
                file_abs = Path(issue.get("filename", ""))
                try:
                    file_rel = file_abs.relative_to(path).as_posix()
                except Exception:
                    file_rel = file_abs.name

                message = issue.get("message", "")
                if rule_code == "F405":
                    name = re.match(r"`(\w+)`", message)
                    exported = star_import_exports(file_abs, name.group(1)) if name else None
                    if exported:
                        continue   # `Button` vient bien de tkinter : aucun défaut
                    if exported is False:
                        rule_code, message = "F821", f"Undefined name `{name.group(1)}` (absent des modules importés par *)"

                loc = issue.get("location", {})
                end_loc = issue.get("end_location", {})
                line_start = loc.get("row", 1)
                line_end = end_loc.get("row", line_start)

                snippet = self._extract_snippet(file_abs, line_start, line_end)
                defect_type = self._map_rule_to_type(rule_code)
                confidence = self._compute_confidence(rule_code)

                candidates.append(
                    DefectCandidate(
                        id=f"DEF-PY-{idx:03d}",
                        language="python",
                        file_path=file_rel,
                        line_start=line_start,
                        line_end=line_end,
                        code_snippet=snippet,
                        defect_type=defect_type,
                        linter_rule=rule_code,
                        description=message or "Anomalie détectée par linter",
                        evidence=f"Ruff [{rule_code}] ligne {line_start}: {message}",
                        confidence=confidence,
                        detection_source=DetectionSource.LINTER,
                    )
                )

            return candidates

        except Exception as e:
            print(f"❌ Erreur lors de l'exécution de Ruff : {e}")
            return []

    # =========================================================================
    # TYPAGE PYTHON : MYPY (None non géré, opérations impossibles, noms inconnus)
    # =========================================================================
    # Seuls les codes qui désignent de vrais bugs d'exécution sont retenus (le reste est du bruit de typage).
    MYPY_CODES = {
        "union-attr": ("Accès à un attribut sur une valeur qui peut être None", 0.6),
        "name-defined": ("Nom non défini", 0.75),
        "operator": ("Opération impossible entre ces types", 0.55),
        "index": ("Indexation impossible sur ce type", 0.55),
        "call-arg": ("Arguments d'appel incorrects", 0.6),
        "call-overload": ("Appel incompatible avec les signatures", 0.5),
        "return": ("Retour de fonction manquant ou invalide", 0.5),
    }
    _MYPY_LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?:\d+:)?\s*error:\s*(?P<msg>.*?)\s*\[(?P<code>[\w-]+)\]\s*$")

    @staticmethod
    def _mypy_files(path: Path) -> list[str]:
        """Fichiers à typer. Un seul fichier illisible (Python 2, gabarit) ferait abandonner mypy sur TOUT le dépôt."""
        from analyzer.defect_filter import is_test_file
        from analyzer.repo_files import iter_repo_files
        out = []
        for f in iter_repo_files(path):
            rel = f.relative_to(path).as_posix()
            if f.suffix != ".py" or is_test_file(rel):
                continue
            try:
                ast.parse(f.read_bytes())
            except (SyntaxError, ValueError, OSError, RecursionError):
                continue
            out.append(rel)
        return out

    def _analyze_python_mypy(self, path: Path) -> list[DefectCandidate]:
        """
        Passe de typage mypy : complète Ruff avec des bugs qu'un linter ne voit pas (ex. `x.attr` quand x peut être None).
        Désactivable (MYPY_ENABLED=false) ; toute défaillance est silencieuse : la détection continue sans.
        """
        from core.config import settings
        if not getattr(settings, "MYPY_ENABLED", True):
            return []
        files = self._mypy_files(path)
        if not files:
            return []
        try:
            with tempfile.TemporaryDirectory() as tmp:   # liste dans un fichier : ligne de commande limitée sous Windows
                listing = Path(tmp) / "files.txt"
                listing.write_text("\n".join(files), encoding="utf-8")
                res = subprocess.run(
                    # -P et --config-file vide : le dépôt analysé n'est pas fiable. Sans eux, son json.py ou un plugin
                    # déclaré dans son mypy.ini s'exécutait sur la machine hôte, hors sandbox.
                    [sys.executable, "-P", "-m", "mypy", "--config-file=",
                     "--ignore-missing-imports", "--follow-imports=skip",
                     "--explicit-package-bases", "--namespace-packages",   # deux utils.py ne bloquent plus tout
                     "--check-untyped-defs", "--no-error-summary", "--no-color-output", "--no-pretty",
                     "--show-column-numbers", "--show-error-codes",
                     "--cache-dir=nul" if sys.platform == "win32" else "--cache-dir=/dev/null", f"@{listing}"],
                    cwd=str(path), capture_output=True, text=True, env={**os.environ, "PYTHONUTF8": "1"},
                    encoding="utf-8", errors="ignore", timeout=getattr(settings, "MYPY_TIMEOUT", 120),
                )
        except Exception as exc:   # mypy absent, délai dépassé... : la détection se poursuit sans cette passe
            print(f"⚠️ Passe mypy ignorée : {type(exc).__name__}")
            return []

        out: list[DefectCandidate] = []
        for raw in res.stdout.splitlines():
            m = self._MYPY_LINE.match(raw.strip())
            if not m or m.group("code") not in self.MYPY_CODES or "unknown type" in m.group("msg"):
                continue   # « unknown type » : mypy n'a pas su déduire un type, ce n'est pas un bug
            file_abs = Path(m.group("file"))
            if not file_abs.is_absolute():
                file_abs = path / file_abs
            try:
                file_rel = file_abs.resolve().relative_to(path).as_posix()
            except Exception:
                file_rel = file_abs.as_posix()
            line = int(m.group("line"))
            code = m.group("code")
            label, confidence = self.MYPY_CODES[code]
            out.append(DefectCandidate(
                id=f"DEF-MY-{len(out) + 1:03d}", language="python", file_path=file_rel,
                line_start=line, line_end=line, code_snippet=self._extract_snippet(file_abs, line, line),
                defect_type=DefectType.RUNTIME_ERROR if code in ("union-attr", "name-defined") else DefectType.TYPE_ERROR,
                linter_rule=f"MYPY:{code}", description=f"{label} : {m.group('msg')}",
                evidence=f"mypy [{code}] ligne {line}: {m.group('msg')}", confidence=confidence,
                detection_source=DetectionSource.LINTER,
            ))
        return out

    # =========================================================================
    # MOTIFS DE BUGS : SEMGREP (règles locales embarquées : analyzer/semgrep_rules.yml)
    # =========================================================================
    @staticmethod
    def _semgrep_command() -> "str | None":
        exe = Path(sys.executable).parent / ("semgrep.exe" if sys.platform == "win32" else "semgrep")
        if exe.is_file():
            return str(exe)
        return shutil.which("semgrep")

    def _analyze_python_semgrep(self, path: Path) -> list[DefectCandidate]:
        """
        Règles Semgrep écrites pour ce projet (None après .get(), moyenne sans test de liste vide, assert sur un tuple...).
        100 % local : pas de règles téléchargées, pas de télémétrie. Désactivable (SEMGREP_ENABLED=false) ; toute
        défaillance est affichée dans le journal et la détection continue sans cette passe.
        """
        from core.config import settings
        if not getattr(settings, "SEMGREP_ENABLED", True):
            return []
        exe = self._semgrep_command()
        rules = Path(__file__).resolve().parent / "semgrep_rules.yml"
        if exe is None or not rules.is_file():
            return []
        # Fichier de réglages propre à chaque exécution : partagé, il faisait échouer 11 exécutions simultanées sur 12
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as private:
                res = subprocess.run(
                    [exe, "scan", "--config", str(rules), "--json", "--metrics=off", "--disable-version-check", "--quiet",
                     "--exclude", "venv", "--exclude", ".venv", "--exclude", "node_modules", "--exclude", "tests",
                     "--exclude", "test_*.py", "--exclude", "examples", "--exclude", "docs", str(path)],
                    cwd=str(path), capture_output=True, text=True, encoding="utf-8",
                    errors="ignore", timeout=getattr(settings, "SEMGREP_TIMEOUT", 120),
                    env={**os.environ, "SEMGREP_SEND_METRICS": "off", "PYTHONUTF8": "1",
                         "SEMGREP_SETTINGS_FILE": str(Path(private) / "settings.yml")},
                )
            data = json.loads(res.stdout or "{}")
            if res.returncode not in (0, 1):
                print(f"⚠️ Passe Semgrep en erreur ({res.returncode}) : {str(data.get('errors'))[:200]}")
        except Exception as exc:
            print(f"⚠️ Passe Semgrep ignorée : {type(exc).__name__}")
            return []

        type_map = {"RUNTIME_ERROR": DefectType.RUNTIME_ERROR, "LOGIC_ERROR": DefectType.LOGIC_ERROR,
                    "RESOURCE_LEAK": DefectType.RESOURCE_LEAK, "SECURITY": DefectType.SECURITY}
        out: list[DefectCandidate] = []
        for r in data.get("results", []):
            extra = r.get("extra", {})
            meta = extra.get("metadata", {})
            rule_id = str(r.get("check_id", "")).split(".")[-1]
            file_abs = Path(r.get("path", ""))
            if not file_abs.is_absolute():
                file_abs = path / file_abs
            try:
                file_rel = file_abs.resolve().relative_to(path).as_posix()
            except Exception:
                file_rel = file_abs.as_posix()
            line = int(r.get("start", {}).get("line", 1))
            end = int(r.get("end", {}).get("line", line))
            try:
                confidence = float(meta.get("confidence", 0.5))
            except (TypeError, ValueError):
                confidence = 0.5
            out.append(DefectCandidate(
                id=f"DEF-SG-{len(out) + 1:03d}", language="python", file_path=file_rel,
                line_start=line, line_end=max(line, end), code_snippet=self._extract_snippet(file_abs, line, max(line, end)),
                defect_type=type_map.get(str(meta.get("kind", "")), DefectType.LOGIC_ERROR),
                linter_rule=f"SEMGREP:{rule_id}", description=extra.get("message", rule_id),
                evidence=f"Semgrep [{rule_id}] ligne {line}: {extra.get('message', '')}",
                confidence=confidence, detection_source=DetectionSource.LINTER,
            ))
        return out

    # =========================================================================
    # LINTER JAVASCRIPT : ESLINT
    # =========================================================================
    def _analyze_javascript_eslint(self, path: Path) -> list[DefectCandidate]:
        """Exécute ESLint en sortie JSON si npx/eslint est disponible."""
        if not shutil.which("npx"):
            return []
        try:
            res = subprocess.run(
                ["npx", "--no-install", "eslint", ".", "--format", "json"],
                cwd=str(path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=60,
            )
            if not res.stdout.strip():
                return []

            files_report = json.loads(res.stdout)
            candidates: list[DefectCandidate] = []
            idx = 1
            for file_entry in files_report:
                file_abs = Path(file_entry.get("filePath", ""))
                try:
                    file_rel = file_abs.relative_to(path).as_posix()
                except Exception:
                    file_rel = file_abs.name

                for msg in file_entry.get("messages", []):
                    rule = msg.get("ruleId") or "eslint"
                    line = max(1, int(msg.get("line", 1)))
                    end_line = max(line, int(msg.get("endLine", line)))
                    candidates.append(
                        DefectCandidate(
                            id=f"DEF-JS-{idx:03d}",
                            language="javascript",
                            file_path=file_rel,
                            line_start=line,
                            line_end=end_line,
                            code_snippet=self._extract_snippet(file_abs, line, end_line),
                            defect_type=self._map_rule_to_type(rule),
                            linter_rule=rule,
                            description=msg.get("message", "Anomalie ESLint"),
                            evidence=f"ESLint [{rule}] ligne {line}: {msg.get('message')}",
                            confidence=0.90 if msg.get("severity") == 2 else 0.70,
                            detection_source=DetectionSource.LINTER,
                        )
                    )
                    idx += 1
            return candidates
        except Exception:
            return []

    # =========================================================================
    # LINTER JAVA & GO
    # =========================================================================
    def _analyze_java_checkstyle(self, path: Path) -> list[DefectCandidate]:
        """Support prêt pour Checkstyle / SpotBugs dans le sandbox Java."""
        return []

    def _analyze_go_golangci(self, path: Path) -> list[DefectCandidate]:
        """Exécute golangci-lint (JSON) si installé dans l'environnement."""
        if not shutil.which("golangci-lint"):
            return []
        try:
            res = subprocess.run(
                ["golangci-lint", "run", "--out-format", "json"],
                cwd=str(path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=60,
            )
            if not res.stdout.strip():
                return []

            data = json.loads(res.stdout)
            candidates: list[DefectCandidate] = []
            for idx, issue in enumerate(data.get("Issues", []), start=1):
                pos = issue.get("Pos", {})
                file_rel = pos.get("Filename", "unknown.go")
                line = max(1, int(pos.get("Line", 1)))
                linter = issue.get("FromLinter", "golangci-lint")
                candidates.append(
                    DefectCandidate(
                        id=f"DEF-GO-{idx:03d}",
                        language="go",
                        file_path=file_rel,
                        line_start=line,
                        line_end=line,
                        code_snippet=self._extract_snippet(path / file_rel, line, line),
                        defect_type=self._map_rule_to_type(linter),
                        linter_rule=linter,
                        description=issue.get("Text", "Anomalie Go"),
                        evidence=f"golangci-lint [{linter}] ligne {line}: {issue.get('Text')}",
                        confidence=0.90,
                        detection_source=DetectionSource.LINTER,
                    )
                )
            return candidates
        except Exception:
            return []

    # =========================================================================
    # UTILITAIRES D'EXTRACTION ET DE MAPPAGE
    # =========================================================================
    def _extract_snippet(self, file_path: Path, start: int, end: int) -> str:
        """Lit les lignes de code affectées avec une marge de contexte."""
        if not file_path.exists() or not file_path.is_file():
            return "N/A"
        try:
            lines = file_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
            s_idx = max(0, start - 1)
            e_idx = min(len(lines), end)
            selected = lines[s_idx:e_idx]
            return "\n".join(selected) if selected else "N/A"
        except Exception:
            return "N/A"

    def _map_rule_to_type(self, rule: str) -> DefectType:
        """Associe une règle de linter à un type de défaut normalisé."""
        if rule in self.rule_type_map:
            return self.rule_type_map[rule]
        # Préfixe le plus long d'abord, et uniquement si la suite est numérique :
        # "S" doit capturer "S608" mais jamais "SIM102".
        prefix = self._ruff_prefix(rule)
        for length in range(len(rule), 0, -1):
            candidate = rule[:length]
            if candidate in self.rule_type_map and (candidate == prefix or rule[length:].isdigit()):
                return self.rule_type_map[candidate]
        return DefectType.STYLE_VIOLATION

    @staticmethod
    @lru_cache(maxsize=1)   # `ruff --version` était relancé à chaque contrôle de patch
    def _ruff_command() -> "list[str] | None":
        """
        Commande Ruff utilisable : d'abord via l'interpréteur courant (fonctionne même
        si le venv n'est pas activé, cas où 'ruff' n'est pas dans le PATH), sinon le PATH.
        """
        try:
            probe = subprocess.run(
                [sys.executable, "-P", "-m", "ruff", "--version"],
                capture_output=True, timeout=30,
            )
            if probe.returncode == 0:
                return [sys.executable, "-P", "-m", "ruff"]
        except (OSError, subprocess.SubprocessError):
            pass
        exe = shutil.which("ruff")
        return [exe] if exe else None

    @staticmethod
    def _ruff_prefix(rule: str) -> str:
        """Partie alphabétique d'un code Ruff (ex: 'SIM102' -> 'SIM', 'S608' -> 'S')."""
        i = 0
        while i < len(rule) and rule[i].isalpha():
            i += 1
        return rule[:i] if i < len(rule) and rule[i:].isdigit() else ""

    def _compute_confidence(self, rule: str) -> float:
        """Calcule la confiance : très élevée pour erreurs de runtime/logique/sécurité."""
        if rule in ("SIM115",):
            return 0.95
        if self._map_rule_to_type(rule) == DefectType.STYLE_VIOLATION:
            return 0.70
        if self._ruff_prefix(rule) in ("F", "B", "S"):
            return 0.95
        return 0.85
