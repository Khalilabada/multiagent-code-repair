"""Étape 4 (A3.3) : détection LLM par fonction, couverture de tout le fichier, budget aux morceaux risqués."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from analyzer.code_units import risk_score, split_units


def _module(n_funcs: int, body_lines: int = 12) -> str:
    out = ['"""Module."""\nimport os\n\n']
    for i in range(n_funcs):
        out.append(f"def f{i}(x):\n" + "".join(f"    y{j} = x + {j}\n" for j in range(body_lines)) + "    return y0\n\n\n")
    return "".join(out)


def test_decoupage_sans_perte_et_aligne_sur_les_fonctions():
    code = _module(40)
    chunks = split_units(code, 800)
    assert len(chunks) > 1
    assert "".join(t for _, t in chunks) == code                     # rien n'est perdu ni dupliqué
    lines = code.splitlines()
    for offset, text in chunks[1:]:
        assert lines[offset].startswith("def ")                      # chaque morceau commence sur une fonction
    for offset, text in chunks:
        assert text.splitlines()[0] == lines[offset]                 # décalage exact (numéros de ligne justes)


def test_methodes_d_une_grosse_classe_et_code_invalide():
    code = "class A:\n" + "".join(
        f"    def m{i}(self):\n" + "".join(f"        v{j} = {j}\n" for j in range(15)) + "        return 1\n\n"
        for i in range(20))
    chunks = split_units(code, 600)
    assert len(chunks) > 3 and "".join(t for _, t in chunks) == code
    broken = "def f(:\n" + "x = 1\n" * 500
    assert "".join(t for _, t in split_units(broken, 300)) == broken     # repli par lignes


def test_risque_ignore_les_docstrings_et_compte_les_bornes():
    doc = 'def f(x):\n    """\n    >>> f(1) > 0\n    >>> f(2) >= 1\n    """\n    return x\n'
    logic = "def g(x, key=None):\n    for e in map(key, x) if key else x:\n        if len(x) >= 2 ** e:\n            return e - 1\n"
    assert risk_score(logic) > risk_score(doc)


def _orch(tmp_path, files: dict[str, str], static=()):
    from orchestrator.orchestrator import RepairOrchestrator
    for name, code in files.items():
        (tmp_path / name).write_text(code, encoding="utf-8")
    seen = []

    class Det:
        def detect_in_code(self, file_path, code, language, static_signals, file_context=""):
            seen.append((file_path, code))
            return []

    class Filt:
        def filter_and_score(self, candidates, static_candidates, llm_candidates):
            return llm_candidates

    orch = RepairOrchestrator(detector=Det(), defect_filter=Filt(),
                              static_analyzer=SimpleNamespace(analyze=lambda p, language: list(static)),
                              validate=False)
    orch._deadline = time.time() + 60
    return orch, SimpleNamespace(detected_language="python", source_files=list(files)), seen


def test_tout_le_fichier_est_lu_meme_au_dela_de_30_ko(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 0)
    code = _module(500) + "def cible(x):\n    return x[len(x)]\n"      # bug tout à la fin d'un fichier de ~150 Ko
    assert len(code) > 100_000
    orch, profile, seen = _orch(tmp_path, {"gros.py": code})
    orch._detect(str(tmp_path), profile)
    assert any("def cible" in c for _, c in seen)


def test_budget_va_aux_morceaux_signales_puis_risques(tmp_path, monkeypatch):
    from core.schemas import DefectCandidate, DefectType
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 2)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 400)
    plain = "".join(f"def p{i}(a):\n" + "    b = a\n" * 30 + "    return b\n\n" for i in range(6))
    risky = "def risque(x, key=None):\n" + "    if len(x) >= 2 ** 3 or key is None:\n        return x[-1] - 1\n" * 4
    flagged_line = plain.count("\n") + 2
    code = plain + risky + "def signale(a):\n    return a\n"
    static = [DefectCandidate(id="DEF-PY-001", language="python", file_path="m.py", line_start=code.count("\n"),
                              line_end=code.count("\n"), code_snippet="return a", defect_type=DefectType.LOGIC_ERROR,
                              linter_rule="F821", description="x", evidence="x", confidence=0.9)]
    orch, profile, seen = _orch(tmp_path, {"m.py": code}, static)
    orch._detect(str(tmp_path), profile)
    assert len(seen) == 2 and flagged_line
    joined = "".join(c for _, c in seen)
    assert "def signale" in joined and "def risque" in joined           # le code banal attend


def test_detection_essaie_d_abord_les_modeles_qui_trouvent(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b,flash-lite")

    def conn(model):
        return SimpleNamespace(url="u-" + model, model=model, label=model, name=model, until=0.0, fast_fail=False)

    r = LLMRouter(task="detection")
    r.cloud = [conn("qwen3.8-27b"), conn("gemini-3.5-flash-lite"), conn("openai/gpt-oss-120b")]
    assert [c.model for c in r._ordered_cloud()] == ["openai/gpt-oss-120b", "gemini-3.5-flash-lite", "qwen3.8-27b"]
    r.task = "patch"                                                     # les autres tâches ne changent pas
    assert [c.model for c in r._ordered_cloud()][0] == "qwen3.8-27b"


# ---------------- cache de détection ----------------

def _detector_counting(answer, source):
    from analyzer.llm_detector import LLMDetector
    calls = []

    class Router:
        use_cloud, cloud_model, ollama_model = True, "m", "m"

        def chat(self, prompt, **kw):
            calls.append(prompt)
            return answer, source

    return LLMDetector(router=Router()), calls


BUG = '[{"line_start": 2, "line_end": 2, "code_snippet": "return a / b", "defect_type": "RUNTIME_ERROR", ' \
      '"description": "division par zéro si b vaut 0", "evidence": "b non vérifié", "confidence": 0.9}]'
CODE = "def ratio(a, b):\n    return a / b\n"


def test_cache_meme_code_un_seul_appel_llm(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    det, calls = _detector_counting(BUG, "openai/gpt-oss-120b [Cloud]")   # seul un modèle préféré est mis en cache
    first = det.detect_in_code("m.py", CODE)
    second = det.detect_in_code("m.py", CODE)
    assert len(calls) == 1 and len(first) == len(second) == 1
    assert second[0].line_start == first[0].line_start
    det.detect_in_code("m.py", CODE.replace("a / b", "a // b"))      # code modifié : le LLM est rappelé
    assert len(calls) == 2


def test_cache_ne_garde_pas_le_silence_d_un_modele_faible(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    weak, calls = _detector_counting("[]", "qwen3.8-27b [Cloud]")
    weak.detect_in_code("m.py", CODE)
    weak.detect_in_code("m.py", CODE)
    assert len(calls) == 2                                            # « rien » d'un modèle faible : jamais gardé
    strong, calls2 = _detector_counting("[]", "openai/gpt-oss-120b [Cloud]")
    strong.detect_in_code("m.py", CODE)
    strong.detect_in_code("m.py", CODE)
    assert len(calls2) == 1                                           # « rien » d'un bon modèle : gardé


def test_cache_expire_et_desactivable(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(settings, "DETECT_CACHE", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    det, calls = _detector_counting(BUG, "openai/gpt-oss-120b [Cloud]")
    det.detect_in_code("m.py", CODE)
    (entry,) = (tmp_path / ".detect_cache").glob("*.json")
    data = json.loads(entry.read_text(encoding="utf-8"))
    data["at"] -= (settings.DETECT_CACHE_DAYS + 1) * 86400
    entry.write_text(json.dumps(data), encoding="utf-8")
    det.detect_in_code("m.py", CODE)
    assert len(calls) == 2                                            # expiré : rappel du LLM
    monkeypatch.setattr(settings, "DETECT_CACHE", False)
    det.detect_in_code("m.py", CODE)
    assert len(calls) == 3


# ---------------- détection économe : modèle local en secours, rapport honnête ----------------

def test_detection_bon_cloud_puis_local_puis_cloud_faible(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    monkeypatch.setattr(settings, "ROUTING_POLICY", "quality")
    order = []

    class Conn:
        def __init__(self, model, ok):
            self.url, self.model, self.label, self.name = "u-" + model, model, model, f"{model} [Cloud]"
            self.until, self.fast_fail, self.ok, self.api_key = 0.0, False, ok, "k"

        def chat(self, messages, temperature):
            order.append(self.model)
            return SimpleNamespace(ok=self.ok, content="[]" if self.ok else None, latency_s=0.1, tokens_in=1,
                                   tokens_out=1, estimated=False, error="", status=200 if self.ok else 429)

    class Local:
        model, name = "qwen2.5-coder:7b", "qwen2.5-coder:7b [Ollama]"

        def chat(self, messages, temperature):
            order.append("local")
            return SimpleNamespace(ok=True, content="[]", latency_s=1.0, tokens_in=1, tokens_out=1,
                                   estimated=False, error="", status=200)

    r = LLMRouter(task="detection")
    r.cloud, r.local, r.use_cloud = [Conn("qwen3.8-27b", True), Conn("openai/gpt-oss-120b", False)], Local(), True
    raw, source = r.chat("p")
    assert order == ["openai/gpt-oss-120b", "local"] and source.endswith("[Ollama]")   # qwen cloud jamais atteint
    assert r.tier_order() == ["cloud_preferred", "local", "cloud_others"]
    r.task = "patch"
    assert r.tier_order() == ["cloud", "local"]                                        # autres tâches inchangées


def test_delai_annonce_par_le_fournisseur_est_lu():
    from llm.connectors import announced_wait
    assert announced_wait({"retry-after": "7"}, "") == 7.0
    groq_min = "Rate limit reached ... tokens per minute (TPM) ... Please try again in 14.6925s. Need more tokens?"
    assert abs(announced_wait({}, groq_min) - 14.6925) < 1e-6
    groq_day = "tokens per day (TPD): Limit 200000 ... Please try again in 15m10.22s."
    assert abs(announced_wait({}, groq_day) - 910.22) < 1e-6
    assert announced_wait({}, 'Please try again in 1h2m3s') == 3723.0
    assert announced_wait({}, '{"details": [{"retryDelay": "40s"}]}') == 40.0
    assert announced_wait({}, "quota exceeded") is None


def _detect_router(monkeypatch, replies):
    """Routeur de détection avec un modèle préféré qui renvoie tour à tour les réponses données."""
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "DETECT_PREFERRED_MODELS", "gpt-oss-120b")
    monkeypatch.setattr(settings, "ROUTING_POLICY", "quality")
    monkeypatch.setattr(settings, "DETECT_MAX_WAIT", 30)
    calls, slept = [], []

    class Conn:
        url, model, label, name, api_key = "u", "openai/gpt-oss-120b", "groq", "gpt-oss [Cloud]", "k"
        until, fast_fail = 0.0, False

        def chat(self, messages, temperature):
            calls.append("groq")
            ok, wait = replies.pop(0)
            return SimpleNamespace(ok=ok, content='[{"bug": 1}]' if ok else None, latency_s=0.1, tokens_in=1,
                                   tokens_out=1, estimated=False, error="", status=200 if ok else 429,
                                   retry_after=wait)

    class Local:
        model, name = "qwen2.5-coder:7b", "qwen [Ollama]"

        def chat(self, messages, temperature):
            calls.append("local")
            return SimpleNamespace(ok=True, content="[]", latency_s=1.0, tokens_in=1, tokens_out=1,
                                   estimated=False, error="", status=200)

    r = LLMRouter(task="detection")
    r.cloud, r.local, r.use_cloud = [Conn()], Local(), True

    def fake_sleep(s):
        slept.append(s)
        r.cloud[0].until = 0.0   # le temps « passe » : la pause du connecteur...
        LLMRouter._UNTIL.clear()  # ... et la pause partagée entre agents expirent

    r._sleep = fake_sleep
    return r, calls, slept


def test_limite_par_minute_on_attend_le_bon_modele(monkeypatch):
    r, calls, slept = _detect_router(monkeypatch, [(False, 14.7), (True, None)])
    raw, source = r.chat("p")
    assert calls == ["groq", "groq"] and source.endswith("[Cloud]")   # pas de repli sur le modèle faible
    assert len(slept) == 1 and 14 < slept[0] < 16


def test_quota_du_jour_on_passe_au_secours_sans_attendre(monkeypatch):
    r, calls, slept = _detect_router(monkeypatch, [(False, 910.0)])
    raw, source = r.chat("p")
    assert calls == ["groq", "local"] and slept == []
    assert r.cloud[0].until - time.monotonic() > 800                # pause = délai annoncé, pas 60 s


def test_attente_bornee_meme_si_le_modele_reste_limite(monkeypatch):
    monkeypatch.setattr(settings, "DETECT_WAIT_ROUNDS", 2)
    r, calls, slept = _detect_router(monkeypatch, [(False, 5.0)] * 3)
    raw, source = r.chat("p")
    assert calls == ["groq", "groq", "groq", "local"] and len(slept) == 2


def test_ollama_garde_le_modele_charge(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "OLLAMA_KEEP_ALIVE", "30m")
    assert LLMRouter(task="analysis").local.keep_alive == "30m"


def test_modele_local_de_detection_plus_capable(monkeypatch):
    from llm.llm_router import LLMRouter
    monkeypatch.setattr(settings, "OLLAMA_MODEL_LIGHT", "qwen2.5-coder:3b")
    monkeypatch.setattr(settings, "OLLAMA_DETECT_MODEL", "qwen2.5-coder:7b")
    assert LLMRouter(task="detection").local.model == "qwen2.5-coder:7b"
    assert LLMRouter(task="analysis").local.model == "qwen2.5-coder:3b"


def test_rapport_dit_combien_de_morceaux_lus_et_qui_a_repondu(tmp_path, monkeypatch):
    from collections import Counter
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 3)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 300)
    orch, profile, seen = _orch(tmp_path, {"m.py": _module(30)})
    orch.detector.sources = Counter({"vieux": 9})                # remis à zéro à chaque analyse
    orch._detect(str(tmp_path), profile)
    note = orch.detection_coverage
    assert "3 morceau(x) de code lu(s) sur" in note and "moins suspects n'ont pas été lus" in note
    assert "vieux" not in note


def test_detecteur_compte_les_sources():
    from analyzer.llm_detector import LLMDetector

    class Router:
        use_cloud, cloud_model, ollama_model = True, "m", "m"
        answers = iter([("[]", "openai/gpt-oss-120b [Cloud]"), (None, "STATIC_FALLBACK [Non-LLM]"),
                        ("[]", "qwen2.5-coder:7b [Ollama]")])

        def chat(self, prompt, **kw):
            return next(self.answers)

    d = LLMDetector(router=Router())
    for i in range(3):
        d.detect_in_code("m.py", f"x = {i}\n")
    assert d.sources == {"openai/gpt-oss-120b": 1, "aucune réponse": 1, "qwen2.5-coder:7b (local)": 1}


# ---------------- RAG de localisation ----------------

def _fake_embed(texts):
    """Vecteur [suspect, banal] : les textes qui contiennent `fuite` ressemblent au motif de bug."""
    return [[1.0, 0.0] if ("fuite" in t or "MOTIF" in t) else [0.0, 1.0] for t in texts]


def test_similarite_avec_les_motifs():
    from rag.localizer import load_patterns, similarity_scores
    assert len(load_patterns()) >= 10
    scores = similarity_scores(["def a():\n    fuite = 1\n", "def b():\n    x = 1\n"], embed=_fake_embed, patterns=["MOTIF"])
    assert scores[0] > scores[1]


def test_rag_choisit_les_morceaux_qui_ressemblent_a_un_bug(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 1)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 300)
    monkeypatch.setattr(settings, "DETECT_RAG_LOCALIZE", True)
    plain = "".join(f"def p{i}(a):\n" + "    b = a\n" * 25 + "    return b\n\n" for i in range(5))
    code = plain + "def cible(a):\n" + "    fuite = a\n" * 25 + "    return fuite\n"
    orch, profile, seen = _orch(tmp_path, {"m.py": code})
    import rag.localizer as loc
    monkeypatch.setattr(loc, "load_patterns", lambda path=None: ["MOTIF"])
    orch.localization_embedder = _fake_embed
    orch._detect(str(tmp_path), profile)
    assert len(seen) == 1 and "def cible" in seen[0][1]
    assert "RAG de localisation" in orch.detection_coverage


def test_rag_indisponible_la_detection_continue(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 2)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 300)
    monkeypatch.setattr(settings, "DETECT_RAG_LOCALIZE", True)

    def boom(texts):
        raise MemoryError("pas de mémoire")

    orch, profile, seen = _orch(tmp_path, {"m.py": _module(20)})
    orch.localization_embedder = boom
    orch._detect(str(tmp_path), profile)
    assert len(seen) == 2 and "RAG" not in orch.detection_coverage


def test_rag_inutile_quand_tout_est_lu(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 1)
    monkeypatch.setattr(settings, "LLM_MAX_DETECT_CALLS", 100)
    monkeypatch.setattr(settings, "DETECT_RAG_LOCALIZE", True)
    called = []
    orch, profile, seen = _orch(tmp_path, {"m.py": _module(3)})
    orch.localization_embedder = lambda texts: called.append(1) or [[1.0]] * len(texts)
    orch._detect(str(tmp_path), profile)
    assert not called                                                    # petit dépôt : aucun calcul
