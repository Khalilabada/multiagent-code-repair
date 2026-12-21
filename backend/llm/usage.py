"""
backend/llm/usage.py
Mesure de l'usage LLM (T2.2) : appels, tokens, latence, cout, par palier (local / cloud).
Un suivi partage (`usage_tracker`) est alimente par le routeur a chaque appel.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional


def estimate_tokens(text: str) -> int:
    """Estimation grossiere (~4 caracteres par token) quand l'API ne donne pas l'usage reel."""
    return max(1, len(text or "") // 4) if text else 0


@dataclass
class LLMCall:
    task: str
    tier: str                 # "local" | "cloud"
    provider: str             # nom du modele / fournisseur
    ok: bool
    latency_s: float
    tokens_in: int = 0
    tokens_out: int = 0
    estimated: bool = False   # tokens estimes (pas fournis par l'API)


@dataclass
class UsageTracker:
    calls: list[LLMCall] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, call: LLMCall) -> None:
        with self._lock:
            self.calls.append(call)

    def reset(self) -> None:
        with self._lock:
            self.calls.clear()

    def summary(self, price_in_per_m: float = 0.0, price_out_per_m: float = 0.0) -> dict:
        """
        Agrege par palier. Le cout = tokens x prix par million de tokens fournis
        (0 pour le local et pour les paliers gratuits ; passer un prix de reference
        pour obtenir le cout equivalent d'un modele cloud payant).
        """
        out: dict[str, dict] = {}
        with self._lock:
            snapshot = list(self.calls)
        for c in snapshot:
            t = out.setdefault(c.tier, {"calls": 0, "ok": 0, "tokens_in": 0, "tokens_out": 0, "latency_s": 0.0})
            t["calls"] += 1
            t["ok"] += int(c.ok)
            t["tokens_in"] += c.tokens_in
            t["tokens_out"] += c.tokens_out
            t["latency_s"] += c.latency_s
        for tier, t in out.items():
            t["latency_s"] = round(t["latency_s"], 3)
            t["avg_latency_s"] = round(t["latency_s"] / t["calls"], 3) if t["calls"] else 0.0
            t["success_rate"] = round(t["ok"] / t["calls"], 3) if t["calls"] else 0.0
            t["cost_usd"] = 0.0 if tier == "local" else round(
                (t["tokens_in"] * price_in_per_m + t["tokens_out"] * price_out_per_m) / 1_000_000, 6)
        return out

    def breakdown(self) -> dict:
        """Totaux par tâche (détection, analyse, patch...) et par modèle : où part le budget LLM ?"""
        with self._lock:
            snapshot = list(self.calls)
        out: dict[str, dict] = {"by_task": {}, "by_model": {}}
        for key, field_name in (("by_task", "task"), ("by_model", "provider")):
            for c in snapshot:
                t = out[key].setdefault(getattr(c, field_name) or "?", {
                    "calls": 0, "failed": 0, "tokens_in": 0, "tokens_out": 0, "latency_s": 0.0})
                t["calls"] += 1
                t["failed"] += int(not c.ok)
                t["tokens_in"] += c.tokens_in
                t["tokens_out"] += c.tokens_out
                t["latency_s"] = round(t["latency_s"] + c.latency_s, 2)
        out["totals"] = {"calls": len(snapshot), "failed": sum(1 for c in snapshot if not c.ok),
                         "tokens_in": sum(c.tokens_in for c in snapshot),
                         "tokens_out": sum(c.tokens_out for c in snapshot),
                         "latency_s": round(sum(c.latency_s for c in snapshot), 2),
                         "tokens_estimated": any(c.estimated for c in snapshot)}
        return out


usage_tracker = UsageTracker()


def get_tracker() -> UsageTracker:
    return usage_tracker
