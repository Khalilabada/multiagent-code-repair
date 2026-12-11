"""
backend/llm/llm_router.py
Routeur LLM centralisé avec architecture Failover (Cloud -> Ollama -> Fallback).
Retourne toujours la réponse ET l'identifiant exact du moteur qui a répondu.
"""

import sys
import time
from pathlib import Path
from typing import Optional
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import settings


# Codes HTTP transitoires : on réessaie avant de basculer sur le modèle local
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
CLOUD_MAX_ATTEMPTS = 3
CLOUD_BACKOFF_BASE = 2.0   # secondes : 2 s, 4 s...
CLOUD_BACKOFF_MAX = 15.0


def _retry_delay(res, attempt: int) -> float:
    """Délai avant nouvel essai : en-tête Retry-After si fourni, sinon backoff exponentiel."""
    if res is not None:
        try:
            return min(float(res.headers.get("retry-after", "")), CLOUD_BACKOFF_MAX)
        except (TypeError, ValueError):
            pass
    return min(CLOUD_BACKOFF_BASE * (2 ** attempt), CLOUD_BACKOFF_MAX)


# Fournisseurs gratuits préconfigurés (API compatibles OpenAI) :
# (nom, URL de base, champ clé, champ modèle) dans l'ordre d'essai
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
    """Client LLM unifié pour tous les agents (Détection, Analyse, Réparation)."""

    def __init__(self):
        self.use_cloud = bool(
            settings.OPENROUTER_API_KEY and settings.OPENROUTER_API_KEY.strip()
        )
        self.cloud_url = f"{settings.OPENROUTER_BASE_URL}/chat/completions"
        self.cloud_model = settings.OPENROUTER_MODEL
        self.api_key = settings.OPENROUTER_API_KEY

        # Chaîne de fournisseurs cloud : principal puis secours (CLOUD2_*, CLOUD3_*)
        self.providers = []
        if self.use_cloud:
            self.providers.append(
                {"name": self.cloud_model, "url": self.cloud_url,
                 "key": self.api_key, "model": self.cloud_model, "until": 0.0}
            )
        for name, base, key_field, model_field in FREE_PRESETS:
            key = getattr(settings, key_field, "").strip()
            model = getattr(settings, model_field, "").strip()
            if key and model:
                self._add_provider(f"{name}/{model}", f"{base}/chat/completions", key, model)
        for n in ("CLOUD2", "CLOUD3"):
            key = getattr(settings, f"{n}_API_KEY", "").strip()
            base = getattr(settings, f"{n}_BASE_URL", "").strip().rstrip("/")
            model = getattr(settings, f"{n}_MODEL", "").strip()
            if key and base and model:
                self._add_provider(model, f"{base}/chat/completions", key, model)
        self.use_cloud = bool(self.providers)
        self.cooldown = getattr(settings, "CLOUD_COOLDOWN", 60)

        self.ollama_url = f"{settings.OLLAMA_BASE_URL}/api/chat"
        self.ollama_model = settings.OLLAMA_MODEL_LIGHT

    @property
    def active_label(self) -> str:
        return f"Cloud ({self.providers[0]['name']})" if self.providers else f"Ollama Local ({self.ollama_model})"

    def _add_provider(self, name: str, url: str, key: str, model: str) -> None:
        if any(p["url"] == url and p["key"] == key and p["model"] == model for p in self.providers):
            return
        self.providers.append({"name": name, "url": url, "key": key, "model": model, "until": 0.0})

    def _call_provider(self, prov: dict, messages: list, temperature: float) -> Optional[str]:
        """Appelle un fournisseur OpenAI-compatible avec réessais sur erreurs transitoires."""
        headers = {
            "Authorization": f"Bearer {prov['key']}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "Multiagent Code Repair",
        }
        payload = {"model": prov["model"], "messages": messages, "temperature": temperature}
        for attempt in range(CLOUD_MAX_ATTEMPTS):
            res = None
            retryable = True
            try:
                with httpx.Client(timeout=20.0) as client:
                    res = client.post(prov["url"], headers=headers, json=payload)
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"]
                retryable = res.status_code in RETRYABLE_STATUS
                print(f"⚠️ {prov['name']} non disponible ({res.status_code}).")
            except Exception as e:
                print(f"⚠️ Échec {prov['name']} ({e}).")
            if not retryable or attempt == CLOUD_MAX_ATTEMPTS - 1:
                break
            delay = _retry_delay(res, attempt)
            print(f"   Nouvel essai dans {delay:.0f}s ({attempt + 2}/{CLOUD_MAX_ATTEMPTS})...")
            time.sleep(delay)
        return None

    def chat(
        self,
        prompt: str,
        system_prompt: str = "Tu réponds uniquement en JSON strict sans markdown.",
        temperature: float = 0.1,
    ) -> tuple[Optional[str], str]:
        """
        Envoie un prompt avec bascule automatique :
          1. Cloud (Groq / OpenRouter)
          2. Ollama local
          3. Fallback statique (None)

        Returns:
            (contenu_reponse | None, source_reelle)
        """
        # --- 1. Fournisseurs cloud, dans l'ordre, avec réessais et mise en pause ---
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        for prov in self.providers:
            if time.monotonic() < prov["until"]:
                continue  # fournisseur récemment épuisé : on ne perd pas de temps dessus
            content = self._call_provider(prov, messages, temperature)
            if content is not None:
                return content, f"{prov['name']} [Cloud]"
            prov["until"] = time.monotonic() + self.cooldown
        if self.providers:
            print("   Bascule Ollama...")

        # --- 2. Fallback automatique Ollama ---
        try:
            with httpx.Client(timeout=60.0) as client:
                payload = {
                    "model": self.ollama_model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "options": {"temperature": temperature},
                }
                res = client.post(self.ollama_url, json=payload)
                if res.status_code == 200:
                    content = res.json().get("message", {}).get("content", "")
                    print(f"🟢 [Secours] Réponse générée par Ollama ({self.ollama_model})")
                    return content, f"{self.ollama_model} [Ollama]"
            print(f"⚠️ Ollama a répondu {res.status_code}.")
        except Exception as e:
            print(f"⚠️ Échec Ollama ({type(e).__name__}: {e}).")

        # --- 3. Aucun LLM disponible ---
        return None, "STATIC_FALLBACK [Non-LLM]"
