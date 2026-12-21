"""
US20 — Étape 1 durcie : ingestion et profil du dépôt.
Un seul parcours élagué, Python sans fichier de dépendances accepté, limites de taille,
fichiers générés ignorés pour le langage, clonage sans invite d'identifiants, dépendances pyproject.
"""

from pathlib import Path


def _write(root: Path, rel: str, text: str = "x = 1\n") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_parcours_elague_n_ouvre_pas_venv_node_modules_ni_venv_au_nom_libre(tmp_path):
    from analyzer.repo_files import iter_repo_files
    _write(tmp_path, "app/main.py")
    _write(tmp_path, "venv/lib/x.py")
    _write(tmp_path, "node_modules/pkg/index.js")
    _write(tmp_path, "mon_env/pyvenv.cfg", "home = /usr\n")      # venv au nom libre
    _write(tmp_path, "mon_env/lib/y.py")
    _write(tmp_path, "pkg.egg-info/PKG-INFO", "")
    files = {p.relative_to(tmp_path).as_posix() for p in iter_repo_files(tmp_path)}
    assert files == {"app/main.py"}


def test_glob_double_etoile_comme_path_glob():
    from analyzer.repo_files import glob_match
    assert glob_match("test_a.py", "**/test_*.py")
    assert glob_match("pkg/sub/test_a.py", "**/test_*.py")
    assert glob_match("tests/unit/a.py", "tests/**/*.py")
    assert glob_match("src/__tests__/a.ts", "**/__tests__/**/*.[jt]s")
    assert not glob_match("pkg/attest_a.py", "**/test_*.py")
    assert not glob_match("tests_old/a.py", "tests/**/*.py")


def test_profil_de_tests_identique_avec_le_parcours_unique(tmp_path):
    from analyzer.test_profiler import TestProfiler
    _write(tmp_path, "tests/test_a.py", "def test_un():\n    pass\n\ndef test_deux():\n    pass\n")
    _write(tmp_path, "pkg/b_test.py", "def test_trois():\n    pass\n")
    _write(tmp_path, "venv/lib/test_x.py", "def test_venv():\n    pass\n")
    _write(tmp_path, "tests/conftest.py", "")
    prof = TestProfiler().profile(str(tmp_path), "python")
    assert sorted(Path(f).as_posix() for f in prof.test_files) == ["pkg/b_test.py", "tests/test_a.py"]
    assert prof.test_count == 3 and prof.has_tests


def test_python_sans_fichier_de_dependances_est_accepte(tmp_path):
    from analyzer.preflight_checker import PreflightChecker
    from core.schemas import PreflightStatus
    _write(tmp_path, "algo.py")
    rep = PreflightChecker().check(str(tmp_path))
    assert rep.status == PreflightStatus.ELIGIBLE and rep.build_file is None
    assert "bibliothèque standard" in rep.message


def test_autre_langage_sans_fichier_de_build_reste_refuse(tmp_path):
    from analyzer.preflight_checker import PreflightChecker
    from core.schemas import PreflightStatus
    _write(tmp_path, "src/Main.java", "class Main {}\n")
    assert PreflightChecker().check(str(tmp_path)).status == PreflightStatus.REJECTED


def test_js_minifie_ne_fait_pas_basculer_le_langage(tmp_path):
    from analyzer.preflight_checker import PreflightChecker
    _write(tmp_path, "requirements.txt", "flask\n")
    for i in range(3):
        _write(tmp_path, f"app/m{i}.py")
    for i in range(10):                       # application Flask avec beaucoup de JS minifié embarqué
        _write(tmp_path, f"static/lib{i}.min.js", "var a=1;")
    assert PreflightChecker().check(str(tmp_path)).detected_language == "python"


def test_depot_trop_volumineux_refuse_avec_la_raison(tmp_path, monkeypatch):
    from analyzer.preflight_checker import PreflightChecker
    from core.config import settings
    from core.schemas import PreflightStatus
    _write(tmp_path, "requirements.txt", "")
    for i in range(6):
        _write(tmp_path, f"m{i}.py")
    monkeypatch.setattr(settings, "MAX_REPO_FILES", 5)
    rep = PreflightChecker().check(str(tmp_path))
    assert rep.status == PreflightStatus.REJECTED and "trop volumineux" in rep.message


def test_dependances_pyproject_lues(tmp_path):
    from analyzer.project_profiler import ProjectProfiler
    _write(tmp_path, "pyproject.toml", '[project]\nname = "x"\ndependencies = ["requests>=2", "click"]\n')
    _write(tmp_path, "x.py")
    prof = ProjectProfiler().build(repo_url="local", local_path=str(tmp_path))
    assert "requests>=2" in prof.dependencies and "click" in prof.dependencies


def test_clonage_sans_invite_d_identifiants_et_message_clair(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    import pytest
    from analyzer import repo_loader

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw.get("env") or {}
        return SimpleNamespace(returncode=128, stdout="",
                               stderr="remote: Repository not found.\nfatal: repository 'x' not found")

    monkeypatch.setattr(subprocess, "run", fake_run)
    loader = repo_loader.RepoLoader(base_workspace_dir=str(tmp_path))
    with pytest.raises(repo_loader.RepoLoaderError) as err:
        loader.clone_repository("https://github.com/nobody/nothing")
    assert seen["env"].get("GIT_TERMINAL_PROMPT") == "0"
    assert seen["cmd"][:3] == ["git", "-c", "credential.helper="]
    assert "introuvable ou privé" in str(err.value)
