"""
Cache des réponses du détecteur LLM (vitesse).

Relancer l'analyse d'un dépôt, ou répéter le benchmark, renvoyait au LLM des morceaux de code identiques :
jusqu'à 100 appels et plusieurs minutes, ralentis par les quotas gratuits. La réponse est gardée sous
l'empreinte SHA-256 du prompt COMPLET (code, chemin, signaux du linter, contexte, consignes) : si l'un change,
l'empreinte change et le LLM est rappelé. Aucune clé ni aucun secret n'est stocké, seulement le code analysé
(déjà présent dans workspace_temp) et la réponse.

Fiabilité : seule une réponse d'un modèle de détection préféré (DETECT_PREFERRED_MODELS) est gardée. La réponse
d'un modèle faible, vide OU partielle (un faux défaut, le vrai bug raté), empêcherait le bon modèle de relire
ce morceau pendant DETECT_CACHE_DAYS.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from core.config import settings


def _dir() -> Path:
    return Path(settings.WORKSPACE_DIR).resolve() / ".detect_cache"


def _key(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8", errors="ignore")).hexdigest()


def _preferred(source: str) -> bool:
    wanted = [w.strip().lower() for w in f"{settings.DETECT_PREFERRED_MODELS},{settings.DETECT_STRONG_MODELS},{settings.TRIAGE_STRONG_MODELS}".split(",") if w.strip()]
    return any(w in (source or "").lower() for w in wanted)


def _weak_silence(raw: str, source: str) -> bool:
    """« Rien trouvé » d'un modèle rapide autre que le premier préféré : gemini flash-lite rate 9 vrais bugs sur 12 (mesuré).
    Gardé, ce silence était rejoué à chaque relance pendant DETECT_CACHE_DAYS."""
    trusted = f"{settings.DETECT_PREFERRED_MODELS.split(',')[0]},{settings.DETECT_STRONG_MODELS},{settings.TRIAGE_STRONG_MODELS}"
    model = source.lower().split(" [")[0]   # fin exacte : « flash-lite » contient « flash »
    return "{" not in raw and not any(model.endswith(w.strip().lower()) for w in trusted.split(",") if w.strip())


def get(prompt: str) -> str | None:
    """Réponse brute déjà obtenue pour ce prompt exact, ou None (absente, expirée, illisible, cache désactivé)."""
    if not settings.DETECT_CACHE:
        return None
    path = _dir() / f"{_key(prompt)}.json"
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - float(entry.get("at", 0)) > settings.DETECT_CACHE_DAYS * 86400:
        return None
    raw = entry.get("raw")
    if not isinstance(raw, str) or not raw or _weak_silence(raw, str(entry.get("model", ""))):
        return None
    return raw


def put(prompt: str, raw: str, source: str, empty: bool) -> None:
    """Garde la réponse (écriture atomique : sûre avec les appels de détection parallèles)."""
    if not settings.DETECT_CACHE or not raw or source == "cache":
        return
    if not _preferred(source) or _weak_silence(raw, source):
        return
    folder = _dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        final = folder / f"{_key(prompt)}.json"
        tmp = folder / f"{final.stem}.{os.getpid()}.{time.monotonic_ns()}.tmp"
        tmp.write_text(json.dumps({"raw": raw, "model": source, "at": time.time()}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, final)
    except OSError:
        pass   # un cache qui échoue ne doit jamais casser la détection
