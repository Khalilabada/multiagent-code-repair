"""
backend/tests/test_us16_fast_human_checkpoint.py
Rapidité + human-in-the-loop AVANT la réparation :
  - la baseline Docker tourne en parallèle de la détection LLM ;
  - point de contrôle humain après la détection : choix des défauts, indications, repli automatique ;
  - le temps de réflexion humain n'entame pas le budget ;
  - résultats et décisions persistés sur disque (survivent à un redémarrage).
Agents factices : aucun réseau, aucun Docker.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

from api.app import create_app
from api.jobs import JobManager, JobStatus
from core.config import settings
from core.schemas import DefectStatus, PipelineStatus, ValidationVerdict
from test_us08_pipeline import FakeDetector, FakeValidator, build


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---------------- rapidité : baseline en parallèle ----------------

class SlowDetector(FakeDetector):
    def detect_in_code(self, *a, **kw):
        time.sleep(0.8)
        return super().detect_in_code(*a, **kw)


class SlowBaselineValidator(FakeValidator):
    def compute_baseline(self, repo):
        time.sleep(0.8)
        return super().compute_baseline(repo)


def test_baseline_en_parallele_de_la_detection():
    build()[0].run("x")   # préchauffage : les imports paresseux (ChromaDB...) ne comptent pas dans la mesure
    orch, parts = build(validator=SlowBaselineValidator([ValidationVerdict.ACCEPTED]))
    parts["detector"].__class__ = SlowDetector
    t0 = time.time()
    report = orch.run("x")
    elapsed = time.time() - t0
    assert report.outcomes[0].status == DefectStatus.FIXED
    assert report.baseline_passed == 1 and parts["validator"].released
    assert report.stage_durations["BASELINE"] >= 0.7      # coût réel de la baseline conservé dans le rapport
    assert elapsed < 1.5, f"séquentiel (~1.6 s) au lieu de parallèle : {elapsed:.2f}s"


def test_baseline_qui_plante_donne_un_mode_degrade_sans_arreter():
    class Boom(FakeValidator):
        def compute_baseline(self, repo):
            raise RuntimeError("docker kaputt")

    orch, _ = build(validator=Boom([ValidationVerdict.ACCEPTED]))
    report = orch.run("x")
    assert report.status in (PipelineStatus.COMPLETED, PipelineStatus.PARTIAL)
    assert any("docker kaputt" in e for e in report.errors)


# ---------------- point de contrôle humain (orchestrateur) ----------------

def test_selection_humaine_ne_repare_que_les_defauts_choisis_avec_indication():
    seen = {}

    def select(candidates, preselected):
        seen["ids"], seen["pre"] = [c.id for c in candidates], preselected
        return {"DEF-002": "Regarde plutôt la branche adulte"}

    orch, parts = build(n_defects=3, select_defects=select)
    report = orch.run("x")
    assert seen["ids"] == ["DEF-001", "DEF-002", "DEF-003"]
    assert [o.defect.id for o in report.outcomes] == ["DEF-002"]
    assert report.defects_detected == 3
    assert any("branche adulte" in f for f in parts["analyzer"].feedbacks)
    assert any("branche adulte" in f for f in parts["generator"].feedbacks)


def test_indication_conservee_apres_un_echec():
    orch, parts = build(verdicts=[ValidationVerdict.REJECTED, ValidationVerdict.ACCEPTED],
                        select_defects=lambda c, p: {"DEF-001": "indice humain"})
    orch.run("x")
    assert len(parts["generator"].feedbacks) == 2
    assert all("indice humain" in f for f in parts["generator"].feedbacks)
    assert "REJECTED" in parts["generator"].feedbacks[1] or len(parts["generator"].feedbacks[1]) > len("indice humain")


def test_aucune_selection_donne_un_rapport_propre():
    orch, _ = build(n_defects=2, select_defects=lambda c, p: {})
    report = orch.run("x")
    assert report.outcomes == [] and "sélectionné" in report.message
    assert report.status == PipelineStatus.COMPLETED


def test_repli_sur_la_preselection_si_le_point_de_controle_echoue_ou_repond_none():
    def boom(c, p):
        raise RuntimeError("UI morte")

    for fn in (boom, lambda c, p: None):
        orch, _ = build(n_defects=3, max_defects=2, select_defects=fn)
        report = orch.run("x")
        assert [o.defect.id for o in report.outcomes] == ["DEF-001", "DEF-002"]


def test_le_temps_de_reflexion_humain_n_entame_pas_le_budget():
    def slow_human(c, p):
        time.sleep(1.5)
        return {c[0].id: ""}

    orch, _ = build(select_defects=slow_human, pipeline_timeout=1)
    report = orch.run("x")
    assert report.outcomes[0].status == DefectStatus.FIXED


# ---------------- point de contrôle humain (API) ----------------

def make_api(tmp_path=None, review_timeout=30, **kw):
    settings.API_KEY = ""

    def factory(on_event=None, **options):
        orch, _ = build(n_defects=3, on_event=on_event, **options)
        return orch

    mgr = JobManager(factory=factory, store_dir=str(tmp_path) if tmp_path else "", review_timeout=review_timeout, **kw)
    return mgr, TestClient(create_app(mgr))


URL = {"repo_url": "https://github.com/octo/demo"}


def test_api_pause_selection_puis_reprise(monkeypatch):
    monkeypatch.setattr(settings, "PRESELECT_MAX", 10)   # les 3 défauts présélectionnés (limite testée ailleurs)
    mgr, client = make_api()
    job_id = client.post("/analyze", json={**URL, "review_defects": True}).json()["job_id"]
    assert wait_for(lambda: client.get(f"/status/{job_id}").json()["status"] == "awaiting_review")
    data = client.get(f"/jobs/{job_id}/candidates").json()
    assert data["awaiting_review"] and len(data["candidates"]) == 3
    assert all(c["preselected"] for c in data["candidates"])

    # défaut inconnu refusé
    assert client.post(f"/jobs/{job_id}/selection", json={"selected": [{"defect_id": "DEF-999"}]}).status_code == 409
    r = client.post(f"/jobs/{job_id}/selection", json={"selected": [{"defect_id": "DEF-003", "hint": "vérifie l'âge"}]})
    assert r.status_code == 200
    assert wait_for(lambda: mgr.get(job_id).done)
    res = client.get(f"/results/{job_id}").json()
    assert [o["defect"]["id"] for o in res["outcomes"]] == ["DEF-003"]
    # on ne peut plus sélectionner une fois reprise
    assert client.post(f"/jobs/{job_id}/selection", json={"selected": []}).status_code == 409


def test_api_sans_review_aucune_pause():
    mgr, client = make_api()
    job_id = client.post("/analyze", json=URL).json()["job_id"]
    assert wait_for(lambda: mgr.get(job_id).done)
    assert len(client.get(f"/results/{job_id}").json()["outcomes"]) == 3


def test_api_delai_depasse_applique_la_preselection():
    mgr, client = make_api(review_timeout=1)
    job_id = client.post("/analyze", json={**URL, "review_defects": True, "max_defects": 2}).json()["job_id"]
    assert wait_for(lambda: mgr.get(job_id).done, 15)
    assert len(client.get(f"/results/{job_id}").json()["outcomes"]) == 2


def test_api_annulation_pendant_la_pause():
    mgr, client = make_api()
    job_id = client.post("/analyze", json={**URL, "review_defects": True}).json()["job_id"]
    assert wait_for(lambda: mgr.get(job_id).status == JobStatus.AWAITING_REVIEW)
    client.post(f"/jobs/{job_id}/cancel")
    assert wait_for(lambda: mgr.get(job_id).done)
    assert mgr.get(job_id).report.status == PipelineStatus.PARTIAL


# ---------------- persistance ----------------

def test_resultats_et_decisions_survivent_a_un_redemarrage(tmp_path):
    mgr, client = make_api(tmp_path)
    job_id = client.post("/analyze", json=URL).json()["job_id"]
    assert wait_for(lambda: mgr.get(job_id).done)
    r = client.post(f"/results/{job_id}/decisions",
                    json={"defect_id": "DEF-001", "decision": "accepted", "comment": "ok"})
    assert r.status_code == 200

    mgr2, client2 = make_api(tmp_path)          # « redémarrage » : nouveau gestionnaire, même dossier
    job = mgr2.get(job_id)
    assert job is not None and job.status == JobStatus.COMPLETED
    res = client2.get(f"/results/{job_id}").json()
    assert len(res["outcomes"]) == 3
    assert res["outcomes"][0]["decision"]["decision"] == "accepted"
    assert client2.get(f"/results/{job_id}/patches.diff").status_code == 200


def test_fichier_sauvegarde_corrompu_ignore(tmp_path):
    (tmp_path / "bad.json").write_text("{pas du json", encoding="utf-8")
    mgr, _ = make_api(tmp_path)
    assert mgr.list() == []


# ---------------- mémoire négative (CdC §7.2) ----------------

def test_memoire_negative_rejets_identifies_et_separes_des_corrections_validees(tmp_path):
    from rag.dynamic_memory import DynamicRepairMemory
    from test_us08_pipeline import make_candidate, FakeAnalyzer, FakeGenerator, GOOD

    mem = DynamicRepairMemory(persist_dir=str(tmp_path), collection_name="t_mem")
    cand, analysis = make_candidate(), FakeAnalyzer().analyze(make_candidate())
    patch = FakeGenerator([GOOD]).generate(cand, analysis, "x")
    rid = mem.record_rejection(cand, analysis, patch, "REJECTED : le test rouge reste rouge")
    assert rid.startswith("REJ-") and mem.count_rejected() == 1
    assert mem.count() == 0                                     # JAMAIS mélangé aux corrections certifiées
    assert mem.record_rejection(cand, analysis, patch, "autre raison") == rid and mem.count_rejected() == 1
    found = mem.retrieve_rejections(cand, analysis)
    assert found and found[0]["status"] == "REJECTED"
    block = DynamicRepairMemory.format_rejections_for_prompt(found)
    assert "DÉJÀ REFUSÉE" in block and "Ne reproposer PAS" in block
    assert DynamicRepairMemory.format_rejections_for_prompt([]) == ""


def test_l_orchestrateur_memorise_les_rejets_et_pas_les_succes_comme_rejets():
    from test_us08_pipeline import FakeMemory, build

    class Mem(FakeMemory):
        def __init__(self):
            super().__init__()
            self.rejections = []

        def record_rejection(self, candidate, analysis, patch, reason, repo_url=""):
            self.rejections.append((patch.patch_id, reason))
            return "REJ-x"

    mem = Mem()
    orch, _ = build(verdicts=[ValidationVerdict.REJECTED, ValidationVerdict.ACCEPTED])
    orch.memory = mem
    report = orch.run("x")
    assert report.outcomes[0].status == DefectStatus.FIXED
    assert [pid for pid, _ in mem.rejections] == ["PATCH-001.1"]     # le 1er essai refusé est mémorisé
    assert mem.recorded == ["PATCH-001.2"]                           # seul le 2e est une correction validée
