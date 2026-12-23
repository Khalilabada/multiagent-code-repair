"""US28 : ne plus perdre de temps (moteurs en panne, modèle local surchargé, style envoyé à l'IA) et le dire honnêtement."""

import sys
import threading
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.config import settings
from core.schemas import DefectCandidate, DefectType, DetectionSource
from llm.connectors import CloudConnector, ConnectorResult
from llm.llm_router import LLMRouter
from repair.patch_guards import is_tool_only, ruff_style_fix


def _style(rule, line):
    return DefectCandidate(id="DEF-001", language="python", file_path="m.py", line_start=line, line_end=line,
                           code_snippet="x", defect_type=DefectType.STYLE_VIOLATION, linter_rule=rule, description="d",
                           evidence="e", confidence=0.9, detection_source=DetectionSource.LINTER)


def test_un_seul_appel_local_a_la_fois(monkeypatch):
    active, peak = [], []

    def slow(messages, temperature):
        active.append(1)
        peak.append(len(active))
        time.sleep(0.05)
        active.pop()
        return ConnectorResult(content="[]", model="m")

    router = LLMRouter(task="detection", policy="local_only")
    monkeypatch.setattr(router.local, "chat", slow)
    threads = [threading.Thread(target=router.chat, args=("x",)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(peak) == 4 and max(peak) == 1


def test_moteur_en_panne_ecarte_de_plus_en_plus_longtemps(monkeypatch):
    router = LLMRouter(task="detection", policy="local_only")
    calls = []
    monkeypatch.setattr(router.local, "chat", lambda *a: calls.append(1) or ConnectorResult(error="timeout"))
    for _ in range(4):
        router.chat("x")
    assert len(calls) == 2                       # deux pannes de suite : pause, plus d'attente de 120 s
    router._STATS.clear()
    router._note(router.local, ConnectorResult(error="timeout"))
    pauses = [router._pause(router.local)]
    for _ in range(6):
        router._note(router.local, ConnectorResult(error="timeout"))
        pauses.append(router._pause(router.local))
    assert pauses[:3] == [router.cooldown, router.cooldown * 2, router.cooldown * 4] and pauses[-1] == 900
    router._note(router.local, ConnectorResult(content="ok"))
    assert router._pause(router.local) == router.cooldown


@pytest.mark.parametrize("url, coupee", [("https://openrouter.ai/api/v1/x", True), ("https://api.groq.com/x", False)])
def test_reflexion_coupee_seulement_sur_openrouter(monkeypatch, url, coupee):
    import llm.connectors as mod
    sent = {}
    fake = SimpleNamespace(post=lambda u, headers, json, timeout: sent.update(json) or SimpleNamespace(
        status_code=200, json=lambda: {"choices": [{"message": {"content": "[]"}}]}))
    monkeypatch.setattr(mod, "_http", lambda cls: fake)
    assert CloudConnector("n", url, "k", "m").chat([{"role": "user", "content": "x"}]).ok
    assert ("reasoning" in sent) is coupee


def test_ruff_corrige_la_ligne_signalee_et_elle_seule():
    long_call = "resultat = fonction(" + ", ".join(f"argument_numero_{i}" for i in range(8)) + ")"
    source = f"x  =  1\n{long_call}\n"
    search, replace = ruff_style_fix(source, "E501", 2)
    assert search == long_call and max(map(len, replace.split("\n"))) <= 88
    assert ruff_style_fix("import os\nimport sys\nprint(sys)\n", "F401", 1)[0] == "import os"
    assert ruff_style_fix("# " + "mot " * 40 + "\n", "E501", 1) is None        # commentaire : Ruff ne coupe pas


def test_mise_en_forme_sans_aucun_appel_ia(tmp_path):
    from repair.defect_analyzer import DefectAnalyzer
    from repair.patch_generator import PatchGenerator

    class NoLLM:
        use_cloud, cloud_model, ollama_model = False, "", ""

        def chat(self, *a, **k):
            pytest.fail("appel IA pour du style")

    rag = SimpleNamespace(retrieve=lambda **k: [], format_context_for_prompt=lambda docs: "")
    assert is_tool_only(_style("E501", 1)) and not is_tool_only(_style("E722", 1)) and not is_tool_only(_style("E711", 1))
    for source, fixed in (("y = f(" + ", ".join(["valeur_longue"] * 9) + ")\n", True), ("# " + "mot " * 40 + "\n", False)):
        c = _style("E501", 1)
        analysis = DefectAnalyzer(retriever=rag, router=NoLLM()).analyze(c)
        patch = PatchGenerator(retriever=rag, router=NoLLM(), memory=None).generate(
            candidate=c, analysis=analysis, source_code=source, patch_index=1, fixed_test="")
        assert (patch is not None) is fixed
        if fixed:
            assert "Ruff" in patch.model_used and patch.is_syntax_valid and not patch.static_issues


def test_couverture_ne_compte_que_les_reponses_recues(tmp_path, monkeypatch):
    """Cas réel (click) : « 120 morceaux lus » alors que 9 seulement avaient reçu une réponse."""
    from orchestrator.orchestrator import RepairOrchestrator
    note = RepairOrchestrator._coverage_note(20, 176, Counter({"aucune réponse": 11, "m": 9}), late=100)
    assert "9 morceau(x) de code lu(s) sur 176" in note and "100 non lu(s) faute de temps" in note
    assert "11 sans réponse" in note and "les 56 jugés" in note


def test_budget_de_detection_epuise_puis_annonce(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us21_detection_par_fonction import _module, _orch
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 300)
    monkeypatch.setattr(settings, "DETECT_BUDGET", 1)
    orch, profile, seen = _orch(tmp_path, {"m.py": _module(20)})
    original = orch.detector.detect_in_code
    monkeypatch.setattr(orch.detector, "detect_in_code", lambda **k: time.sleep(0.6) or original(**k), raising=False)
    orch._detect(str(tmp_path), profile)
    assert 1 <= len(seen) <= 2 and "faute de temps" in orch.detection_coverage


def test_meme_code_meme_verdict_du_tri(tmp_path, monkeypatch):
    """Cas réel (Jarvis) : deux défauts jugés bruit la veille étaient réparés le lendemain."""
    from analyzer.defect_triage import DefectTriager
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "ws"))
    answers = iter(["NOISE", "REAL"])
    router = SimpleNamespace(chat=lambda prompt: (
        '{"verdicts": [{"id": "DEF-001", "verdict": "%s", "reason": "r"}]}' % next(answers), "openai/gpt-oss-120b [Cloud]"))
    bug = _style("F821", 1).model_copy(update={"defect_type": DefectType.RUNTIME_ERROR})
    verdicts = [DefectTriager(router=router).triage(str(tmp_path), [bug])[0].triage_verdict for _ in range(2)]
    assert verdicts == ["NOISE", "NOISE"]


