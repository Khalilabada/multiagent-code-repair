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
    det, calls = _detector_counting(BUG, "qwen3.8-27b [Cloud]")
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
    det, calls = _detector_counting(BUG, "m [Cloud]")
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
    assert "3 morceau(x) de code lu(s) sur" in note and "moins risqués n'ont pas été lus" in note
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
