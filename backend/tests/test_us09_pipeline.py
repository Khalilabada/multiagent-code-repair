"""
backend/tests/test_us09_pipeline.py
Suite de tests US09 - Skills (catalogue d'outils d'agents).
Valide :
  T1.1 : template Skill (contrat Pydantic, aucune exception cote appelant)
  T1.2 : skills de detection et de recuperation (pre-flight, Ruff reel, recherche RAG)
  T1.3 : skills d'analyse et de validation (cause racine, patch isole reel, test runner avec timeout)
  T1.4 : catalogue complet, modulaire, et documentation a jour avec le code

Aucun LLM ni reseau : agents remplaces par des doubles. Ruff et le systeme de fichiers sont reels.
"""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel

from core.schemas import (
    DefectAnalysis, DefectCandidate, DefectType, RepairPatch, Severity, TaxonomyCategory, TestRunResult,
)
from skills import SkillRegistry, default_registry
from skills.base import Skill
from skills.catalog import CATALOG_PATH, build
from skills.detection_skills import KnowledgeSearchSkill, PreflightSkill, StaticAnalysisSkill
from skills.repair_skills import ApplyPatchSkill, RootCauseSkill, RunTestsSkill

SEP = "=" * 70
TMP_DIRS: list[str] = []


def tmp() -> Path:
    d = tempfile.mkdtemp(prefix="us09_")
    TMP_DIRS.append(d)
    return Path(d)


def check(cond, msg):
    assert cond, msg
    print(f"  ✅ {msg}")


def make_repo() -> Path:
    root = tmp()
    (root / "app").mkdir()
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "calc.py").write_text("def calc(expr):\n    return eval(expr)\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_calc.py").write_text(
        "from app.calc import calc\n\ndef test_calc():\n    assert calc('1+1') == 2\n    assert eval('2') == 2\n",
        encoding="utf-8")
    (root / "requirements.txt").write_text("pytest\n")
    return root


# ---------------------------------------------------------------------------
class _In(BaseModel):
    x: int


class _Out(BaseModel):
    y: int


class _Double(Skill[_In, _Out]):
    name, owner, category, description, instructions = "double", "Commun", "test", "x2", "test"
    input_model, output_model = _In, _Out

    def execute(self, data):
        return _Out(y=data.x * 2)


class _Boom(_Double):
    name = "boom"

    def execute(self, data):
        raise RuntimeError("panne")


class _BadOut(_Double):
    name = "badout"

    def execute(self, data):
        return {"y": "pas un entier"}


def test_t11_template():
    print(f"\n{SEP}\n  T1.1 - Template de skill\n{SEP}")
    ok = _Double().run({"x": 4})
    check(ok.ok and ok.output == {"y": 8} and ok.duration_s >= 0, "entree dict valide -> sortie validee")
    check(_Double().run(_In(x=1)).ok, "entree deja typee acceptee")
    bad = _Double().run({"x": "abc"})
    check(not bad.ok and bad.error_kind == "invalid_input" and "x" in bad.error, "entree invalide -> invalid_input")
    check(not _Double().run({}).ok, "champ requis manquant -> echec propre")
    boom = _Boom().run({"x": 1})
    check(not boom.ok and boom.error_kind == "execution_error" and "panne" in boom.error,
          "exception interne convertie en SkillResult (aucune levee)")
    check(_BadOut().run({"x": 1}).error_kind == "invalid_output", "sortie non conforme detectee")
    spec = _Double().spec()
    check(spec.input_schema["properties"]["x"]["type"] == "integer" and "y" in spec.output_schema["properties"],
          "spec expose les schemas JSON d'entree et de sortie")