# ---------------- double lecture : modèles rapides + modèles forts ----------------

def test_routeur_fort_reprend_les_cles_gemini_et_ne_se_replie_pas(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "cle-1")
    monkeypatch.setattr(settings, "CLOUD3_API_KEY", "cle-2")
    monkeypatch.setattr(settings, "CLOUD3_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
    monkeypatch.setattr(settings, "CLOUD3_MODEL", "gemini-3.5-flash-lite")
    for other in ("CLOUD4_API_KEY", "CLOUD5_API_KEY", "CLOUD6_API_KEY", "CLOUD2_API_KEY"):
        monkeypatch.setattr(settings, other, "")
    monkeypatch.setattr(settings, "DETECT_STRONG_MODELS", "fort-a,fort-b")
    router = LLMRouter(task="strong_detection")
    assert {(c.model, c.api_key) for c in router.cloud} == {(m, k) for m in ("fort-a", "fort-b") for k in ("cle-1", "cle-2")}
    # « éditeur/modèle » passe par OpenRouter, jamais par la clé Gemini
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "cle-or")
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "m/rapide")
    monkeypatch.setattr(settings, "DETECT_STRONG_MODELS", "fort-a,nvidia/fort-c:free")
    assert {(c.model, "openrouter" in c.url) for c in LLMRouter(task="strong_detection").cloud} == {
        ("fort-a", False), ("nvidia/fort-c:free", True)}
    assert all((c.timeout, c.max_attempts) == (60, 1) for c in router.cloud) and router.tier_order() == ["cloud_preferred"]
    assert not any("fort" in c.model for c in LLMRouter(task="patch").cloud)       # quota fort réservé à la détection


