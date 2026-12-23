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


def _said(raw):
    from analyzer.llm_detector import LLMDetector
    return [(d.line_start, d.description) for d in LLMDetector.__new__(LLMDetector)._parse_llm_response(raw, "m.py", "python", "")]


def test_la_reponse_du_modele_fort_est_lue_quel_que_soit_son_titre():
    bug = '{"line_start": 6, "code_snippet": "re.match(\\d, x)", "defect_type": "RUNTIME_ERROR", "description": "d", "confidence": 0.9}'
    thinking = "RAISONNEMENT\nf([]) donne [], attendu []\n"
    for title in ("## JSON\n", "```json\n", "### 2. JSON\n", "**JSON :** ", ""):
        assert _said(f"{thinking}{title}[{bug}]") == [(6, "d")], title
    assert _said(f'JSON\n[{bug}, {{"line_start": 9, "descr') == [(6, "d")]      # réponse coupée : le 1er défaut reste
    assert _said(f"brouillon : [{bug}]\n## JSON\n[]") == []                    # défaut retiré par le modèle


def test_variable_oubliee_par_une_branche_n_est_pas_du_bruit(tmp_path):
    from analyzer.defect_triage import NOISE, crosscheck_undefined_names
    from tests.test_us19_triage import cand
    (tmp_path / "m.py").write_text("def f(x):\n    if x:\n        name = 1\n    return name\n", encoding="utf-8")
    claims = [cand(1).model_copy(update={"file_path": "m.py", "line_start": 4, "line_end": 4, "description": d})
              for d in ("`name` non défini si x est faux : UnboundLocalError", "`timedelta` n'est pas défini")]
    real, noise = crosscheck_undefined_names(str(tmp_path), claims, {})
    assert real.triage_verdict is None and noise.triage_verdict == NOISE


def test_un_modele_rapide_ne_peut_pas_jeter_un_bug_trouve_par_l_ia(tmp_path, monkeypatch):
    from analyzer.defect_triage import DefectTriager
    from core.config import settings
    from core.schemas import DefectType
    from tests.test_us19_triage import FakeRouter, cand, reply_for
    monkeypatch.setattr(settings, "DETECT_CACHE", False)
    cands = [cand(1), cand(2), cand(3, "S603", DefectType.SECURITY)]
    noise = reply_for({"DEF-001": "NOISE", "DEF-002": "REAL", "DEF-003": "NOISE"})

    def verdicts(strong_reply):
        fast = FakeRouter(noise)
        out = DefectTriager(router=fast, strong_router=FakeRouter(strong_reply)).triage(str(tmp_path), cands)
        return [c.triage_verdict for c in out], len(fast.prompts)
    assert verdicts(None) == (["UNSURE", "REAL", "NOISE"], 1)    # modèle fort épuisé : doute, sauf alerte du linter
    assert verdicts(noise) == (["NOISE", "REAL", "NOISE"], 0)    # modèle fort présent : son avis compte, seul


def test_le_silence_d_un_modele_rapide_n_est_ni_garde_ni_relu(tmp_path, monkeypatch):
    """Cas réel : 347 « rien » de flash-lite en cache, rejoués à chaque relance pendant 14 jours."""
    import json
    from analyzer import detection_cache as cache
    from core.config import settings
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    for source, kept in (("gemini-3.5-flash-lite [Cloud]", None), ("openai/gpt-oss-120b [Cloud]", "[]"), ("gemini-4-helium [Cloud]", "[]")):
        cache.put(source, "[]", source, empty=True)
        assert cache.get(source) == kept, source
    cache.put("p", '[{"line_start": 1}]', "gemini-3.5-flash-lite [Cloud]", empty=False)   # un défaut trouvé reste gardé
    assert cache.get("p")
    (entry,) = [f for f in (tmp_path / ".detect_cache").glob("*.json") if "line_start" in f.read_text(encoding="utf-8")]
    entry.write_text(json.dumps({**json.loads(entry.read_text(encoding="utf-8")), "raw": "[]"}), encoding="utf-8")
    assert cache.get("p") is None                                                        # ancien cache : ignoré aussi


def test_le_juge_du_tri_a_son_propre_quota(monkeypatch):
    from core.config import settings
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "cle-test")
    readers, judges = ({c.model for c in LLMRouter(task=t).cloud} for t in ("strong_detection", "strong_triage"))
    assert judges == {"gemini-3.5-flash"} and not readers & judges
    assert LLMRouter(task="strong_triage").tier_order() == ["cloud_preferred"]


