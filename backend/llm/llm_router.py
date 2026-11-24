"""
backend/llm/llm_router.py
Routeur LLM centralisé avec architecture Failover (Cloud -> Ollama -> Fallback).
Retourne toujours la réponse ET l'identifiant exact du moteur qui a répondu.
"""

import sys
from pathlib import Path
from typing import Optional
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import settings


class LLMRouter:
    """Client LLM unifié pour tous les agents (Détection, Analyse, Réparation)."""

    def __init__(self):
        self.use_cloud = bool(
            settings.OPENROUTER_API_KEY and settings.OPENROUTER_API_KEY.strip()
        )
        self.cloud_url = f"{settings.OPENROUTER_BASE_URL}/chat/completions"
        self.cloud_model = settings.OPENROUTER_MODEL
        self.api_key = settings.OPENROUTER_API_KEY

        self.ollama_url = f"{settings.OLLAMA_BASE_URL}/api/chat"
        self.ollama_model = settings.OLLAMA_MODEL_LIGHT

    @property
    def active_label(self) -> str:
        return f"Cloud ({self.cloud_model})" if self.use_cloud else f"Ollama Local ({self.ollama_model})"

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
        # --- 1. Tentative Cloud ---
        if self.use_cloud:
            try:
                with httpx.Client(timeout=20.0) as client:
                    headers = {
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "http://localhost:8000",
                        "X-Title": "Multiagent Code Repair",
                    }
                    payload = {
                        "model": self.cloud_model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": temperature,
                    }
                    res = client.post(self.cloud_url, headers=headers, json=payload)
                    if res.status_code == 200:
                        content = res.json()["choices"][0]["message"]["content"]
                        return content, f"{self.cloud_model} [Cloud]"
                    print(f"⚠️ Cloud non disponible ({res.status_code}). Bascule Ollama...")
            except Exception as e:
                print(f"⚠️ Échec Cloud ({e}). Bascule Ollama...")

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
        except Exception:
            pass

        # --- 3. Aucun LLM disponible ---
        return None, "STATIC_FALLBACK [Non-LLM]"
