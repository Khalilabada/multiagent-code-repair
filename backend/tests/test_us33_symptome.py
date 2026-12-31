"""US33 — Départ par symptôme : un test qui échoue ou un message d'erreur désigne le défaut à réparer."""

import json
from types import SimpleNamespace

import pytest

from analyzer import symptom as sy

CODE = '''def helper(xs):
    return sum(xs)


def mean(xs):
    return helper(xs) / (len(xs) + 1)


def unused():
    return 1
'''
TEST = '''import pytest
from stats import helper, mean


def test_helper():
    assert helper([1, 2]) == 3


@pytest.mark.parametrize("xs", [[2, 4]])
def test_mean(xs):
    assert mean(xs) == 3
'''


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "stats.py").write_text(CODE, encoding="utf-8")
    (root / "tests" / "test_old.py").write_text("from stats import helper\n\n\ndef test_old():\n    assert helper([1]) == 1\n", encoding="utf-8")
    return root


def test_symptome_test_chemin_ou_message(repo):
    assert sy.read_test(TEST, str(repo)) == TEST.strip() + "\n"
    assert "test_old" in sy.read_test("tests/test_old.py", str(repo))
    assert sy.read_test("../secret.py", str(repo)) == ""                       # jamais hors du dépôt
    assert sy.read_test("ZeroDivisionError dans mean", str(repo)) == ""
    assert sy.read_test("x = 1", str(repo)) == ""


def test_seuls_les_tests_en_echec_sont_gardes():
    kept = sy.only_failing(TEST + "\n\nclass TestA:\n    def test_a(self):\n        pass\n", {"test_mean"})
    assert "test_mean" in kept and "parametrize" in kept
    assert "test_helper" not in kept and "TestA" not in kept
    compile(kept, "t", "exec")


def test_message_d_erreur_ligne_citee_puis_nom_de_fonction(repo):
    files = ["stats.py"]
    trace = 'File "/home/x/proj/stats.py", line 2, in helper\nFile "/home/x/proj/stats.py", line 6, in mean\nZeroDivisionError'
    assert sy.places_in_text(trace, str(repo), files) == [("stats.py", 6), ("stats.py", 2)]
    assert sy.places_in_text("mean([2, 4]) renvoie 2", str(repo), files) == [("stats.py", 5)]
    shown = sy.sources(str(repo), [("stats.py", 6), ("autre.py", 1)], files)
    assert "    6 |     return helper" in shown and "unused" not in shown


def test_trace_illisible_ou_hors_depot_ignoree(repo, tmp_path):
    path = tmp_path / "t.json"
    path.write_text('pas du json\n["test_mean", [["stats.py", "x"]]]\n["test_mean", [["../../etc/passwd", 1], ["stats.py", 5]]]\n', encoding="utf-8")
    places = sy.read_trace(path, {"test_mean"})
    assert "passwd" not in sy.sources(str(repo), places, ["stats.py"])
    assert ("stats.py", 5) in places


def _orchestrator(repo, tmp_path, answers, replace="    return helper(xs) / len(xs)", symptom=TEST):
    """Vrai pytest (mode local) ; seules les réponses de l'IA sont factices."""
    from core.schemas import RepairPatch
    from orchestrator.orchestrator import RepairOrchestrator
    from tests.test_us08_pipeline import FakeAnalyzer, FakeProfiler
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import ValidationAgent

    asked, given = [], []

    class Profiler(FakeProfiler):
        def build(self, repo_url, local_path):
            return super().build(repo_url, local_path).model_copy(update={"source_files": ["stats.py", "tests/test_old.py"]})

    def generate(candidate, analysis, source_code, patch_index=1, feedback="", fixed_test=None):
        given.append(fixed_test)
        return RepairPatch(defect_id=candidate.id, file_path="stats.py", search_block="    return helper(xs) / (len(xs) + 1)",
                           replace_block=replace, explanation="x", repro_test_code=fixed_test or "",
                           repro_test_file="tests/test_repro_stats.py", is_syntax_valid=True, model_used="faux", unified_diff="d")

    def chat(prompt, system_prompt="", avoid=""):
        asked.append(prompt)
        return "JSON\n" + json.dumps(answers), "faux"

    def forbidden(*a, **k):
        raise AssertionError("la lecture de tout le dépôt ne doit pas être lancée")
    work = tmp_path / "ws"
    orch = RepairOrchestrator(
        loader=SimpleNamespace(clone_repository=lambda url: (str(repo), "abc"), cleanup=lambda path: None),
        profiler=Profiler(), static_analyzer=SimpleNamespace(analyze=forbidden), detector=SimpleNamespace(detect_in_code=forbidden),
        defect_filter=object(), analyzer=FakeAnalyzer(), generator=SimpleNamespace(generate=generate),
        reviewer=SimpleNamespace(review=lambda **k: SimpleNamespace(status=_approved(), summary="", issues_found=[])),
        validator=ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=str(work)), max_iterations=1,
        workspace_dir=str(work), on_event=lambda *a: None, symptom=symptom)
    orch.symptom_router = SimpleNamespace(chat=chat)
    return orch, asked, given