def test_analyse_sans_modele_fort_annoncee_partielle(tmp_path):
    from collections import Counter
    from datetime import datetime
    from types import SimpleNamespace
    from core.schemas import PipelineReport, PipelineStage, PipelineStatus
    from tests.test_us21_detection_par_fonction import _orch

    def message(sources):
        orch, profile, _ = _orch(tmp_path, {"m.py": "def f(x):\n    return x\n"})
        orch._strong_read = 0   # vraie exécution
        orch.strong_detector = SimpleNamespace(sources=Counter(sources), detect_in_code=lambda **k: [])
        orch._detect(str(tmp_path), profile)
        report = PipelineReport(run_id="r", repo_url="u", status=PipelineStatus.COMPLETED, stage_reached=PipelineStage.REPORT,
                                started_at=datetime.now(), max_iterations=1, message="Fini.")
        orch._finalize(report, 0.0)
        return report.message
    assert "Analyse partielle : 0 morceau(x) de code sur 1" in message({"aucune réponse": 1})
    assert message({"gemini-4-helium": 1}) == "Fini."


def test_diff_exporte_avec_le_meme_import_deux_fois(tmp_path):
    from api.app import join_diffs
    from repair.patch_generator import PatchGenerator
    from repair.patch_guards import insert_imports
    src = "import sys\n\n\ndef a():\n    return 1\n" + "\n# x" * 12 + "\n\n\ndef b():\n    return 2\n"
    diffs = [f"# DEF-{old}\n" + PatchGenerator._compute_unified_diff(None, src, insert_imports(src.replace(old, new), imports), "m.py")
             for old, new, imports in (("return 1", "return os.sep", ["import os"]), ("return 2", "return re.escape(os.linesep)", ["import os", "import re"]))]
    (tmp_path / "m.py").write_text(src, encoding="utf-8", newline="\n")
    (tmp_path / "p.diff").write_text(join_diffs(diffs), encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    done = subprocess.run(["git", "apply", "p.diff"], cwd=tmp_path, capture_output=True, text=True)
    fixed = (tmp_path / "m.py").read_text(encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert fixed.count("import os") == fixed.count("import re") == 1 and "return os.sep" in fixed and "return re.escape(" in fixed
    assert fixed.count("# x") == 12


def test_propriete_reconnue_malgre_une_fonction_du_meme_nom(tmp_path):
    """Cas réel (schedule) : idle_seconds, propriété d'une classe ET fonction du module, jugé « vrai bug »."""
    from analyzer.defect_triage import NOISE, crosscheck_properties
    from tests.test_us19_triage import cand
    (tmp_path / "m.py").write_text("class S:\n    @property\n    def idle(self):\n        return 1\n\n\ns = S()\n\n\n"
                                   "def idle():\n    return s.idle\n", encoding="utf-8")
    claim = cand(11).model_copy(update={"code_snippet": "return s.idle", "description": "`idle` : bound method renvoyée, non appelée"})
    assert crosscheck_properties(str(tmp_path), [claim])[0].triage_verdict == NOISE


def test_lecture_rapide_raisonne_par_ecrit_avant_de_conclure():
    """Mesuré : en réponse directe, le modèle rapide disait « [] » en 1 s et comprenait 3 vrais bugs sur 39, contre 6."""
    from types import SimpleNamespace

    from analyzer.llm_detector import LLMDetector

    asked = {}

    def chat(prompt, system_prompt=""):
        asked.update(prompt=prompt, system=system_prompt)
        return ('RAISONNEMENT\nf(0) : obtenu [1], attendu []\nJSON\n[{"line_start": 2, "code_snippet": "return x", '
                '"defect_type": "LOGIC_ERROR", "description": "borne"}]'), "gemini-3.5-flash-lite [Cloud]"
    router = SimpleNamespace(task="detection", use_cloud=True, cloud_model="m", ollama_model="", chat=chat)
    found = LLMDetector(retriever=object(), router=router).detect_in_code("m.py", "def f(x):\n    return x\n")
    assert [d.description for d in found] == ["borne"]
    assert "RAISONNEMENT" in asked["prompt"] and "JSON" not in asked["system"]