def test_double_lecture_garde_les_bugs_des_deux_modeles(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us21_detection_par_fonction import _orch
    orch, profile, _ = _orch(tmp_path, {"m.py": "def f(x):\n    return x\n"})
    bug = _style("LLM_DETECT", 2)
    monkeypatch.setattr(orch.detector, "detect_in_code", lambda **k: [bug], raising=False)
    strong_bug = bug.model_copy(update={"description": "vu seulement par le modèle fort"})
    orch.strong_detector = SimpleNamespace(sources=Counter({"fort": 1}), detect_in_code=lambda **k: [strong_bug])
    found = orch._detect(str(tmp_path), profile)
    assert [d.description for d in found] == ["d", "vu seulement par le modèle fort"]
    assert "Relecture par un modèle fort : 1 morceau" in orch.detection_coverage


def test_modele_fort_epuise_n_est_plus_appele(tmp_path, monkeypatch):
    """Cas réel (schedule 49eb12a2) : quota du jour épuisé, 32 appels refusés pour rien."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us21_detection_par_fonction import _orch
    orch, profile, _ = _orch(tmp_path, {f"m{i}.py": f"def f{i}(x):\n    return x\n" for i in range(30)})
    strong = SimpleNamespace(sources=Counter({"aucune réponse": 3}))
    orch.strong_detector = strong
    asked = []
    strong.detect_in_code = lambda **k: asked.append(1) or []
    orch._detect(str(tmp_path), profile)
    assert asked == [] and "quota sans doute épuisé" in orch.detection_coverage
    strong.sources = Counter({"aucune réponse": 3, "gemini": 1})   # il répond parfois : on continue
    orch._detect(str(tmp_path), profile)
    assert len(asked) == 30


def test_modele_fort_raisonne_avant_de_conclure(tmp_path, monkeypatch):
    from analyzer.llm_detector import LLMDetector
    monkeypatch.setattr(settings, "DETECT_CACHE", False)
    asked = []
    answer = ('RAISONNEMENT\nf([]) donne [], attendu [{"x": 1}]\n\nJSON\n[{"line_start": 2, "line_end": 2, '
              '"code_snippet": "return x", "defect_type": "LOGIC_ERROR", "description": "vrai JSON", "evidence": "e", "confidence": 0.9}]')

    def chat(prompt, **k):
        asked.append((prompt, k))
        return answer, "fort"
    strong = LLMDetector(retriever=object(), router=SimpleNamespace(task="strong_detection", use_cloud=True, cloud_model="m",
                                                                     ollama_model="m", chat=chat))
    assert [d.description for d in strong.detect_in_code("m.py", "def f(x):\n    return x\n")] == ["vrai JSON"]
    assert "RAISONNEMENT" in asked[0][0] and "UNIQUEMENT avec un tableau" not in asked[0][0] and "JSON" not in asked[0][1]["system_prompt"]


def test_cache_separe_pour_les_deux_lectures(tmp_path, monkeypatch):
    from analyzer.llm_detector import LLMDetector
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))

    def detector(task, source):
        return LLMDetector(retriever=object(), router=SimpleNamespace(
            task=task, use_cloud=True, cloud_model="m", ollama_model="m", chat=lambda prompt, **k: ("[]", source)))

    fast, strong = detector("detection", "openai/gpt-oss-120b"), detector("strong_detection", "gemini-4-helium")
    for d in (fast, strong, strong):
        d.detect_in_code("m.py", "x = 1\n")
    assert strong.sources == {"gemini-4-helium": 1, "cache": 1}   # la réponse rapide n'a pas empêché la relecture


def test_rag_se_tait_quand_aucune_fiche_ne_correspond(tmp_path):
    from rag.retriever import StaticRAGRetriever
    rag = StaticRAGRetriever(persist_dir=str(tmp_path / "kb"))
    rag.collection = SimpleNamespace(count=lambda: 3, get=lambda: {
        "ids": ["A", "B", "C"], "metadatas": [{"language": "python"}, {"language": "python"}, {"language": "java"}],
        "documents": ["Requête HTTP sans timeout : le programme bloque", "Usage de eval sur une saisie", "timeout HTTP en Java"]})
    import rag.retriever as mod
    assert [d["id"] for d in rag.retrieve("division par zéro sur une liste vide", "python")] == []
    keep, mod.MIN_SCORE = mod.MIN_SCORE, 0.5   # base minuscule : les scores y sont plus petits
    try:
        assert [d["id"] for d in rag.retrieve("requête http bloquée, pas de timeout", "python")] == ["A"]
    finally:
        mod.MIN_SCORE = keep


def test_base_rag_neuve_remplie_seule_et_regle_ruff_reconnue(tmp_path, monkeypatch):
    from core.config import settings
    from rag.corpus_loader import CorpusLoader
    from rag.indexer import StaticRAGIndexer
    from rag.retriever import StaticRAGRetriever
    monkeypatch.setattr(settings, "CHROMA_PERSIST_DIR", str(tmp_path / "neuve"))   # PC neuf : dossier absent
    rag = StaticRAGRetriever()
    assert rag.collection.count() == len(CorpusLoader().load_all()) > 0
    assert StaticRAGIndexer().index_all_from_loader() == 0   # rien à refaire au lancement suivant
    found = rag.retrieve("B006 Do not use mutable data structures for argument defaults", "python")
    assert found[0]["id"] == "KB-PY-001"   # message Ruff anglais, fiche française
    assert rag.retrieve("renvoie None", "python") == []   # None de Python, pas « fiche sans règle »
    rag.collection.update(ids=["KB-PY-001"], embeddings=[[0.0] * 384], documents=["ancienne version"])
    assert StaticRAGIndexer().index_all_from_loader() == 1   # fiche modifiée : réindexée


def test_modeles_forts_muets_n_allongent_pas_l_analyse(monkeypatch):
    """Cas réel (schedule) : 27 appels forts sur 31 sans réponse, la détection les attendait 255 s."""
    monkeypatch.setattr(LLMRouter, "_UNTIL", {})
    monkeypatch.setattr(LLMRouter, "_STATS", {})
    router = LLMRouter(task="strong_detection")
    asked = []

    def silent(name):
        return SimpleNamespace(url="u", api_key=name, model=name, label=name, name=name, until=0.0, fast_fail=False,
                               chat=lambda *a: asked.append(name) or setattr(router, "deadline", 0.0) or SimpleNamespace(
                                   ok=False, content=None, retry_after=None, latency_s=60, tokens_in=0, tokens_out=0, estimated=False))
    router.cloud = [silent("a"), silent("b"), silent("c")]
    assert router.chat("x")[0] is None and asked == ["a"]   # délai dépassé pendant le 1er appel : les autres clés ne sont pas essayées
    assert router.chat("x")[0] is None and asked == ["a"]


def test_appel_fort_en_cours_abandonne_a_la_fin_du_budget(tmp_path, monkeypatch):
    """Cas réel : 15 morceaux déjà en cache, et pourtant 166 s de détection puis 198 s de tri à attendre des modèles muets."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_us21_detection_par_fonction import _orch
    from analyzer.defect_triage import DefectTriager
    monkeypatch.setattr(settings, "STRONG_BUDGET", 0.3)
    monkeypatch.setattr(settings, "DETECT_CACHE", False)
    orch, profile, _ = _orch(tmp_path, {"m.py": "def f(x):\n    return x\n"})
    bug = _style("LLM_DETECT", 2)
    monkeypatch.setattr(orch.detector, "detect_in_code", lambda **k: [bug], raising=False)
    orch.strong_detector = SimpleNamespace(sources=Counter(), detect_in_code=lambda **k: time.sleep(3) or [])
    start = time.monotonic()
    assert len(orch._detect(str(tmp_path), profile)) == 1
    detection = time.monotonic() - start

    fast = SimpleNamespace(chat=lambda prompt: ('{"verdicts": [{"id": "DEF-001", "verdict": "REAL", "reason": "r"}]}', "rapide"))
    silent = SimpleNamespace(chat=lambda prompt: time.sleep(3) or (None, ""))
    start = time.monotonic()
    judged = DefectTriager(router=fast, strong_router=silent).triage(
        str(tmp_path), [_style("F821", 1).model_copy(update={"defect_type": DefectType.RUNTIME_ERROR})])
    assert judged[0].triage_verdict == "REAL"   # le modèle rapide a pris le relais
    assert detection < 2.5 and time.monotonic() - start < 2.5


def test_rag_trouve_la_fiche_en_francais_et_en_anglais(tmp_path, monkeypatch):
    """Cas réel : 9 défauts sur 63 seulement recevaient une fiche, le code et les mots absents des fiches noyaient la question."""
    from benchmark.rag_quiz import score
    from rag.retriever import StaticRAGRetriever
    monkeypatch.setattr(settings, "CHROMA_PERSIST_DIR", str(tmp_path / "kb"))
    rag = StaticRAGRetriever()
    result = score(lambda q: [d["id"] for d in rag.retrieve(f"LLM_DETECT {q}", "python", 2)])
    assert result["bonne_fiche_dans_les_2"] >= 0.7 * result["questions"], result
    assert result["fiche_hors_sujet_donnee"] <= 0.2 * result["sans_fiche"], result


def test_la_detection_garde_des_demandes_pour_la_reparation(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(LLMRouter, "_LEFT", {})
    monkeypatch.setattr(LLMRouter, "_UNTIL", {})
    monkeypatch.setattr(LLMRouter, "_STATS", {})

    def conn(name, left):
        return SimpleNamespace(label=name, name=name, model=name, url=name, api_key="k", until=0.0, fast_fail=False,
                               chat=lambda *a: ConnectorResult(content="[]", requests_left=left))

    def ask(task):
        router = LLMRouter(task=task)
        router.cloud = [conn("gpt-oss-120b", settings.QUOTA_RESERVE), conn("gemini-3.5-flash-lite", None)]
        return router._try_cloud([], 0.1)[1]
    assert ask("detection") == "gpt-oss-120b"            # quota encore inconnu
    assert ask("detection") == "gemini-3.5-flash-lite"   # réserve atteinte : l'autre modèle prend la suite
    assert ask("patch") == "gpt-oss-120b"                # la réparation y a toujours droit
