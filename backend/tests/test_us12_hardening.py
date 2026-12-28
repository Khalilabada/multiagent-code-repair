"""
Tests des corrections de robustesse : découpage des gros fichiers, patch ambigu, clé d'API.
Lancer : pytest tests/test_us12_hardening.py -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from api.app import create_app
from api.jobs import JobManager
from core.config import settings
from core.schemas import RepairPatch
from orchestrator.orchestrator import split_code
from repair.isolated_patcher import IsolatedPatcher


def test_split_code_petit_fichier_inchange():
    assert split_code("a = 1\n", 6000) == [(0, "a = 1\n")]


def test_split_code_gros_fichier_sans_perte_ni_depassement():
    code = "".join(f"x{i} = {i}\n" for i in range(2000))
    chunks = split_code(code, 1000)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for _, c in chunks)
    assert "".join(c for _, c in chunks) == code           # rien n'est perdu
    # le décalage de lignes permet de retrouver la ligne d'origine
    lines = code.splitlines()
    for offset, chunk in chunks:
        assert lines[offset] == chunk.splitlines()[0]


def test_split_code_borne_le_nombre_de_morceaux():
    code = "x = 1\n" * 5000
    assert len(split_code(code, 100, max_chunks=3)) == 3


def _patch(search: str) -> RepairPatch:
    return RepairPatch(
        patch_id="P1", defect_id="D1", file_path="m.py", search_block=search,
        replace_block="y = 2", repro_test_code="", repro_test_file="", explanation="t",
        model_used="test",
    )


def test_patch_ambigu_refuse(tmp_path):
    (tmp_path / "m.py").write_text("x = 1\nprint(x)\nx = 1\n", encoding="utf-8")
    res = IsolatedPatcher(str(tmp_path / "ws")).apply_patch(str(tmp_path), _patch("x = 1"))
    assert not res.success and "ambigu" in res.message
    assert (tmp_path / "m.py").read_text(encoding="utf-8") == "x = 1\nprint(x)\nx = 1\n"


def test_patch_unique_applique(tmp_path):
    (tmp_path / "m.py").write_text("x = 1\nprint(x)\n", encoding="utf-8")
    res = IsolatedPatcher(str(tmp_path / "ws")).apply_patch(str(tmp_path), _patch("x = 1"))
    assert res.success
    assert (tmp_path / "m.py").read_text(encoding="utf-8") == "y = 2\nprint(x)\n"


class _FakeOrchestrator:
    def __init__(self, **kw):
        pass

    def run(self, url):
        raise RuntimeError("non utilisé")


def test_api_key_exigee_quand_definie(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "secret")
    client = TestClient(create_app(JobManager(factory=lambda **kw: _FakeOrchestrator())))
    body = {"repo_url": "https://github.com/octocat/Hello-World"}
    assert client.post("/analyze", json=body).status_code == 401
    assert client.post("/analyze", json=body, headers={"X-API-Key": "faux"}).status_code == 401
    assert client.post("/analyze", json=body, headers={"X-API-Key": "secret"}).status_code == 202


def test_api_libre_sans_cle(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "")
    client = TestClient(create_app(JobManager(factory=lambda **kw: _FakeOrchestrator())))
    r = client.post("/analyze", json={"repo_url": "https://github.com/octocat/Hello-World"})
    assert r.status_code == 202


# --- Boucle de réparation : ne pas réessayer un test invalide dû à des dépendances manquantes ---

def test_test_invalide_et_dependances_manquantes_stoppe_la_boucle():
    from core.schemas import ValidationResult, ValidationVerdict
    from orchestrator import workflow

    patch = _patch("x = 1")
    val = ValidationResult(
        defect_id="DEF-1", patch_id="P-1", verdict=ValidationVerdict.AUDIT_ONLY,
        repro_test_before=False, repro_test_after=False, regression_found=False,
        tests_passed_before=0, tests_passed_after=0, tests_failed_after=0, duration_seconds=1.0,
        reason="Le test de reproduction généré est invalide (erreur d'import ou de syntaxe à la collecte)",
    )
    patch = patch.model_copy(update={"repro_test_code": "def test_x(): pass"})
    retry, msg = workflow.classify_validation(val, patch, environment_ok=True, install_ok=False)
    assert retry is False and "dépendances" in msg
    retry, _ = workflow.classify_validation(val, patch, environment_ok=True, install_ok=True)
    assert retry is True


def test_installation_repli_paquet_par_paquet(tmp_path):
    from validation.sandbox_runner import SandboxRunner

    (tmp_path / "requirements.txt").write_text("flask\n", encoding="utf-8")
    (step,) = SandboxRunner()._install_steps(tmp_path)
    assert "-r requirements.txt ||" in step and "while IFS= read -r" in step


def test_detection_parallele_conserve_ordre_et_decalages(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from core.schemas import DefectCandidate
    from orchestrator.orchestrator import RepairOrchestrator

    monkeypatch.setattr(settings, "LLM_DETECT_WORKERS", 4)
    monkeypatch.setattr(settings, "LLM_CHUNK_CHARS", 200)
    monkeypatch.setattr(settings, "LLM_DETECT_UNIT_CHARS", 200)
    monkeypatch.setattr(settings, "LLM_MAX_CHUNKS_PER_FILE", 0)
    code = "".join(f"x{i} = {i}\n" for i in range(100))
    (tmp_path / "m.py").write_text(code, encoding="utf-8")

    class Det:
        def detect_in_code(self, file_path, code, language, static_signals):
            time.sleep(0.05 if code.startswith("x0 ") else 0)   # le 1er morceau finit en dernier
            c = DefectCandidate.model_construct(id="d", file_path=file_path, line_start=1, line_end=1)
            return [c]

    class Filt:
        def filter_and_score(self, candidates, static_candidates, llm_candidates):
            return llm_candidates

    orch = RepairOrchestrator(
        detector=Det(), defect_filter=Filt(),
        static_analyzer=SimpleNamespace(analyze=lambda p, language: []),
        validate=False,
    )
    orch._deadline = time.time() + 60
    profile = SimpleNamespace(detected_language="python", source_files=["m.py"])
    found = orch._detect(str(tmp_path), profile)
    starts = [c.line_start for c in found]
    assert len(starts) > 1 and starts == sorted(starts) and starts[0] == 1


def test_cache_dependances_reutilise_et_non_supprime(tmp_path):
    from types import SimpleNamespace
    from core.schemas import TestRunResult
    from validation.sandbox_runner import InstallResult
    from validation.validation_agent import ValidationAgent

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("flask\n", encoding="utf-8")
    installs = []

    class Runner:
        mode, image = "docker", "sandbox-python:3.11"
        def select_image_for(self, p): return "py3.11"
        def ensure_ready(self): pass
        def deps_ready(self, deps): return True
        def prepare_dependencies(self, ws, deps, timeout=None):
            installs.append(deps)
            return InstallResult(success=True, deps_dir=deps, message="ok")
        def run_pytest(self, ws, deps_dir=None, *a, **k): return TestRunResult()

    agent = ValidationAgent(runner=Runner(), workspace_dir=str(tmp_path / "ws"))
    b1 = agent.compute_baseline(str(repo))
    b2 = agent.compute_baseline(str(repo))
    assert len(installs) == 1                       # 2e baseline : aucun pip install
    assert b1.deps_dir == b2.deps_dir and b2.deps_shared
    assert "cache" in b2.install_message
    agent.release(b2)
    assert Path(b2.deps_dir).is_dir()               # le cache survit à release()

    (repo / "requirements.txt").write_text("flask\nserpapi\n", encoding="utf-8")
    b3 = agent.compute_baseline(str(repo))
    assert len(installs) == 2 and b3.deps_dir != b1.deps_dir   # dépendances modifiées : nouvelle clé


def test_validation_ciblee_tests_lies_au_module(tmp_path):
    from validation.validation_agent import ValidationAgent

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "pkg" / "_compat.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_compat.py").write_text("from pkg._compat import x\n", encoding="utf-8")
    (tmp_path / "tests" / "test_autre.py").write_text("from pkg import other\n", encoding="utf-8")
    (tmp_path / "tests" / "test_repro__compat.py").write_text("from pkg._compat import x\n", encoding="utf-8")
    assert ValidationAgent._related_tests(str(tmp_path), "src/pkg/_compat.py") == ["tests/test_compat.py"]


def test_timeout_deja_present_avant_le_patch_n_est_pas_un_rejet(tmp_path):
    from core.schemas import TestRunResult, ValidationVerdict
    from validation.validation_agent import TestBaseline, ValidationAgent

    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "m.py").write_text("def f():\n    try:\n        pass\n    except Exception:\n        pass\n", encoding="utf-8")
    (repo / "tests" / "test_m.py").write_text("from m import f\n\ndef test_f():\n    f()\n", encoding="utf-8")

    class Runner:
        mode, image = "docker", "img"
        def run_pytest(self, ws, deps_dir=None, targets=None, ignore=None, timeout=None):
            return TestRunResult(mode="docker", timed_out=True, errors=1, duration_seconds=5)

    agent = ValidationAgent(runner=Runner(), workspace_dir=str(tmp_path / "ws"))
    baseline = TestBaseline(test_run=TestRunResult(mode="docker", timed_out=True, errors=1, duration_seconds=600))
    patch = _patch("pass").model_copy(update={
        "file_path": "m.py", "defect_id": "D", "patch_id": "P",
        "search_block": "    except Exception:\n        pass", "replace_block": "    except Exception:\n        raise"})
    res = agent.validate(str(repo), patch, baseline)
    assert res.verdict == ValidationVerdict.AUDIT_ONLY and "AVANT le patch" in res.reason


# --- Garde-fous anti-hallucination (cas réels du rapport « voyages ») ---

SRC = (
    "import random\n\n"
    "def f(price, options):\n"
    "    duration = random.choice(options)\n"
    "    return {\n"
    "        'amount': float(price) if price else random.uniform(10, 100),\n"
    "        'discount': random.choice([0, 10]) if price else 0,\n"
    "    }\n"
)


def test_import_manquant_detecte_et_ajoute_automatiquement():
    from repair import patch_guards as g

    patched = SRC.replace("random.uniform(10, 100)", "secrets.randbelow(90) + 10")
    add, unresolved = g.resolve_missing_imports(SRC, patched)
    assert add == ["import secrets"] and unresolved == []
    fixed = g.insert_imports(patched, add)
    assert fixed.splitlines()[:2] == ["import random", "import secrets"]
    assert g.new_undefined_names(SRC, fixed) == []
    assert g.insert_imports(fixed, add) == fixed                      # idempotent


def test_nom_inconnu_non_stdlib_est_signale():
    from repair import patch_guards as g

    add, unresolved = g.resolve_missing_imports(SRC, SRC.replace("random.uniform", "numpy.random.uniform"))
    assert add == [] and unresolved == ["numpy"]


def test_defect_non_corrige_detecte_par_ruff():
    from repair import patch_guards as g

    wrong = SRC.replace("duration = random.choice(options)", "duration = secrets.choice(options)")
    right = SRC.replace("random.choice([0, 10])", "secrets.choice([0, 10])")
    line = 7   # 'discount': random.choice(...)  -> S311
    assert "toujours présent" in g.unresolved_linter_defect(SRC, wrong, "S311", line)
    assert g.unresolved_linter_defect(SRC, right, "S311", line) is None


def test_test_tautologique_detecte():
    from repair import patch_guards as g

    bad = "import inspect\nimport svc\n\ndef test_x():\n    assert 'secrets.choice' in inspect.getsource(svc)\n"
    good = "from svc import f\n\ndef test_x():\n    assert f(0, ['a'])['discount'] == 0\n"
    assert g.is_tautological_test(bad) and not g.is_tautological_test(good)


def test_revue_refuse_un_patch_avec_probleme_deterministe():
    from core.schemas import DefectAnalysis, PatchReviewStatus
    from repair.patch_reviewer import PatchReviewer

    patch = _patch("x = 1").model_copy(update={
        "defect_id": "D", "is_syntax_valid": True, "search_block": "a = 1", "replace_block": "a = 2",
        "static_issues": ["Le patch utilise des noms non définis : secrets"]})
    analysis = DefectAnalysis.model_construct(defect_id="D")
    review = PatchReviewer().review(patch, analysis)
    assert review.status == PatchReviewStatus.REJECTED and any("secrets" in i for i in review.issues_found)


def test_patcheur_ajoute_les_imports(tmp_path):
    (tmp_path / "m.py").write_text(SRC, encoding="utf-8")
    patch = _patch("x").model_copy(update={
        "file_path": "m.py", "search_block": "random.uniform(10, 100)",
        "replace_block": "secrets.randbelow(90) + 10", "add_imports": ["import secrets"]})
    res = IsolatedPatcher(str(tmp_path / "ws")).apply_patch(str(tmp_path), patch)
    assert res.success
    out = (tmp_path / "m.py").read_text(encoding="utf-8")
    assert "import secrets" in out and "secrets.randbelow(90) + 10" in out
    import ast; ast.parse(out)


def test_installation_de_repli_gere_crlf_et_commentaires(tmp_path):
    import shutil, subprocess
    from validation.sandbox_runner import SandboxRunner

    sh = shutil.which("sh")
    if not sh:
        import pytest; pytest.skip("sh indisponible")
    (tmp_path / "requirements.txt").write_bytes(b"Flask\r\ngoogle-generativeai   # placeholder\r\npython-dotenv\r\n")
    (step,) = SandboxRunner()._install_steps(tmp_path)
    script = 'pip() { case "$*" in *" -r "*) return 1;; esac; echo "[$*]"; }\nFAIL=0\n' + step + "\n"
    out = subprocess.run([sh, "-c", script], cwd=tmp_path, capture_output=True, text=True).stdout.splitlines()
    assert out == ["[install -q --target /deps Flask]",
                   "[install -q --target /deps google-generativeai]",
                   "[install -q --target /deps python-dotenv]"]


def test_installation_reessaie_sans_les_outils_de_style(tmp_path):
    import shutil, subprocess
    from validation.sandbox_runner import SandboxRunner

    sh = shutil.which("sh")
    if not sh:
        import pytest; pytest.skip("sh indisponible")
    (tmp_path / "requirements-dev.txt").write_bytes(b"pytest-flake8\nblack==20.8b1\nblacksheep\nclick==8.0.4")
    (step,) = SandboxRunner()._install_steps(tmp_path)
    # pip échoue tant que black figure dans le fichier, comme typed-ast sans gcc
    script = ('pip() { for f; do :; done; grep -q "^black==" "$f" && return 1; cat "$f"; }\nFAIL=0\n'
              + step + '\necho "FAIL=$FAIL"\n')
    out = subprocess.run([sh, "-c", script], cwd=tmp_path, capture_output=True, text=True).stdout.split()
    assert out == ["pytest-flake8", "blacksheep", "click==8.0.4", "FAIL=0"]


def test_commande_du_depot_installee_apres_les_requirements(tmp_path):
    """pip --target saute bin s'il existe déjà : la commande `dotenv` manquait et 51 tests sains de python-dotenv échouaient."""
    import shutil, subprocess
    from validation.sandbox_runner import SandboxRunner

    sh = shutil.which("sh")
    if not sh:
        import pytest; pytest.skip("sh indisponible")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "deps" / "bin").mkdir(parents=True)
    (tmp_path / "deps" / "bin" / "ruff").touch()
    (step,) = SandboxRunner()._install_steps(tmp_path)
    script = "pip() { [ -d deps/bin ] || { mkdir -p deps/bin ; touch deps/bin/dotenv ; } ; }\n" + step.replace("/deps", "deps")
    subprocess.run([sh, "-c", script], cwd=tmp_path, check=True)
    assert sorted(f.name for f in (tmp_path / "deps" / "bin").iterdir()) == ["dotenv", "ruff"]
    assert not (tmp_path / "deps" / ".bin").exists()


