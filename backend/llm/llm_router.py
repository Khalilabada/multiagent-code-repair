"""
backend/llm/llm_router.py
Model Router frugal (T2.1) : aiguille chaque tache vers le palier adapte (local Ollama ou cloud)
selon sa complexite et la politique choisie, avec bascule automatique (failover).
Retourne toujours la reponse ET l'identifiant exact du moteur qui a repondu.
"""

import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import settings
from llm.connectors import CloudConnector, OllamaConnector
from llm.usage import LLMCall, UsageTracker, get_tracker

# Complexite par type de tache : "simple" = peut aller au modele local en politique frugale
TASK_COMPLEXITY = {
    "classification": "simple",
    "analysis": "simple",      # cause racine / taxonomie : sortie courte et structuree
    "detection": "complex",    # lecture d'un fichier entier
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

    def __init__(self, task: str = "complex", policy: Optional[str] = None,
                 tracker: Optional[UsageTracker] = None):
        self.task = task
        self.policy = (policy or getattr(settings, "ROUTING_POLICY", "quality")).lower()
        if self.policy not in POLICIES:
            raise ValueError(f"Politique de routage inconnue : {self.policy} (attendu : {', '.join(POLICIES)})")
        self.tracker = tracker or get_tracker()

        # --- Palier local (A5.1) ---
        self.local = OllamaConnector(settings.OLLAMA_BASE_URL, settings.OLLAMA_MODEL_LIGHT,
                                     embed_model=settings.OLLAMA_EMBED_MODEL,
                                     num_ctx=getattr(settings, "OLLAMA_NUM_CTX", 0))
        self.ollama_model = settings.OLLAMA_MODEL_LIGHT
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
        for n in ("CLOUD2", "CLOUD3"):
            key = getattr(settings, f"{n}_API_KEY", "").strip()
            base = getattr(settings, f"{n}_BASE_URL", "").strip().rstrip("/")
            model = getattr(settings, f"{n}_MODEL", "").strip()
            if key and base and model:
                self._add_cloud(model, f"{base}/chat/completions", key, model)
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
        return ["cloud", "local"]

    # ------------------------------------------------------------------
    def chat(
        self,
        prompt: str,
        system_prompt: str = "Tu réponds uniquement en JSON strict sans markdown.",
        temperature: float = 0.1,
    ) -> tuple[Optional[str], str]:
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
            else:
                out = self._try_local(messages, temperature)
            if out is not None:
                return out
        return None, "STATIC_FALLBACK [Non-LLM]"

    def _try_cloud(self, messages: list, temperature: float):
        for conn in self.cloud:
            if time.monotonic() < conn.until:
                continue  # fournisseur recemment epuise : on ne perd pas de temps dessus
            res = conn.chat(messages, temperature)
            self._record("cloud", conn.label, res)
            if res.ok:
                return res.content, conn.name
            conn.until = time.monotonic() + self.cooldown
        if self.cloud:
            print("   Cloud indisponible.")
        return None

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
