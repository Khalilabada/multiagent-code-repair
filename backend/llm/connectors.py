"""
backend/llm/connectors.py
Connecteurs LLM unitaires derriere une interface commune :
  - OllamaConnector (A5.1) : modeles locaux (chat + embeddings), sans cout d'API
  - CloudConnector  (K5.1) : API compatible OpenAI (Gemini, Groq, OpenRouter...), avec reessais/backoff
Chaque appel retourne un ConnectorResult ; aucune exception ne remonte a l'appelant.
"""

from __future__ import annotations

import time
from typing import Callable, Optional

import httpx
from pydantic import BaseModel

from llm.usage import estimate_tokens

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
BACKOFF_BASE = 2.0
BACKOFF_MAX = 15.0


class ConnectorResult(BaseModel):
    content: Optional[str] = None
    model: str = ""
    status: Optional[int] = None
    error: Optional[str] = None
    latency_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    estimated: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.content)


def _messages_text(messages: list[dict]) -> str:
    return "\n".join(m.get("content", "") for m in messages)


def retry_delay(headers, attempt: int) -> float:
    """Retry-After si fourni, sinon backoff exponentiel (2 s, 4 s, ... plafonne)."""
    try:
        return min(float((headers or {}).get("retry-after", "")), BACKOFF_MAX)
    except (TypeError, ValueError):
        return min(BACKOFF_BASE * (2 ** attempt), BACKOFF_MAX)


# =============================================================================
# Local : Ollama
# =============================================================================
class OllamaConnector:
    tier = "local"

    def __init__(self, base_url: str, model: str, embed_model: str = "", timeout: float = 60.0, num_ctx: int = 0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embed_model = embed_model
        self.timeout = timeout
        self.num_ctx = num_ctx   # 0 = defaut du modele (souvent 32k : gourmand en memoire)

    @property
    def name(self) -> str:
        return f"{self.model} [Ollama]"

    def list_models(self) -> list[str]:
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=3.0)
            return [m["name"] for m in r.json().get("models", [])] if r.status_code == 200 else []
        except Exception:
            return []

    def is_available(self) -> bool:
        """Vrai si le serveur repond ET que le modele de chat est installe."""
        models = self.list_models()
        if self.model in models:
            return True
        return ":" not in self.model and any(m.split(":")[0] == self.model for m in models)

    def _options(self, temperature: float) -> dict:
        opts = {"temperature": temperature}
        if self.num_ctx:
            opts["num_ctx"] = self.num_ctx
        return opts

    def chat(self, messages: list[dict], temperature: float = 0.1) -> ConnectorResult:
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(
                    f"{self.base_url}/api/chat",
                    json={"model": self.model, "messages": messages, "stream": False,
                          "options": self._options(temperature)},
                )
            elapsed = round(time.perf_counter() - start, 3)
            if res.status_code != 200:
                return ConnectorResult(model=self.model, status=res.status_code, latency_s=elapsed,
                                       error=f"Ollama HTTP {res.status_code}")
            data = res.json()
            content = data.get("message", {}).get("content", "")
            # 0 = prompt servi depuis le cache d'Ollama : ce n'est pas une mesure fiable, on estime
            tin, tout = data.get("prompt_eval_count") or None, data.get("eval_count") or None
            est = tin is None or tout is None
            return ConnectorResult(
                content=content or None, model=self.model, status=200, latency_s=elapsed,
                tokens_in=tin if tin is not None else estimate_tokens(_messages_text(messages)),
                tokens_out=tout if tout is not None else estimate_tokens(content), estimated=est)
        except Exception as e:  # noqa: BLE001
            return ConnectorResult(model=self.model, latency_s=round(time.perf_counter() - start, 3),
                                   error=f"{type(e).__name__}: {e}")

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embeddings locaux (modele OLLAMA_EMBED_MODEL). Leve RuntimeError si indisponible."""
        if not self.embed_model:
            raise RuntimeError("Aucun modele d'embedding configure (OLLAMA_EMBED_MODEL)")
        try:
            r = httpx.post(f"{self.base_url}/api/embed", json={"model": self.embed_model, "input": texts},
                           timeout=self.timeout)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"Ollama injoignable : {e}") from e
        if r.status_code != 200:
            raise RuntimeError(f"Embedding impossible (HTTP {r.status_code}) : modele '{self.embed_model}' installe ?")
        return r.json()["embeddings"]


# =============================================================================
# Cloud : API compatible OpenAI
# =============================================================================
class CloudConnector:
    tier = "cloud"

    def __init__(self, name: str, url: str, api_key: str, model: str, timeout: float = 20.0,
                 max_attempts: int = 3, sleep: Callable[[float], None] = time.sleep):
        self.label = name
        self.url = url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_attempts = max_attempts
        self._sleep = sleep
        self.until = 0.0   # horodatage monotone avant lequel le connecteur est mis en pause
        self.fast_fail = False   # vrai si un autre fournisseur peut prendre le relais : pas de nouvel essai sur 429/timeout

    @property
    def name(self) -> str:
        return f"{self.model} [Cloud]"

    def chat(self, messages: list[dict], temperature: float = 0.1) -> ConnectorResult:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "Multiagent Code Repair",
        }
        payload = {"model": self.model, "messages": messages, "temperature": temperature}
        start = time.perf_counter()
        last = ConnectorResult(model=self.model, error="aucune tentative")
        for attempt in range(self.max_attempts):
            res = None
            retryable = True
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    res = client.post(self.url, headers=headers, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    content = data["choices"][0]["message"]["content"]
                    usage = data.get("usage") or {}
                    tin, tout = usage.get("prompt_tokens"), usage.get("completion_tokens")
                    return ConnectorResult(
                        content=content, model=self.model, status=200,
                        latency_s=round(time.perf_counter() - start, 3),
                        tokens_in=tin if tin is not None else estimate_tokens(_messages_text(messages)),
                        tokens_out=tout if tout is not None else estimate_tokens(content),
                        estimated=tin is None or tout is None)
                retryable = res.status_code in RETRYABLE_STATUS and not (self.fast_fail and res.status_code == 429)
                last = ConnectorResult(model=self.model, status=res.status_code,
                                       error=f"{self.label} HTTP {res.status_code}")
                print(f"⚠️ {self.label} non disponible ({res.status_code}).")
            except Exception as e:  # noqa: BLE001
                last = ConnectorResult(model=self.model, error=f"{type(e).__name__}: {e}")
                print(f"⚠️ Échec {self.label} ({e}).")
                if self.fast_fail:
                    retryable = False   # timeout/réseau : mieux vaut basculer tout de suite que reperdre 20 s
            if not retryable or attempt == self.max_attempts - 1:
                break
            delay = retry_delay(res.headers if res is not None else None, attempt)
            print(f"   Nouvel essai dans {delay:.0f}s ({attempt + 2}/{self.max_attempts})...")
            self._sleep(delay)
        last.latency_s = round(time.perf_counter() - start, 3)
        return last
