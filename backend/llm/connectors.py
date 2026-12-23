"""
backend/llm/connectors.py
Connecteurs LLM unitaires derriere une interface commune :
  - OllamaConnector (A5.1) : modeles locaux (chat + embeddings), sans cout d'API
  - CloudConnector  (K5.1) : API compatible OpenAI (Gemini, Groq, OpenRouter...), avec reessais/backoff
Chaque appel retourne un ConnectorResult ; aucune exception ne remonte a l'appelant.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from functools import lru_cache

import httpx
from pydantic import BaseModel

from llm.usage import estimate_tokens

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
BACKOFF_BASE = 2.0
BACKOFF_MAX = 15.0


class ConnectorResult(BaseModel):
    content: str | None = None
    model: str = ""
    status: int | None = None
    error: str | None = None
    latency_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    estimated: bool = False
    retry_after: float | None = None   # délai annoncé par le fournisseur sur un refus (429), en secondes
    requests_left: int | None = None   # demandes restantes du jour, quand le fournisseur l'indique (Groq)

    @property
    def ok(self) -> bool:
        return bool(self.content)


@lru_cache(maxsize=4)
def _http(client_class) -> httpx.Client:
    """Client HTTP partagé (utilisable par plusieurs threads) : rouvrir une connexion TLS à chaque appel LLM
    coûtait 0,8 s mesurées. La classe sert de clé : un test qui la remplace obtient son propre client."""
    return client_class(limits=httpx.Limits(keepalive_expiry=60))


def _messages_text(messages: list[dict]) -> str:
    return "\n".join(m.get("content", "") for m in messages)


_WAIT_TEXT = re.compile(r"(?:try again|retry)\s+in\s+((?:\d+(?:\.\d+)?h)?(?:\d+(?:\.\d+)?m(?!s))?(?:\d+(?:\.\d+)?s)?)",
                        re.IGNORECASE)
_WAIT_FIELD = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')


def announced_wait(headers, body: str) -> float | None:
    """Délai demandé par le fournisseur : en-tête Retry-After, « try again in 1m2.5s » (Groq), retryDelay (Gemini)."""
    try:
        value = float((headers or {}).get("retry-after", ""))
        if value >= 0:
            return value
    except (TypeError, ValueError):
        pass
    m = _WAIT_TEXT.search(body or "")
    if m and m.group(1):
        total = 0.0
        for amount, unit in re.findall(r"(\d+(?:\.\d+)?)([hms])", m.group(1)):
            total += float(amount) * {"h": 3600, "m": 60, "s": 1}[unit]
        return total
    m = _WAIT_FIELD.search(body or "")
    return float(m.group(1)) if m else None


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

    def __init__(self, base_url: str, model: str, embed_model: str = "", timeout: float = 60.0, num_ctx: int = 0,
                 keep_alive: str = ""):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embed_model = embed_model
        self.timeout = timeout
        self.num_ctx = num_ctx   # 0 = defaut du modele (souvent 32k : gourmand en memoire)
        self.keep_alive = keep_alive   # "" = defaut d'Ollama (5 min)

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
            body = {"model": self.model, "messages": messages, "stream": False,
                    "options": self._options(temperature)}
            if self.keep_alive:
                body["keep_alive"] = self.keep_alive
            res = _http(httpx.Client).post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout)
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
        if "openrouter.ai" in self.url:
            # Réflexion cachée des modèles gratuits (mesuré : 9 000 jetons et 110 à 166 s par appel), et notre délai
            # ne la coupe pas : OpenRouter envoie des octets de maintien pendant l'attente
            payload["reasoning"] = {"enabled": False}
        start = time.perf_counter()
        last = ConnectorResult(model=self.model, error="aucune tentative")
        for attempt in range(self.max_attempts):
            res = None
            retryable = True
            try:
                res = _http(httpx.Client).post(self.url, headers=headers, json=payload, timeout=self.timeout)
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
                        estimated=tin is None or tout is None,
                        requests_left=int(left) if (left := (getattr(res, "headers", None) or {}).get(
                            "x-ratelimit-remaining-requests", "")).isdigit() else None)
                retryable = res.status_code in RETRYABLE_STATUS and not (self.fast_fail and res.status_code == 429)
                wait = None
                if res.status_code == 429:
                    try:
                        wait = announced_wait(res.headers, res.text)
                    except Exception:  # noqa: BLE001
                        wait = None
                last = ConnectorResult(model=self.model, status=res.status_code, retry_after=wait,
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