def test_tri_vrais_bugs_avant_hygiene():
    from analyzer.defect_filter import DefectFilter, is_hygiene
    from core.schemas import DefectCandidate, DefectType

    def cand(i, typ, rule, src, conf=0.95):
        return DefectCandidate(id=f"X{i}", language="python", file_path="m.py", line_start=i, line_end=i,
                               code_snippet="x", defect_type=typ, linter_rule=rule, description="d",
                               evidence="e", confidence=conf, detection_source=src)

    s110 = cand(1, DefectType.SECURITY, "S110", "linter")
    s311 = cand(2, DefectType.SECURITY, "S311", "hybrid")
    logic = cand(3, DefectType.LOGIC_ERROR, "", "llm", conf=0.70)
    leak = cand(4, DefectType.RESOURCE_LEAK, "SIM115", "linter")
    sql = cand(5, DefectType.SECURITY, "S608", "linter")
    assert is_hygiene(s110) and is_hygiene(s311) and not is_hygiene(logic) and not is_hygiene(sql)
    ordered = [c.line_start for c in DefectFilter()._sort([s110, s311, logic, leak, sql])]
    assert set(ordered[:3]) == {3, 4, 5}        # vrais bugs d'abord (dont SIM115 = fuite de ressource)
    assert set(ordered[3:]) == {1, 2}           # hygiène (S110, S311) en dernier
    assert ordered[0] == 5                      # sécurité réelle (injection SQL) avant le reste


