"""
backend/tests/test_us10_pipeline.py
Suite de tests US10 - IA frugale.
Valide :
  A5.1 : connecteur local Ollama (chat, tokens, embeddings, erreurs sans exception)
  K5.1 : connecteur cloud (usage reel, reessais sur 429/5xx, pas de reessai sur 401)
  T2.1 : Model Router (politiques quality / frugal / local_only / cloud_only, failover, pause des quotas)
  T2.2 : mesure (tokens, latence, cout) et comparaison local vs cloud verifiable automatiquement

Reseau et LLM simules (httpx remplace) ; un appel reel a Ollama n'est tente que s'il est disponible.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import llm.connectors as conn_mod
from llm.compare import BenchTask, TASKS, _run_code, evaluate, render_markdown, run_tier
from llm.connectors import CloudConnector, ConnectorResult, OllamaConnector
from llm.llm_router import LLMRouter, TASK_COMPLEXITY
from llm.usage import LLMCall, UsageTracker, estimate_tokens

SEP = "=" * 70


def check(cond, msg):
    assert cond, msg
    print(f"  ✅ {msg}")


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._p


class FakeClient:
    """Remplace httpx.Client : rejoue une liste de reponses (ou d'exceptions) dans l'ordre."""
    script: list = []
    calls = 0

    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def post(self, *a, **k):
        FakeClient.calls += 1
        item = FakeClient.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def with_fake_http(script):
    FakeClient.script, FakeClient.calls = list(script), 0
    conn_mod.httpx.Client = FakeClient


REAL_CLIENT = conn_mod.httpx.Client


def ok_openai(text="ok", usage=True):
    p = {"choices": [{"message": {"content": text}}]}
    if usage:
        p["usage"] = {"prompt_tokens": 120, "completion_tokens": 30}
    return FakeResp(200, p)


# ---------------------------------------------------------------------------
def test_a51_ollama():
    print(f"\n{SEP}\n  A5.1 - Connecteur local Ollama\n{SEP}")
    msgs = [{"role": "user", "content": "bonjour"}]
    oc = OllamaConnector("http://x:1", "qwen2.5-coder:7b", embed_model="nomic-embed-text")

    with_fake_http([FakeResp(200, {"message": {"content": "salut"}, "prompt_eval_count": 7, "eval_count": 3})])
    r = oc.chat(msgs)
    check(r.ok and r.content == "salut" and (r.tokens_in, r.tokens_out) == (7, 3) and not r.estimated,
          "chat : reponse et tokens reels (prompt_eval_count/eval_count)")
    with_fake_http([FakeResp(200, {"message": {"content": "x" * 40}})])
    r = oc.chat(msgs)
    check(r.estimated and r.tokens_out == 10, "chat : tokens estimes si Ollama ne les donne pas")
    with_fake_http([FakeResp(500)])
    r = oc.chat(msgs)
    check(not r.ok and r.status == 500 and r.error, "HTTP 500 -> ConnectorResult en echec (sans exception)")
    with_fake_http([ConnectionError("refuse")])
    r = oc.chat(msgs)
    check(not r.ok and "ConnectionError" in r.error, "serveur injoignable -> erreur lisible, aucune exception")
    check(oc.name == "qwen2.5-coder:7b [Ollama]", "nom de source stable")

    orig_get = conn_mod.httpx.get
    conn_mod.httpx.get = lambda *a, **k: FakeResp(200, {"models": [{"name": "qwen2.5-coder:7b"}, {"name": "llama3:latest"}]})
    check(oc.is_available(), "is_available : modele installe")
    check(not OllamaConnector("http://x:1", "absent:7b").is_available(), "is_available : modele absent")
    check(OllamaConnector("http://x:1", "llama3").is_available(), "is_available : nom sans tag accepte")
    conn_mod.httpx.get = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
    check(not oc.is_available() and oc.list_models() == [], "serveur eteint -> indisponible, liste vide")
    conn_mod.httpx.get = orig_get

    orig_post = conn_mod.httpx.post
    conn_mod.httpx.post = lambda *a, **k: FakeResp(200, {"embeddings": [[0.1, 0.2], [0.3, 0.4]]})
    check(oc.embed(["a", "b"]) == [[0.1, 0.2], [0.3, 0.4]], "embed : vecteurs retournes")
    conn_mod.httpx.post = lambda *a, **k: FakeResp(404)
    try:
        oc.embed(["a"])
        check(False, "embed 404 leve")
    except RuntimeError as e:
        check("installe" in str(e), "embed : modele manquant -> message explicite")
    try:
        OllamaConnector("http://x:1", "m").embed(["a"])
        check(False, "embed sans modele leve")
    except RuntimeError:
        check(True, "embed sans modele configure -> erreur explicite")
    conn_mod.httpx.post = orig_post

    conn_mod.httpx.Client = REAL_CLIENT
    from core.config import settings
    real = OllamaConnector(settings.OLLAMA_BASE_URL, settings.OLLAMA_MODEL_LIGHT)
    if real.is_available():
        r = real.chat([{"role": "user", "content": "Reponds exactement: ok"}], temperature=0.0)
        if r.ok:
            check(r.tokens_in > 0 and r.latency_s > 0, f"Ollama reel ({real.model}) : reponse en {r.latency_s}s")
        else:
            # panne de l'environnement (ex. memoire GPU/RAM insuffisante) : le connecteur doit la signaler, pas lever
            check(r.error is not None and not r.content, f"Ollama reel en panne signale proprement ({r.error})")
            print("  ⚠️ Ollama installe mais ne repond pas : verifier la memoire (GPU/RAM) ou relancer Ollama")
    else:
        print("  ⚠️ Ollama/modele indisponible : appel reel non teste")
    check(OllamaConnector("http://x:1", "m", num_ctx=4096)._options(0.2) == {"temperature": 0.2, "num_ctx": 4096}
          and "num_ctx" not in OllamaConnector("http://x:1", "m")._options(0.2), "num_ctx transmis seulement si configure")


def test_k51_cloud():
    print(f"\n{SEP}\n  K5.1 - Connecteur cloud\n{SEP}")
    msgs = [{"role": "user", "content": "bonjour"}]
    sleeps = []
    mk = lambda: CloudConnector("Test", "http://c/v1/chat/completions", "k", "m", sleep=sleeps.append)

    with_fake_http([ok_openai("salut")])
    r = mk().chat(msgs)
    check(r.ok and (r.tokens_in, r.tokens_out) == (120, 30) and not r.estimated, "usage reel lu dans la reponse")
    with_fake_http([ok_openai("abcd" * 10, usage=False)])
    check(mk().chat(msgs).estimated, "usage absent -> tokens estimes")

    with_fake_http([FakeResp(429, headers={"retry-after": "3"}), FakeResp(503), ok_openai()])
    r = mk().chat(msgs)
    check(r.ok and FakeClient.calls == 3, "429 puis 503 : 3 essais, le dernier reussit")
    check(sleeps == [3.0, 4.0], f"attente : Retry-After respecte puis backoff ({sleeps})")

    sleeps.clear()
    with_fake_http([FakeResp(401)])
    r = mk().chat(msgs)
    check(not r.ok and r.status == 401 and FakeClient.calls == 1 and not sleeps, "401 : aucun reessai")
    with_fake_http([FakeResp(429)] * 3)
    r = mk().chat(msgs)
    check(not r.ok and FakeClient.calls == 3 and r.status == 429, "quota epuise : abandon apres 3 essais")
    with_fake_http([TimeoutError("lent"), ok_openai()])
    check(mk().chat(msgs).ok, "timeout reseau puis succes : reessai")
    check(mk().name == "m [Cloud]", "nom de source stable")
    conn_mod.httpx.Client = REAL_CLIENT


class Fake:
    """Connecteur factice : scripte les reponses et compte les appels."""

    def __init__(self, tier, label, answers):
        self.tier, self.label, self.model, self.answers, self.n, self.until = tier, label, label, list(answers), 0, 0.0
        self.name = f"{label} [{'Cloud' if tier == 'cloud' else 'Ollama'}]"

    def chat(self, messages, temperature=0.1):
        self.n += 1
        a = self.answers.pop(0) if self.answers else None
        if a is None:
            return ConnectorResult(model=self.model, error="panne", latency_s=0.1)
        return ConnectorResult(content=a, model=self.model, status=200, latency_s=0.2, tokens_in=10, tokens_out=5)


def router(task, policy, cloud=(), local=None):
    r = LLMRouter(task=task, policy=policy, tracker=UsageTracker())
    r.cloud = list(cloud)
    r.local = local or Fake("local", "loc", ["local-ok"])
    r.use_cloud = bool(r.cloud)
    return r


def test_t21_model_router():
    print(f"\n{SEP}\n  T2.1 - Model Router\n{SEP}")
    orders = {(t, p): LLMRouter(task=t, policy=p).tier_order()
              for t in ("analysis", "patch") for p in ("quality", "frugal", "local_only", "cloud_only")}
    check(orders[("analysis", "quality")] == ["cloud", "local"], "quality : cloud puis local")
    check(orders[("analysis", "frugal")] == ["local", "cloud"], "frugal + tache simple : local d'abord")
    check(orders[("patch", "frugal")] == ["cloud", "local"], "frugal + tache complexe : cloud d'abord")
    check(orders[("patch", "local_only")] == ["local"] and orders[("patch", "cloud_only")] == ["cloud"],
          "local_only / cloud_only : un seul palier")
    check(TASK_COMPLEXITY["patch"] == "complex" and TASK_COMPLEXITY["analysis"] == "simple",
          "complexite par tache declaree")
    try:
        LLMRouter(policy="inconnue")
        check(False, "politique invalide refusee")
    except ValueError:
        check(True, "politique inconnue refusee")

    c = Fake("cloud", "cl", ["cloud-ok"])
    r = router("analysis", "frugal", [c])
    out, src = r.chat("q")
    check(out == "local-ok" and c.n == 0 and src.endswith("[Ollama]"), "frugal + simple : 0 appel cloud (quota economise)")

    c = Fake("cloud", "cl", ["cloud-ok"])
    r = router("analysis", "frugal", [c], local=Fake("local", "loc", [None]))
    out, src = r.chat("q")
    check(out == "cloud-ok" and src == "cl [Cloud]", "frugal : local en echec -> bascule cloud")

    c = Fake("cloud", "cl", [None, None])
    r = router("patch", "quality", [c])
    out, src = r.chat("q")
    check(out == "local-ok", "quality : cloud en panne -> repli local")

    c = Fake("cloud", "cl", ["x"])
    loc = Fake("local", "loc", ["y"])
    r = router("patch", "local_only", [c], local=loc)
    r.chat("q")
    check(c.n == 0 and loc.n == 1, "local_only : le cloud n'est jamais appele")
    LLMRouter._UNTIL.clear()   # scénario indépendant : la panne simulée plus haut a mis « cl » en pause (pause partagée)
    c = Fake("cloud", "cl", ["x"])
    loc = Fake("local", "loc", ["y"])
    router("patch", "cloud_only", [c], local=loc).chat("q")
    check(c.n == 1 and loc.n == 0, "cloud_only : le local n'est jamais appele")

    r = router("patch", "cloud_only", [Fake("cloud", "cl", [None])])
    out, src = r.chat("q")
    check(out is None and "STATIC_FALLBACK" in src, "aucun palier disponible -> None + STATIC_FALLBACK")

    a, b = Fake("cloud", "A", [None]), Fake("cloud", "B", ["b1", "b2"])
    r = router("patch", "cloud_only", [a, b])
    check(r.chat("q")[0] == "b1" and r.chat("q")[0] == "b2" and a.n == 1,
          "fournisseur epuise mis en pause : non rappele a la requete suivante")

    LLMRouter._UNTIL.clear()   # scénario indépendant : « A » a été mis en pause juste au-dessus (pause partagée)
    r = router("patch", "quality", [Fake("cloud", "A", ["ok"])])
    r.chat("q")
    calls = r.tracker.calls
    check(len(calls) == 1 and calls[0].tier == "cloud" and calls[0].task == "patch" and calls[0].ok,
          "chaque appel est enregistre (palier, tache, succes)")
    check(LLMRouter(task="analysis").task == "analysis", "tache fixee a la creation (compatible avec les agents)")


def test_t22_measure_compare():
    print(f"\n{SEP}\n  T2.2 - Mesure et comparaison local vs cloud\n{SEP}")
    t = UsageTracker()
    t.record(LLMCall("patch", "cloud", "m", True, 2.0, 1000, 500))
    t.record(LLMCall("patch", "cloud", "m", False, 1.0, 100, 0))
    t.record(LLMCall("analysis", "local", "q", True, 4.0, 300, 100))
    s = t.summary(3.0, 15.0)
    check(s["cloud"]["calls"] == 2 and s["cloud"]["ok"] == 1 and s["cloud"]["success_rate"] == 0.5,
          "taux de reussite par palier")
    check(s["cloud"]["tokens_in"] == 1100 and s["cloud"]["avg_latency_s"] == 1.5, "tokens et latence moyenne")
    check(s["cloud"]["cost_usd"] == round((1100 * 3 + 500 * 15) / 1e6, 6), "cout cloud = tokens x prix par million")
    check(s["local"]["cost_usd"] == 0.0, "cout local = 0")
    check(t.summary()["cloud"]["cost_usd"] == 0.0, "paliers gratuits : cout paye 0 par defaut")
    check(estimate_tokens("a" * 40) == 10 and estimate_tokens("") == 0, "estimation de tokens")

    cls = BenchTask("c", "classification", "p", expected="RESOURCE_LEAK")
    check(evaluate(cls, '{"category": "resource_leak"}'), "classification : bonne categorie (insensible a la casse)")
    check(evaluate(cls, '```json\n{"category": "RESOURCE_LEAK"}\n```'), "JSON dans un bloc markdown accepte")
    check(not evaluate(cls, '{"category": "LOGIC_ERROR"}') and not evaluate(cls, "pas du json") and not evaluate(cls, None),
          "mauvaise categorie / non-JSON / vide -> echec")
    pt = BenchTask("p", "patch", "p", check_code="assert avg([]) == 0\nassert avg([2,4]) == 3")
    good = '{"code": "def avg(l):\\n    return sum(l)/len(l) if l else 0"}'
    bad = '{"code": "def avg(l):\\n    return sum(l)/len(l)"}'
    check(evaluate(pt, good), "patch : code correct valide en l'EXECUTANT")
    check(not evaluate(pt, bad), "patch : code toujours bogue rejete")
    check(not evaluate(pt, '{"code": "def avg(l) return"}'), "patch : code invalide rejete")
    check(not _run_code("while True: pass", "", timeout=1), "patch : boucle infinie interrompue par le timeout")
    check(len(TASKS) >= 6 and {t.kind for t in TASKS} == {"classification", "patch"}, "jeu de taches : 2 types")

    class ScriptedRouter:
        def __init__(self, task, policy, tracker, answers):
            self.tracker, self.answers, self.policy = tracker, answers, policy

        def chat(self, prompt, system_prompt="", temperature=0.1):
            tier = "local" if self.policy == "local_only" else "cloud"
            self.tracker.record(LLMCall("x", tier, "m", True, 1.0, 100, 50))
            return self.answers(prompt), "src"

    def perfect(prompt):
        for tk in TASKS:
            if tk.prompt == prompt:
                if tk.kind == "classification":
                    return '{"category": "%s"}' % tk.expected
                return None
        return None

    rows = [run_tier("local", TASKS, lambda task, policy, tracker: ScriptedRouter(task, policy, tracker, lambda p: None)),
            run_tier("cloud", TASKS, lambda task, policy, tracker: ScriptedRouter(task, policy, tracker, perfect))]
    local, cloud = rows
    n_cls = sum(1 for tk in TASKS if tk.kind == "classification")
    check(local["success"] == 0 and cloud["success"] == n_cls, "run_tier : reussites comptees par palier")
    check(cloud["by_kind"]["classification"]["ok"] == n_cls and cloud["by_kind"]["patch"]["ok"] == 0,
          "ventilation par type de tache")
    check(local["cost_paid_usd"] == 0.0 and local["cost_equivalent_usd"] > 0,
          "local : cout paye 0 mais cout equivalent cloud calcule")
    md = render_markdown(rows)
    check("| local |" in md and "| cloud |" in md and "Detail par tache" in md, "tableau Markdown comparatif genere")


if __name__ == "__main__":
    tests = [("A5.1", test_a51_ollama), ("K5.1", test_k51_cloud),
             ("T2.1", test_t21_model_router), ("T2.2", test_t22_measure_compare)]
    passed = 0
    for label, fn in tests:
        try:
            fn()
            passed += 1
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"\n  ❌ ECHEC [{label}] : {e!r}")
        finally:
            conn_mod.httpx.Client = REAL_CLIENT
    print(f"\n{SEP}")
    print(f"  Tests passés  : {passed}/{len(tests)}")
    print(f"  Tests échoués : {len(tests) - passed}/{len(tests)}")
    if passed == len(tests):
        print("  🎉 US10 IA FRUGALE : 100% SUCCÈS !")
    print(SEP)
    sys.exit(0 if passed == len(tests) else 1)