def _approved():
    from core.schemas import PatchReviewStatus
    return PatchReviewStatus.APPROVED


GOOD = {"file": "stats.py", "line": 6, "defect_type": "LOGIC_ERROR", "description": "divise par len + 1"}


def test_du_test_qui_echoue_a_la_correction_prouvee(repo, tmp_path):
    orch, asked, given = _orchestrator(repo, tmp_path, [{"file": "absent.py", "line": 1}, GOOD])
    report = orch.run("x")
    assert [o.status.value for o in report.outcomes] == ["FIXED"], (report.message, report.errors, report.outcomes)
    assert "def mean" in asked[0] and "unused" not in asked[0]              # seulement les fonctions exécutées
    assert asked[0].index("def mean") < asked[0].index("def helper")        # helper sert aussi à un test réussi : moins suspect
    assert "test_helper" not in given[0] and "test_mean" in given[0]
    assert (repo / "stats.py").read_text(encoding="utf-8") == CODE          # dépôt d'origine intact


def test_mauvais_patch_jamais_prouve_et_test_fourni_jamais_reecrit(repo, tmp_path):
    orch, _, given = _orchestrator(repo, tmp_path, [GOOD], replace="    return helper(xs) / (len(xs) + 2)")
    report = orch.run("x")
    assert [o.status.value for o in report.outcomes] == ["FAILED"]
    assert len(set(given)) == 1


def test_test_fourni_qui_passe_deja(repo, tmp_path):
    orch, asked, _ = _orchestrator(repo, tmp_path, [GOOD], symptom="from stats import helper\n\n\ndef test_x():\n    assert helper([1]) == 1\n")
    report = orch.run("x")
    assert "PASSE déjà" in report.message and not report.outcomes and not asked


def test_api_transmet_le_symptome_sans_pause_humaine():
    from fastapi.testclient import TestClient

    from api.app import create_app
    from api.jobs import JobManager
    seen = {}

    def factory(on_event, **options):
        seen.update(options)
        raise RuntimeError("fin du test")
    manager = JobManager(factory=factory, store_dir="")
    client = TestClient(create_app(manager))
    body = {"repo_url": "https://github.com/a/b", "symptom": "ValueError dans f", "review_defects": True}
    assert client.post("/analyze", json=body).status_code == 202
    manager._pool.shutdown(wait=True)
    assert seen["symptom"] == "ValueError dans f" and "select_defects" not in seen
    assert client.post("/analyze", json={**body, "symptom": "x" * 50_001}).status_code == 422
    assert client.post("/analyze", json={**body, "failing_tests": True}).status_code == 422          # deux modes à la fois
    alone = {"repo_url": body["repo_url"], "failing_tests": True}
    assert client.post("/analyze", json={**alone, "validate_patches": False}).status_code == 422     # sans Docker, aucun test à lire


