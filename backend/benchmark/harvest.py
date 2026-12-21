"""
backend/benchmark/harvest.py
Extrait de VRAIS bugs d'un dépôt public à partir de son historique git (méthode « avant/après correctif »).

Pour chaque commit de correction (message contenant fix/bug) qui modifie UN fichier source et UN fichier de test :
  - repo/   = le dépôt juste AVANT le correctif (le bug existe, ses tests existants passent) ;
  - oracle  = le test écrit par l'auteur du correctif (indépendant de notre système) ;
  - le cas n'est retenu que si l'oracle ÉCHOUE avant et RÉUSSIT après le correctif, vérifié ici même.

  cd backend
  python -m benchmark.harvest <dossier_du_clone> <préfixe_id> [--max 2] [--out benchmark/cases_real]
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout


def is_test(path: str) -> bool:
    name = path.replace("\\", "/").split("/")[-1]
    return "/tests/" in "/" + path.replace("\\", "/") or name.startswith("test_") or name.endswith("_test.py")


def export_tree(repo: Path, commit: str, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tar = subprocess.run(["git", "archive", commit], cwd=repo, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=tar, check=True)


def run_pytest(cwd: Path, pythonpath: list[Path], targets: list[str], timeout: int = 90) -> bool:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(p) for p in pythonpath), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *targets],
                           cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


def single_hunk(repo: Path, commit: str, path: str):
    """Retourne (ligne_du_bug, search_block, replace_block) si le diff du fichier est un seul petit hunk."""
    diff = git(repo, "diff", "-U0", f"{commit}~1", commit, "--", path)
    hunks = re.findall(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*\n((?:[-+\\].*\n?)*)", diff, re.M)
    if len(hunks) != 1:
        return None
    start, _, _, _, body = hunks[0]
    minus = [l[1:] for l in body.splitlines() if l.startswith("-")]
    plus = [l[1:] for l in body.splitlines() if l.startswith("+")]
    if not minus or not plus or len(minus) > 6 or len(plus) > 8:
        return None
    return int(start), "\n".join(minus), "\n".join(plus)


def harvest(clone: Path, prefix: str, out: Path, max_cases: int, scan: int = 400) -> list[str]:
    made = []
    commits = git(clone, "log", "--no-merges", f"-n{scan}", "--format=%H\t%s").splitlines()
    for line in commits:
        if len(made) >= max_cases:
            break
        sha, _, subject = line.partition("\t")
        if not re.search(r"\b(fix|bug|correct)", subject, re.I):
            continue
        files = git(clone, "diff", "--name-only", f"{sha}~1", sha).split()
        py = [f for f in files if f.endswith(".py")]
        src = [f for f in py if not is_test(f)]
        tests = [f for f in py if is_test(f)]
        if len(src) != 1 or len(tests) != 1 or len(files) > 4:
            continue
        hunk = single_hunk(clone, sha, src[0])
        if hunk is None:
            continue
        line_no, search, replace = hunk
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "before", Path(tmp) / "after"
            export_tree(clone, f"{sha}~1", before)
            export_tree(clone, sha, after)
            roots = lambda base: [base, base / "src"]
            oracle_src = after / tests[0]
            if not oracle_src.is_file():
                continue
            with tempfile.TemporaryDirectory() as o:
                shutil.copy(oracle_src, Path(o) / "test_oracle.py")
                red = not run_pytest(Path(o), roots(before), ["test_oracle.py"])
                green = run_pytest(Path(o), roots(after), ["test_oracle.py"])
            old_tests = [str(p.relative_to(before)) for p in (before / "tests").glob("*.py")] if (before / "tests").is_dir() else []
            existing_ok = bool(old_tests) and run_pytest(before, roots(before), ["tests"], timeout=120)
            if not (red and green and existing_ok):
                print(f"  - {sha[:8]} écarté (rouge={red}, vert={green}, tests existants OK={existing_ok}) : {subject[:60]}")
                continue
            case_id = f"{prefix}_{sha[:7]}"
            case_dir = out / case_id
            if case_dir.exists():
                shutil.rmtree(case_dir)
            (case_dir / "oracle").mkdir(parents=True)
            shutil.copytree(before, case_dir / "repo", ignore=shutil.ignore_patterns(
                "__pycache__", ".git", "docs", "*.pyc", ".github"))
            # le test de l'auteur du correctif ne doit PAS être dans le dépôt vu par le système
            shutil.copy(oracle_src, case_dir / "oracle" / "test_oracle.py")
            (case_dir / "case.json").write_text(json.dumps({
                "id": case_id, "file": src[0], "bug_line": line_no, "description": subject,
                "source_commit": sha, "origin": "git history (avant/après correctif)",
                "reference_fix": {"search_block": search, "replace_block": replace}}, indent=2, ensure_ascii=False),
                encoding="utf-8")
            print(f"  + {case_id} retenu : {src[0]}:{line_no} — {subject[:60]}")
            made.append(case_id)
    return made


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clone")
    ap.add_argument("prefix")
    ap.add_argument("--max", type=int, default=2)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "cases_real"))
    a = ap.parse_args()
    harvest(Path(a.clone), a.prefix, Path(a.out), a.max)
