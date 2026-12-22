"""
backend/llm/llm_router.py
Model Router frugal (T2.1) : aiguille chaque tache vers le palier adapte (local Ollama ou cloud)
selon sa complexite et la politique choisie, avec bascule automatique (failover).
Retourne toujours la reponse ET l'identifiant exact du moteur qui a repondu.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import settings
from llm.connectors import CloudConnector, OllamaConnector
from llm.usage import LLMCall, UsageTracker, get_tracker

# Complexite par type de tache : "simple" = peut aller au modele local en politique frugale
TASK_COMPLEXITY = {
    "classification": "simple",
    "analysis": "simple",      # cause racine / taxonomie : sortie courte et structuree
    "detection": "complex",    # lecture d'un fichier entier
    "triage": "complex",       # « vrai bug ? » : même juge que la détection (un modèle faible annulerait ses bugs)
    "patch": "complex",        # generation de correctif + test de reproduction
    "review": "simple",
    "complex": "complex",
}
POLICIES = ("quality", "frugal", "local_only", "cloud_only")

# Fournisseurs gratuits preconfigures (API compatibles OpenAI) :
# (nom, URL de base, champ cle, champ modele) dans l'ordre d'essai
FREE_PRESETS = [
    ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "GEMINI_MODEL"),
    ("Gemini-2", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "GEMINI_MODEL2"),
    ("Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "GROQ_MODEL"),
    ("Groq-2", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "GROQ_MODEL2"),
    ("Mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "MISTRAL_MODEL"),
    ("NVIDIA", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", "NVIDIA_MODEL"),
    ("OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_FREE_API_KEY", "OPENROUTER_FREE_MODEL"),
]


class LLMRouter:
    """Client LLM unifie pour tous les agents (Detection, Analyse, Reparation)."""

    # Mesures partagées par tous les routeurs du processus (detecteur, analyse, patch, tri) :
    # (url, modele) -> {"n": appels, "fails": echecs, "ema": latence moyenne lissee des appels reussis}
    _STATS: dict = {}
    # Pause après un 429, partagée par compte : un quota épuisé vu par un agent (détection) l'est pour tous (tri, patch...)
    _UNTIL: dict = {}
    _NEUTRAL_LATENCY = 8.0      # a priori pour un fournisseur encore peu mesure (s)
    _MIN_SAMPLES = 2

    def __init__(self, task: str = "complex", policy: str | None = None,
                 tracker: UsageTracker | None = None):
        self.task = task
        self.policy = (policy or getattr(settings, "ROUTING_POLICY", "quality")).lower()
        if self.policy not in POLICIES:
            raise ValueError(f"Politique de routage inconnue : {self.policy} (attendu : {', '.join(POLICIES)})")
        self.tracker = tracker or get_tracker()

        # --- Palier local (A5.1) ---
        # Détection : un modèle local plus capable (mesuré : le 3B ne trouve rien, le 7B trouve 1 bug réel sur 4)
        local_model = settings.OLLAMA_MODEL_LIGHT
        if task in ("detection", "triage") and getattr(settings, "OLLAMA_DETECT_MODEL", ""):
            local_model = settings.OLLAMA_DETECT_MODEL
        self.local = OllamaConnector(settings.OLLAMA_BASE_URL, local_model,
                                     embed_model=settings.OLLAMA_EMBED_MODEL,
                                     timeout=120.0 if task in ("detection", "triage") else 60.0,
                                     num_ctx=getattr(settings, "OLLAMA_NUM_CTX", 0),
                                     keep_alive=getattr(settings, "OLLAMA_KEEP_ALIVE", ""))
        self.ollama_model = local_model
        self.ollama_url = f"{settings.OLLAMA_BASE_URL}/api/chat"

        # --- Palier cloud (K5.1) : principal historique, puis fournisseurs gratuits, puis CLOUD2/3 ---
        self.cloud: list[CloudConnector] = []
        main_key = (settings.OPENROUTER_API_KEY or "").strip()
        base = (settings.OPENROUTER_BASE_URL or "").strip().rstrip("/")
        if main_key and base and (settings.OPENROUTER_MODEL or "").strip():
            self._add_cloud(settings.OPENROUTER_MODEL, f"{base}/chat/completions", main_key, settings.OPENROUTER_MODEL)
        for name, url, key_field, model_field in FREE_PRESETS:
            key = getattr(settings, key_field, "").strip()
            model = getattr(settings, model_field, "").strip()
            if key and model:
                self._add_cloud(f"{name}/{model}", f"{url}/chat/completions", key, model)
        for n in ("CLOUD2", "CLOUD3", "CLOUD4", "CLOUD5"):
            key = getattr(settings, f"{n}_API_KEY", "").strip()
            base = getattr(settings, f"{n}_BASE_URL", "").strip().rstrip("/")
            model = getattr(settings, f"{n}_MODEL", "").strip()
            if key and base and model:
                self._add_cloud(f"{n}/{model}", f"{base}/chat/completions", key, model)
        self.cooldown = getattr(settings, "CLOUD_COOLDOWN", 60)
        self.use_cloud = bool(self.cloud) and self.policy != "local_only"
        self.cloud_model = self.cloud[0].model if self.cloud else ""

    # ------------------------------------------------------------------
    def _add_cloud(self, label: str, url: str, key: str, model: str) -> None:
        if any(c.url == url and c.api_key == key and c.model == model for c in self.cloud):
            return
        self.cloud.append(CloudConnector(label, url, key, model))

    @property
    def providers(self) -> list[dict]:
        """Vue simple des connecteurs cloud actifs (diagnostic)."""
        return [{"name": c.label, "url": c.url, "model": c.model} for c in self.cloud]

    @property
    def active_label(self) -> str:
        if self.use_cloud:
            return f"Cloud ({self.cloud[0].label})"
        return f"Ollama Local ({self.ollama_model})"

    def tier_order(self) -> list[str]:
        """Ordre des paliers pour cette tache selon la politique (T2.1)."""
        complexity = TASK_COMPLEXITY.get(self.task, "complex")
        if self.policy == "local_only":
            return ["local"]
        if self.policy == "cloud_only":
            return ["cloud"]
        if self.policy == "frugal" and complexity == "simple":
            return ["local", "cloud"]
        if getattr(self, "task", "") in ("detection", "triage") and self._preferred_names():
            # Mesuré : les modèles cloud non préférés répondent « [] » ; le modèle local trouve parfois le bug
            return ["cloud_preferred", "local", "cloud_others"]
        return ["cloud", "local"]

    @staticmethod
    def _preferred_names() -> list[str]:
        return [w.strip().lower() for w in getattr(settings, "DETECT_PREFERRED_MODELS", "").split(",") if w.strip()]

    @classmethod
    def _is_preferred(cls, conn) -> bool:
        model = (getattr(conn, "model", "") or "").lower()
        return any(w in model for w in cls._preferred_names())

    # ------------------------------------------------------------------
    def chat(
        self,
        prompt: str,
        system_prompt: str = "Tu réponds uniquement en JSON strict sans markdown.",
        temperature: float = 0.1,
    ) -> tuple[str | None, str]:
        """
        Envoie un prompt au premier palier disponible selon la politique, avec bascule :
        Returns: (contenu_reponse | None, source_reelle)
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        for tier in self.tier_order():
            if tier == "cloud":
                out = self._try_cloud(messages, temperature)
            elif tier == "cloud_preferred":
                out = self._try_preferred_waiting(messages, temperature)
            elif tier == "cloud_others":
                out = self._try_cloud(messages, temperature, only="others")
            else:
                out = self._try_local(messages, temperature)
            if out is not None:
                return out
        return None, "STATIC_FALLBACK [Non-LLM]"

    @staticmethod
    def _key(conn):
        # Le compte compte aussi : deux clés du même fournisseur ont des quotas (et des pannes) distincts
        import hashlib
        account = hashlib.sha256((getattr(conn, "api_key", "") or "").encode()).hexdigest()[:8]
        return (getattr(conn, "url", ""), getattr(conn, "model", "") or getattr(conn, "label", ""), account)

    @classmethod
    def _note(cls, conn, res) -> None:
        st = cls._STATS.setdefault(cls._key(conn), {"n": 0, "fails": 0, "ema": None})
        st["n"] += 1
        if getattr(res, "ok", False):
            lat = float(getattr(res, "latency_s", 0.0) or 0.0)
            st["ema"] = lat if st["ema"] is None else 0.6 * st["ema"] + 0.4 * lat
        else:
            st["fails"] += 1

    @classmethod
    def _cost(cls, conn) -> float:
        """Cout attendu d'un appel : latence mesuree (ou a priori neutre) + penalite proportionnelle aux echecs."""
        st = cls._STATS.get(cls._key(conn))
        if not st or st["n"] < cls._MIN_SAMPLES:
            return cls._NEUTRAL_LATENCY
        lat = st["ema"] if st["ema"] is not None else cls._NEUTRAL_LATENCY * 4
        return lat + 30.0 * (st["fails"] / st["n"])

    def _ordered_cloud(self) -> list:
        """Ordre d'essai : le fournisseur le plus rapide et le plus fiable d'abord (ordre configure en cas d'egalite)."""
        ordered = sorted(self.cloud, key=self._cost) if getattr(settings, "ROUTER_ADAPTIVE", True) else list(self.cloud)
        if getattr(self, "task", "") in ("detection", "triage"):
            # Rapide n'est pas bon : un modele qui repond « [] » tout de suite gagnerait le tri par latence
            wanted = [w.strip().lower() for w in getattr(settings, "DETECT_PREFERRED_MODELS", "").split(",") if w.strip()]

            def rank(conn) -> int:
                model = (getattr(conn, "model", "") or "").lower()
                return next((i for i, w in enumerate(wanted) if w in model), len(wanted))
            ordered.sort(key=rank)   # tri stable : l'ordre adaptatif departage le reste
        return ordered

    def _try_cloud(self, messages: list, temperature: float, only: str = ""):
        for c in self.cloud:
            c.until = max(c.until, LLMRouter._UNTIL.get(self._key(c), 0.0))
        conns = self._ordered_cloud()
        if only == "preferred":
            conns = [c for c in conns if self._is_preferred(c)]
        elif only == "others":
            conns = [c for c in conns if not self._is_preferred(c)]
        for conn in conns:
            if time.monotonic() < conn.until:
                continue  # fournisseur recemment epuise : on ne perd pas de temps dessus
            # Un autre fournisseur est disponible : sur quota (429) ou timeout, on bascule sans réessayer ici
            conn.fast_fail = any(c is not conn and time.monotonic() >= c.until for c in self.cloud)
            res = conn.chat(messages, temperature)
            self._note(conn, res)
            self._record("cloud", conn.label, res)
            if res.ok:
                return res.content, conn.name
            # Pause égale au délai annoncé (15 s pour une limite par minute, 15 min pour un quota du jour)
            wait = getattr(res, "retry_after", None)
            pause = max(1.0, float(wait)) if isinstance(wait, (int, float)) else self.cooldown
            conn.until = time.monotonic() + pause
            LLMRouter._UNTIL[self._key(conn)] = conn.until
        if conns and not only:
            print("   Cloud indisponible.")
        return None

    def _try_preferred_waiting(self, messages: list, temperature: float):
        """Détection : si le bon modèle est seulement limité par minute, on l'attend plutôt que
        de passer à un modèle qui répond « [] » (mesuré : gpt-oss-120b 4/4, modèle local 1/4)."""
        max_wait = float(getattr(settings, "DETECT_MAX_WAIT", 30) or 0)
        rounds = int(getattr(settings, "DETECT_WAIT_ROUNDS", 3) or 0)
        for attempt in range(rounds + 1):
            out = self._try_cloud(messages, temperature, only="preferred")
            if out is not None or attempt == rounds:
                return out
            now = time.monotonic()
            waits = [c.until - now for c in self.cloud if self._is_preferred(c) and c.until > now]
            if not waits or min(waits) > max_wait:
                return None   # aucun modèle préféré, ou quota du jour : on passe au palier suivant
            delay = min(waits) + 0.5
            print(f"   Modèle de détection limité par minute : attente {delay:.0f}s puis nouvel essai.")
            self._sleep(delay)
        return None

    @staticmethod
    def _sleep(seconds: float) -> None:
        time.sleep(seconds)

    def _try_local(self, messages: list, temperature: float):
        res = self.local.chat(messages, temperature)
        self._record("local", self.local.model, res)
        if res.ok:
            print(f"🟢 Réponse générée en local par Ollama ({self.ollama_model})")
            return res.content, self.local.name
        print(f"⚠️ Ollama indisponible ({res.error or res.status}).")
        return None

    def _record(self, tier: str, provider: str, res) -> None:
        self.tracker.record(LLMCall(
            task=self.task, tier=tier, provider=provider, ok=res.ok, latency_s=res.latency_s,
            tokens_in=res.tokens_in, tokens_out=res.tokens_out, estimated=res.estimated))