def test_tests_en_echec_du_depot_repares_un_par_un(repo, tmp_path):
    """Sans symptôme donné : le test rouge du dépôt suffit, ceux de l'environnement sont écartés, un 2e test du même bug n'est pas réparé deux fois."""
    (repo / "tests" / "test_mean.py").write_text(TEST + "\n\ndef test_mean_bis():\n    assert mean([6]) == 6\n\n\ndef test_ecran():\n"
                                                 "    raise OSError('libtk8.6.so: cannot open shared object file')\n", encoding="utf-8")
    orch, asked, given = _orchestrator(repo, tmp_path, [{"file": "tests/test_mean.py", "line": 5}, GOOD], symptom="")
    orch.failing_tests = True
    report = orch.run("x")
    assert [(o.status.value, o.defect.file_path) for o in report.outcomes] == [("FIXED", "stats.py")], (report.message, report.diagnostics, report.errors)
    assert len(asked) == 1 and "test_mean_bis" not in given[0]
    notes = " ".join(report.diagnostics)
    assert "test_mean_bis : déjà réparé" in notes and "test_ecran : échec dû à l'environnement" in notes

    (repo / "tests" / "test_mean.py").unlink()
    orch, asked, _ = _orchestrator(repo, tmp_path, [GOOD], symptom="")
    orch.failing_tests, searched = True, []
    orch._detect = lambda *a: searched.append(1) or []
    report = orch.run("x")   # rien à réparer par les tests : les agents de détection prennent le relais
    assert searched and not asked and "Aucun test du dépôt n'échoue." in report.diagnostics and report.status.value == "COMPLETED"


def test_numeros_de_defauts_uniques(repo, tmp_path, monkeypatch):
    """Cas réel (demo_boutique) : une hypothèse écartée laissait un trou, et deux corrections s'appelaient DEF-004."""
    from core.schemas import DefectStatus
    (repo / "tests" / "test_mean.py").write_text(TEST + "\n\ndef test_bis():\n    assert mean([6]) == 7\n", encoding="utf-8")
    orch, _, _ = _orchestrator(repo, tmp_path, [{**GOOD, "line": 2}, GOOD], symptom="")
    orch.failing_tests = True
    real = orch._repair_defect

    def repair(idx, candidate, *args):
        outcome = real(idx, candidate, *args)
        return outcome if candidate.line_start == 6 else outcome.model_copy(update={"status": DefectStatus.FAILED})
    monkeypatch.setattr(orch, "_repair_defect", repair)
    ids = [o.defect.id for o in orch.run("x").outcomes]
    assert ids[0] == "DEF-002" and len(ids) > 1 and len(set(ids)) == len(ids)


def test_nom_pytest_vers_fichier(repo):
    ids = ["tests.test_old.TestA::test_x[1]", "tests.test_old.TestA::test_x[2]", "absent::test_y", "<suite interrompue>"]
    assert sy.failing_tests(ids, str(repo)) == [("tests/test_old.py", "test_x")]
    assert sy.environment_cause("E   ModuleNotFoundError: No module named 'stats'", str(repo)) == ""      # module du dépôt : vrai bug possible
    assert "tkinter" in sy.environment_cause("E   ModuleNotFoundError: No module named 'tkinter'", str(repo))
    assert sy.environment_cause("    raise socket.gaierror", str(repo)) == ""                             # code affiché, pas l'erreur


def test_resume_dit_combien_de_protections():
    """Cas réel (schedule, 23/12) : 4 corrections « prouvées » la veille passaient en « à revoir » sans que le résumé dise pourquoi."""
    from core.schemas import DefectOutcome, DefectStatus, PipelineReport, PipelineStatus
    from orchestrator.orchestrator import RepairOrchestrator
    from tests.test_us08_pipeline import make_candidate
    guard = DefectOutcome.model_construct(defect=make_candidate(), status=DefectStatus.AUDIT_ONLY, final_patch=None,
                                          validation=SimpleNamespace(reason="Protection, pas un bug prouvé : ..."))
    report = PipelineReport.model_construct(status=PipelineStatus.COMPLETED, stage_reached="REPORT", outcomes=[guard], message="", errors=[])
    orch = RepairOrchestrator(on_event=lambda *a: None)
    orch._finalize(report, 0)
    assert "1 à revoir (dont 1 protection(s)" in report.message


def test_reponse_coupee_un_autre_modele_est_essaye(tmp_path):
    """Cas réel (more-itertools 67fcf64) : raisonnement coupé à 2048 tokens avant le JSON, analyse abandonnée au 1er essai."""
    from analyzer.symptom import locate
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    replies, avoided = [("Je suis l'exécution pas à pas", "bavard"), ('JSON\n[{"file": "a.py", "line": 1}]', "autre")], []

    def chat(prompt, system_prompt="", avoid=""):
        avoided.append(avoid)
        return replies[len(avoided) - 1]
    found = locate(SimpleNamespace(chat=chat), "échec", "code", ["a.py"], str(tmp_path))
    assert [c.line_start for c in found] == [1] and avoided == ["", "bavard"]