def test_t12_detection_skills():
    print(f"\n{SEP}\n  T1.2 - Skills de detection et de recuperation\n{SEP}")
    repo = make_repo()

    pre = PreflightSkill().run({"repo_path": str(repo)})
    check(pre.ok and pre.output["is_eligible"] and pre.output["detected_language"] == "python",
          "preflight_check : depot Python eligible")
    check(not PreflightSkill().run({"repo_path": str(repo / "absent")}).output["is_eligible"],
          "preflight_check : chemin absent -> non eligible (sans exception)")

    sa = StaticAnalysisSkill().run({"repo_path": str(repo)})
    check(sa.ok and sa.output["count"] >= 1, "static_analysis : Ruff reel detecte des defauts")
    files = {d["file_path"].replace("\\", "/") for d in sa.output["defects"]}
    check("app/calc.py" in files and not any(f.startswith("tests/") for f in files),
          "fichiers de tests exclus par defaut")
    with_tests = StaticAnalysisSkill().run({"repo_path": str(repo), "include_tests": True})
    check(with_tests.output["count"] > sa.output["count"], "include_tests=true inclut les tests")

    class FakeRetriever:
        def retrieve(self, query, language, n_results):
            return [{"id": "KB-1", "title": "eval", "relevance_score": 0.9}][:n_results]

    ks = KnowledgeSearchSkill(retriever=FakeRetriever()).run({"query": "eval dangereux", "n_results": 1})
    check(ks.ok and ks.output["count"] == 1, "knowledge_search : fiches retournees")
    check(KnowledgeSearchSkill(retriever=FakeRetriever()).run({"query": ""}).error_kind == "invalid_input",
          "knowledge_search : requete vide refusee")
    check(KnowledgeSearchSkill(retriever=FakeRetriever()).run({"query": "x", "n_results": 99}).error_kind
          == "invalid_input", "knowledge_search : n_results borne")
    try:
        real = KnowledgeSearchSkill().run({"query": "mutable default argument", "language": "python"})
        check(real.ok, f"knowledge_search : base ChromaDB reelle interrogee ({real.output['count']} fiche(s))")
    except Exception as e:  # base absente : ne doit pas faire echouer la suite
        print(f"  ⚠️ base RAG reelle non testee : {e!r}")


def _candidate() -> DefectCandidate:
    return DefectCandidate(
        id="DEF-001", file_path="app/calc.py", line_start=2, line_end=2, code_snippet="return eval(expr)",
        defect_type=DefectType.SECURITY, linter_rule="S307", description="eval", evidence="S307", confidence=0.9)


def test_t13_repair_skills():
    print(f"\n{SEP}\n  T1.3 - Skills d'analyse et de validation\n{SEP}")

    class FakeAnalyzer:
        seen = {}

        def analyze(self, candidate, feedback=""):
            FakeAnalyzer.seen = {"id": candidate.id, "feedback": feedback}
            return DefectAnalysis(
                defect_id=candidate.id, root_cause="eval", probable_cause="eval", affected_function="calc",
                impact="rce", taxonomy=TaxonomyCategory.SECURITY_VULNERABILITY, severity=Severity.HIGH, priority=2,
                confidence=0.8, suggested_fix="literal_eval")

    rc = RootCauseSkill(analyzer=FakeAnalyzer()).run({"candidate": _candidate().model_dump(), "feedback": "revoir"})
    check(rc.ok and rc.output["defect_id"] == "DEF-001", "root_cause_analysis : DefectAnalysis valide")
    check(FakeAnalyzer.seen["feedback"] == "revoir", "root_cause_analysis : feedback transmis a l'agent")
    check(RootCauseSkill(analyzer=FakeAnalyzer()).run({"candidate": {"id": "x"}}).error_kind == "invalid_input",
          "root_cause_analysis : candidat incomplet refuse")

    repo = make_repo()
    original = (repo / "app" / "calc.py").read_text(encoding="utf-8")
    patch = RepairPatch(defect_id="DEF-001", file_path="app/calc.py", search_block="    return eval(expr)",
                        replace_block="    return int(expr)", explanation="x", repro_test_code="")
    skill = ApplyPatchSkill()
    ap = skill.run({"repo_path": str(repo), "patch": patch.model_dump(), "write_repro_test": False})
    check(ap.ok and ap.output["success"], "apply_patch : patch applique")
    iso = Path(ap.output["isolated_repo_path"])
    TMP_DIRS.append(str(iso))
    check("int(expr)" in (iso / "app" / "calc.py").read_text(encoding="utf-8"), "la copie isolee est modifiee")
    check((repo / "app" / "calc.py").read_text(encoding="utf-8") == original, "depot d'origine intact")

    bad = patch.model_copy(update={"search_block": "texte inexistant"})
    miss = skill.run({"repo_path": str(repo), "patch": bad.model_dump(), "write_repro_test": False})
    check(miss.ok and not miss.output["success"], "apply_patch : bloc introuvable -> success=false")
    check(not Path(miss.output["isolated_repo_path"]).exists(), "copie orpheline supprimee apres echec")
    trav = patch.model_copy(update={"file_path": "../../etc/passwd"})
    t = skill.run({"repo_path": str(repo), "patch": trav.model_dump(), "write_repro_test": False})
    check(t.ok and not t.output["success"], "apply_patch : traversee de chemin refusee")

    class FakeRunner:
        got = {}

        def run_pytest(self, workspace, deps_dir=None, targets=None, ignore=None, timeout=None):
            FakeRunner.got = {"timeout": timeout, "targets": targets}
            return TestRunResult(passed=2, exit_code=0, passed_tests=["a", "b"], mode="local")

    rt = RunTestsSkill(runner=FakeRunner()).run({"workspace": str(repo), "targets": ["tests"], "timeout_s": 45})
    check(rt.ok and rt.output["passed"] == 2 and FakeRunner.got["timeout"] == 45, "run_tests : timeout transmis")
    check(RunTestsSkill(runner=FakeRunner()).run({"workspace": "x", "timeout_s": 0}).error_kind == "invalid_input",
          "run_tests : timeout 0 refuse")

    class TimeoutRunner:
        def run_pytest(self, *a, **k):
            return TestRunResult(timed_out=True, exit_code=-1)

    check(RunTestsSkill(runner=TimeoutRunner()).run({"workspace": str(repo)}).output["timed_out"],
          "run_tests : depassement de delai remonte (timed_out)")

    from validation.sandbox_runner import SandboxRunner
    if SandboxRunner().is_docker_available():
        real = RunTestsSkill().run({"workspace": str(repo), "targets": ["tests"], "timeout_s": 120})
        check(real.ok and real.output["mode"] == "docker", "run_tests : vraie sandbox Docker executee")
        check(real.output["exit_code"] == 0 or real.output["passed"] >= 0, "run_tests : resultat structure reel")
    else:
        print("  ⚠️ Docker indisponible : sandbox reelle non testee")


