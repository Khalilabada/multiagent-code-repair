"""US34 — Modernisation sans IA : règles Ruff sûres, vérifiées par les tests du dépôt."""

from types import SimpleNamespace

import pytest

from analyzer import modernize as mo
from core.schemas import DefectStatus

OLD = "from typing import List, Optional\n\n\ndef first(xs: List[int]) -> Optional[int]:\n    return xs[0] if xs else None\n"
# `(object)` est retiré : un test qui lit le texte du fichier « casse », comme un vrai changement de comportement
TRAP = "class Empty(object):\n    pass\n"
TESTS = '''import pathlib
from pkg.a import first
from pkg.b import Empty


def test_first():
    assert first([1]) == 1 and first([]) is None


def test_text():
    assert Empty() and "(object)" in pathlib.Path("pkg/b.py").read_text()
'''


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "a.py").write_bytes(OLD.replace("\n", "\r\n").encode())
    (root / "pkg" / "b.py").write_text(TRAP, encoding="utf-8")
    (root / "pkg" / "c.py").write_text("import os\n\n\nclass C(object):\n    pass\n", encoding="utf-8")
    (root / "tests" / "test_a.py").write_text(TESTS, encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.10"\n', encoding="utf-8")
    return root


FILES = ["pkg/__init__.py", "pkg/a.py", "pkg/b.py", "pkg/c.py", "tests/test_a.py"]


def _run(repo, tmp_path):
    from orchestrator.orchestrator import RepairOrchestrator
    from tests.test_us08_pipeline import FakeProfiler
    from validation.sandbox_runner import SandboxRunner
    from validation.validation_agent import ValidationAgent

    class Profiler(FakeProfiler):
        def build(self, repo_url, local_path):
            return super().build(repo_url, local_path).model_copy(update={"source_files": FILES})
    work = str(tmp_path / "ws")
    unused = SimpleNamespace()   # aucune IA : le moindre appel lèverait AttributeError
    return RepairOrchestrator(
        loader=SimpleNamespace(clone_repository=lambda url: (str(repo), "abc"), cleanup=lambda path: None), profiler=Profiler(),
        static_analyzer=unused, detector=unused, defect_filter=unused, analyzer=unused, generator=unused, reviewer=unused,
        validator=ValidationAgent(runner=SandboxRunner(mode="local"), workspace_dir=work), workspace_dir=work,
        on_event=lambda *a: None, modernize=True).run("x")


@pytest.mark.parametrize("spec,version", [(">=3.8", "3.8"), (">= 3.7, < 4", "3.7"), (">=3.6", "3.7"), (">=2.7", None), (None, "3.10")])
def test_version_cible_celle_que_le_depot_promet(tmp_path, spec, version):
    if spec:
        (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "x"\nrequires-python = "{spec}"\n', encoding="utf-8")
    assert mo.target_version(str(tmp_path))[0] == version


def test_ancienne_version_de_python_respectee(repo):
    changes = {d.file_path: p for d, p in mo.modernize(str(repo), FILES, "3.8")}
    assert "pkg/a.py" not in changes                       # list[int] n'existe pas en Python 3.8
    assert "import os" in changes["pkg/c.py"].replace_block  # import déjà inutilisé : peut être réexporté, gardé


def test_fichier_qui_casse_un_test_ecarte_les_autres_gardes(repo, tmp_path):
    from orchestrator.evidence import tool_checked
    source = (repo / "pkg" / "a.py").read_bytes()
    report = _run(repo, tmp_path)
    out = {o.defect.file_path: o for o in report.outcomes}
    assert out["pkg/a.py"].status == DefectStatus.AUDIT_ONLY and tool_checked(out["pkg/a.py"]), report.errors
    assert "List" not in out["pkg/a.py"].final_patch.replace_block and out["pkg/c.py"].status == DefectStatus.AUDIT_ONLY
    assert out["pkg/b.py"].status == DefectStatus.FAILED and out["pkg/b.py"].final_patch is None and "test_text" in out["pkg/b.py"].reason
    assert report.count(DefectStatus.FIXED) == 0 and "2 fichier(s) sur 3" in report.message
    assert (repo / "pkg" / "a.py").read_bytes() == source   # dépôt d'origine intact


def test_sans_tests_jamais_dit_intact(repo, tmp_path):
    (repo / "tests" / "test_a.py").unlink()
    report = _run(repo, tmp_path)
    assert "NON testé" in report.message and all(o.validation is None and "Non testé" in o.reason for o in report.outcomes)


def test_api_un_seul_mode():
    from api.app import AnalyzeRequest
    with pytest.raises(ValueError, match="Choisissez"):
        AnalyzeRequest(repo_url="https://github.com/a/b", modernize=True, symptom="KeyError")
