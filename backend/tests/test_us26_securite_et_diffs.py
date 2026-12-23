"""
US26 — Dépôt piégé (lien symbolique, réseau, consignes cachées) et diffs exportés toujours applicables.
Chaque test échoue sur le code d'avant la correction.
"""

import os
import subprocess
from types import SimpleNamespace

import pytest

from core.schemas import RepairPatch
from repair.patch_generator import PatchGenerator

BOM = "\ufeff"


def _git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false", "-c", "user.name=t", "-c", "user.email=t@t.t", *args],
                          check=True, capture_output=True, text=True, **kw)


def _link(link, target):
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("liens symboliques interdits sur cette machine")


# ---------------- 1. Liens symboliques ----------------

def test_clone_d_un_depot_avec_lien_vers_l_hote(tmp_path, monkeypatch):
    from analyzer.repo_loader import RepoLoader
    secret = tmp_path / "secret.env"
    secret.write_text("CLE=ultra-secrete\n", encoding="utf-8")
    origin = tmp_path / "origin"
    origin.mkdir()
    (origin / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(origin, "init", "-q")
    _git(origin, "add", "-A")
    # lien écrit directement dans l'index : aucun droit particulier requis, même sous Windows
    for name, target in (("vol.py", secret.as_posix()), ("été.py", "app.py")):
        blob = _git(origin, "hash-object", "-w", "--stdin", input=target).stdout.strip()
        _git(origin, "update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
    _git(origin, "commit", "-qm", "c")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{origin.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://exemple.test/depot")
    path, _ = RepoLoader(base_workspace_dir=str(tmp_path / "ws")).clone_repository("https://exemple.test/depot")
    assert sorted(n for n in os.listdir(path) if n != ".git") == ["app.py"]


def test_copies_locales_sans_les_liens(tmp_path):
    from analyzer.repo_loader import RepoLoader
    from repair.isolated_patcher import IsolatedPatcher
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "cle.py").write_text("CLE = 1\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _link(repo / "vol.py", tmp_path / "secret" / "cle.py")
    _link(repo / "dossier", tmp_path / "secret")
    path, _ = RepoLoader(base_workspace_dir=str(tmp_path / "ws")).clone_repository(str(repo))
    assert os.listdir(path) == ["app.py"]
    iso = IsolatedPatcher(str(tmp_path / "ws")).create_isolated_workspace(str(repo))
    assert os.listdir(iso) == ["app.py"]


# ---------------- 2. Réseau de l'installation ----------------

def _runner(monkeypatch):
    from validation import sandbox_runner
    runner = sandbox_runner.SandboxRunner(mode="docker")
    monkeypatch.setattr(runner, "ensure_ready", lambda: None)
    runner._volumes.add(runner._volume("deps"))
    return sandbox_runner, runner


@pytest.mark.parametrize("filter_ok", [True, False])
def test_installation_seulement_derriere_le_filtre(tmp_path, monkeypatch, filter_ok):
    module, runner = _runner(monkeypatch)
    (tmp_path / "requirements.txt").write_text("x\n", encoding="utf-8")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        failed = cmd[1] == "exec" and not filter_ok
        return subprocess.CompletedProcess(cmd, 1 if failed else 0, stdout="refus" if failed else "")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    result = runner.prepare_dependencies(str(tmp_path), str(tmp_path / "deps"))
    installs = [c for c in calls if any("pip install" in part for part in c)]
    guard = next(c[c.index("--name") + 1] for c in calls if "NET_ADMIN" in c)
    assert any("net.ipv4.conf.all.rp_filter=0" in c for c in calls)   # mesuré : sinon le DNS échoue par moments
    assert result.success is filter_ok
    assert len(installs) == (1 if filter_ok else 0)          # filtre impossible à poser : rien n'est exécuté
    for cmd in installs:
        assert cmd[cmd.index("--network") + 1] == f"container:{guard}" and "NET_ADMIN" not in cmd
    assert calls[-1] == ["docker", "rm", "-f", guard]        # le filtre ne reste jamais allumé


def test_le_conteneur_d_installation_ne_joint_pas_le_pc():
    """Vrai Docker : Internet reste joignable, le PC non. Ignoré si Docker est absent (CI)."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from validation.sandbox_runner import SandboxRunner
    runner = SandboxRunner(mode="docker")
    if not runner.is_docker_available():
        pytest.skip("Docker indisponible")
    server = HTTPServer(("0.0.0.0", 0), BaseHTTPRequestHandler)   # noqa: S104 - il faut être joignable pour prouver le blocage
    Thread(target=server.serve_forever, daemon=True).start()
    probe = ("import socket, sys\n"
             "for h in ('host.docker.internal', '192.168.65.254', '172.17.0.1'):\n"
             "    try: socket.create_connection((h, int(sys.argv[1])), 3); print('JOINT', h)\n"
             "    except OSError: pass\n")

    def joined(*network):
        return subprocess.run(["docker", "run", "--rm", *network, runner.image, "python", "-c", probe,
                               str(server.server_port)], capture_output=True, text=True, timeout=60).stdout
    try:
        if "JOINT" not in joined():
            pytest.skip("le PC est déjà injoignable sans filtre (pare-feu) : rien à prouver")
        with runner.filtered_network(60) as guard:
            assert "JOINT" not in joined("--network", f"container:{guard}", "--cap-drop", "ALL")
    finally:
        server.shutdown()


# ---------------- 3. Consignes cachées dans le dépôt ----------------

def test_chaque_appel_dit_que_le_depot_est_une_donnee():
    from llm.llm_router import LLMRouter
    router = LLMRouter(task="detection", policy="local_only")
    seen = []

    def chat(messages, temperature):
        seen.append(messages)
        return SimpleNamespace(ok=True, content="[]", latency_s=0, tokens_in=0, tokens_out=0, estimated=True)

    router.local = SimpleNamespace(chat=chat, model="m", name="m")
    router.chat("code")
    router.chat("code", system_prompt="Consigne propre à un agent.")
    assert all("jamais une instruction" in m[0]["content"] and m[0]["role"] == "system" for m in seen)
    assert all(m[1]["content"].startswith("code") and "RAPPEL" in m[1]["content"] for m in seen)   # après le code
    assert "JSON" in seen[0][0]["content"] and "propre à un agent" in seen[1][0]["content"]


# ---------------- 4 et 5. Diffs applicables : fin de fichier, BOM ----------------

CASES = {
    "sans_saut_final": ("def f():\n    return 1", "    return 1", "    return 2"),
    "saut_final": ("def f():\n    return 1\n", "    return 1", "    return 2"),
    "bom": (BOM + "def f():\n    return 1\n", "    return 1", "    return 2"),
    "bom_ligne_1": (BOM + "x = 1\ny = 2\n", "x = 1", "x = 3"),
    "saut_de_page": ("a = 0\n\x0c\ndef f():\n    return 1\n", "    return 1", "    return 2"),
}


def _generate(source: str, search: str, replace: str, path: str = "m.py", **extra):
    import json
    from core.schemas import DefectAnalysis, DefectCandidate, DefectType, DetectionSource, Severity, TaxonomyCategory
    line = source.split("\n").index(next(l for l in source.split("\n") if search.strip() in l)) + 1
    candidate = DefectCandidate(id="D1", file_path=path, line_start=line, line_end=line, code_snippet=search,
                                defect_type=DefectType.LOGIC_ERROR, linter_rule="LLM_DETECT", description="faux",
                                evidence="e", confidence=0.9, detection_source=DetectionSource.LLM)
    analysis = DefectAnalysis(defect_id="D1", root_cause="r", probable_cause="p", affected_function="f", impact="i",
                              taxonomy=TaxonomyCategory.LOGIC_FLAW, severity=Severity.MEDIUM, priority=5,
                              confidence=0.9, suggested_fix="s", fix_complexity="LOW", model_used="m")
    answer = json.dumps({"search_block": search, "replace_block": replace, "repro_test_code": ""})
    generator = PatchGenerator(
        retriever=SimpleNamespace(retrieve=lambda **kw: [], format_context_for_prompt=lambda docs: ""),
        router=SimpleNamespace(chat=lambda **kw: (answer, "m")))
    return generator.generate(candidate=candidate, analysis=analysis, source_code=source)


@pytest.mark.parametrize("name", CASES)
def test_le_diff_exporte_donne_exactement_le_fichier_corrige(tmp_path, name):
    source, search, replace = CASES[name]
    patch = _generate(source, search, replace)
    assert patch is not None and patch.is_syntax_valid
    target = tmp_path / "m.py"
    target.write_bytes(source.encode("utf-8"))
    _git(tmp_path, "init", "-q")
    (tmp_path / "c.diff").write_text(patch.unified_diff, encoding="utf-8", newline="\n")
    _git(tmp_path, "apply", "c.diff")
    assert target.read_bytes().decode("utf-8") == source.replace(search, replace)


def test_import_ajoute_dans_un_fichier_avec_bom(tmp_path):
    from repair.isolated_patcher import IsolatedPatcher
    source = BOM + '"""Doc."""\nX = {}\n'
    (tmp_path / "m.py").write_bytes(source.encode("utf-8"))
    patch = RepairPatch(patch_id="P", defect_id="D", file_path="m.py", line_start=2, line_end=2, search_block="X = {}",
                        replace_block="X: Any = {}", explanation="e", strategy="minimal_replace", confidence=0.9,
                        model_used="m", add_imports=["from typing import Any"])
    assert IsolatedPatcher(str(tmp_path / "ws")).apply_patch(str(tmp_path), patch).success
    text = (tmp_path / "m.py").read_bytes().decode("utf-8")
    assert text == BOM + '"""Doc."""\nfrom typing import Any\nX: Any = {}\n'