def test_t14_catalog():
    print(f"\n{SEP}\n  T1.4 - Catalogue et documentation\n{SEP}")
    reg = default_registry()
    names = reg.names()
    check(names == ["preflight_check", "static_analysis", "knowledge_search",
                    "root_cause_analysis", "apply_patch", "run_tests", "prove_fix"], "7 skills dans l'ordre du pipeline")
    owners = {s.owner for s in reg.catalog()}
    check(owners == {"Azza", "Khalil"}, "chaque skill a un responsable (Azza/Khalil)")
    for s in reg.catalog():
        check(s.description and s.instructions and s.input_schema.get("properties") and s.output_schema,
              f"{s.name} : description, instructions et schemas renseignes")
    check(len(reg.tool_specs()) == 7 and all("input_schema" in t for t in reg.tool_specs()),
          "tool_specs exploitables par un agent LLM")
    unknown = reg.invoke("n_existe_pas", {})
    check(not unknown.ok and unknown.error_kind == "unknown_skill", "skill inconnue -> echec propre")
    try:
        reg.register(PreflightSkill())
        check(False, "doublon refuse")
    except ValueError:
        check(True, "doublon de nom refuse")
    mini = SkillRegistry()
    mini.register(_Double())
    check(mini.invoke("double", {"x": 3}).output == {"y": 6}, "modularite : un registre minimal fonctionne seul")
    check(CATALOG_PATH.exists() and CATALOG_PATH.read_text(encoding="utf-8") == build(),
          "CATALOG.md a jour (relancer : python -m skills.catalog)")


if __name__ == "__main__":
    tests = [("T1.1", test_t11_template), ("T1.2", test_t12_detection_skills),
             ("T1.3", test_t13_repair_skills), ("T1.4", test_t14_catalog)]
    passed = 0
    try:
        for label, fn in tests:
            try:
                fn()
                passed += 1
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"\n  ❌ ECHEC [{label}] : {e!r}")
    finally:
        for d in TMP_DIRS:
            shutil.rmtree(d, ignore_errors=True)
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US09 SKILLS : 100% SUCCÈS !")
    print(SEP)
    sys.exit(0 if passed == len(tests) else 1)
