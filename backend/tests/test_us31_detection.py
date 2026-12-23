"""US31 : détection, uniquement les ajouts dont l'utilité a été mesurée."""

import os
import subprocess

from analyzer.code_units import reading_order
from analyzer.defect_filter import is_hygiene
from analyzer.repo_loader import RepoLoader
from analyzer.static_analyzer import StaticAnalyzer


def test_liste_partagee_par_fromkeys_est_un_vrai_bug(tmp_path):
    (tmp_path / "m.py").write_text("def f(noms):\n    return dict.fromkeys(noms, [])\n", encoding="utf-8")
    found = [c for c in StaticAnalyzer().analyze(str(tmp_path)) if c.linter_rule == "RUF024"]
    assert [c.line_start for c in found] == [2] and found[0].defect_type == "LOGIC_ERROR" and not is_hygiene(found[0])


def test_a_risque_egal_le_code_recent_est_lu_d_abord():
    assert reading_order([1.0, 1.0, 1.0], [10, 30, 20]) == [1, 2, 0]
    assert reading_order([3.0, 1.0, 2.0], [0, 0, 0]) == [0, 2, 1]   # sans historique : le risque seul


def test_date_de_chaque_ligne_sans_rien_laisser_sur_le_disque(tmp_path):
    repo, ws = tmp_path / "repo", tmp_path / "ws"
    repo.mkdir()

    def git(*args, date="2020-01-01T00:00:00Z"):
        env = {**os.environ, "GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, env=env)
    git("init")
    (repo / "m.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "1")
    (repo / "m.py").write_text("a = 1\nb = 3\n", encoding="utf-8")
    git("commit", "-am", "2", date="2024-01-01T00:00:00Z")
    loader = RepoLoader(base_workspace_dir=str(ws))
    old, new = loader.line_dates(str(repo), ["m.py"])["m.py"]
    assert old < new and list(ws.iterdir()) == []
    (tmp_path / "sans_git").mkdir()
    assert loader.line_dates(str(tmp_path / "sans_git"), ["m.py"]) == {}


def test_le_2e_modele_groq_corrige_mais_ne_detecte_pas(monkeypatch):
    from core.config import settings
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    for field, value in {"API_KEY": "cle-test", "BASE_URL": "https://api.groq.com/openai/v1", "MODEL": "openai/gpt-oss-120b"}.items():
        monkeypatch.setattr(settings, f"CLOUD2_{field}", value)
    models = {task: {c.model for c in LLMRouter(task=task).cloud if c.api_key == "cle-test"}
              for task in ("patch", "analysis", "detection", "triage")}
    assert models["patch"] == models["analysis"] == {"openai/gpt-oss-120b", settings.GROQ_MODEL2}
    assert models["detection"] == models["triage"] == {"openai/gpt-oss-120b"}