def test_usage_llm_dans_le_rapport():
    from llm.usage import LLMCall, UsageTracker
    from orchestrator.report import render_markdown
    from core.schemas import PipelineReport, PipelineStage, PipelineStatus
    from datetime import datetime

    t = UsageTracker()
    t.record(LLMCall(task="detection", tier="cloud", provider="gemini", ok=True, latency_s=2.0, tokens_in=100, tokens_out=20, estimated=True))
    t.record(LLMCall(task="patch", tier="cloud", provider="groq", ok=False, latency_s=1.0, tokens_in=50, tokens_out=0))
    b = t.breakdown()
    assert b["totals"] == {"calls": 2, "failed": 1, "tokens_in": 150, "tokens_out": 20, "latency_s": 3.0, "tokens_estimated": True}
    assert b["by_task"]["patch"]["failed"] == 1 and b["by_model"]["gemini"]["calls"] == 1
    rep = PipelineReport(run_id="r", repo_url="u", status=PipelineStatus.COMPLETED, stage_reached=PipelineStage.DONE,
                         started_at=datetime.now(), llm_usage={**b, "by_tier": t.summary()})
    md = render_markdown(rep)
    assert "## Usage LLM" in md and "| detection | 1 | 100/20 |" in md and "| groq | 1 | 1 |" in md
