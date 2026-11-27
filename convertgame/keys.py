"""Gemini key pool for free-tier keys: rotate to the next key when one runs out of quota.

.env:
  GEMINI_API_KEYS=key1,key2,key3      (comma / space / semicolon separated; GEMINI_API_KEY also counted)
  GEMINI_MODELS=gemini-flash-latest,gemini-flash-lite-latest   (optional fallback chain, first = preferred)

On HTTP 429 / RESOURCE_EXHAUSTED the key is rested: per-minute limits for the delay Google returns
(RetryInfo, default 60 s), per-day limits until the next quota reset (midnight Pacific ≈ 08:00 UTC).
Invalid/blocked keys (400/401/403 with API_KEY errors) rest 24 h. Resting state survives restarts in
~/.convertgame/gemini_keys.json (keys are stored only as short hashes, never in clear).
When every key is resting for a model, the next model in GEMINI_MODELS is tried.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# measured 2026-11-10 with free-tier keys: 3.5-flash answers in ~2.5 s; *-flash-latest / 3.8-flash stalled;
# 2.5-flash(-lite) return 404 "no longer available to new users". Unavailable/stalling models are skipped automatically.
DEFAULT_MODELS = ["gemini-3.5-flash", "gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-flash-latest"]
STATE_FILE = Path(os.environ.get("CONVERTGAME_HOME", Path.home() / ".convertgame")) / "gemini_keys.json"

_lock = threading.Lock()
_cursor = 0


class AllKeysExhausted(RuntimeError):
    pass


def gemini_keys() -> list[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "") + "," + os.environ.get("GEMINI_API_KEY", "")
    out: list[str] = []
    for k in re.split(r"[,\s;]+", raw):
        k = k.strip().strip("\"'")
        if k and k not in out:
            out.append(k)
    return out


def gemini_models() -> list[str]:
    env = os.environ.get("GEMINI_MODELS") or os.environ.get("GEMINI_MODEL")
    models = [m.strip() for m in re.split(r"[,\s;]+", env or "") if m.strip()]
    return models or list(DEFAULT_MODELS)


def _kid(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _next_daily_reset(now: float) -> float:
    """Gemini daily quotas reset at midnight Pacific time; 08:00 UTC is a safe approximation (PST)."""
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    reset = dt.replace(hour=8, minute=0, second=0, microsecond=0)
    if reset <= dt:
        reset += timedelta(days=1)
    return reset.timestamp()


def _rest(key: str, model: str, until: float, reason: str) -> None:
    with _lock:
        st = _load()
        st.setdefault(_kid(key), {})[model] = {"until": until, "reason": reason}
        _save(st)


def _resting(key: str, model: str, now: float) -> bool:
    st = _load().get(_kid(key), {})
    info = st.get(model) or st.get("*")
    return bool(info and info.get("until", 0) > now)


def classify_error(code: int, body: str) -> tuple[str, float]:
    """(kind, rest_seconds): kind ∈ minute | day | invalid | retry | fatal."""
    low = body.lower()
    if code == 429 or "resource_exhausted" in low or "quota" in low:
        if re.search(r"per ?day|perday|daily", body, re.I):
            return "day", 0.0
        m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
        return "minute", float(m.group(1)) + 1 if m else 61.0
    if code in (400, 401, 403) and re.search(r"api[_ ]key|permission|disabled|blocked|not valid", low):
        return "invalid", 24 * 3600.0
    if code == 404 or "no longer available" in low or "is not found for api version" in low:
        return "model_gone", 7 * 24 * 3600.0  # model retired / not offered to this project: skip it
    if code in (500, 502, 503, 504):
        return "retry", 0.0
    return "fatal", 0.0


def _model_resting(model: str, now: float) -> bool:
    info = _load().get("_models", {}).get(model)
    return bool(info and info.get("until", 0) > now)


def _rest_model(model: str, until: float, reason: str) -> None:
    with _lock:
        st = _load()
        st.setdefault("_models", {})[model] = {"until": until, "reason": reason}
        _save(st)


def _post_stream(model: str, key: str, body: dict, idle_timeout: float) -> dict:
    """streamGenerateContent (SSE): bytes keep flowing on long answers, so a short idle timeout catches
    stalled/overloaded models without cutting off a long GDD. Returns a generateContent-shaped dict."""
    url = API.format(model=model).replace(":generateContent", ":streamGenerateContent") + "?alt=sse"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    texts: list[str] = []
    finish, usage = None, None
    with urllib.request.urlopen(req, timeout=idle_timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            chunk = json.loads(line[5:].strip() or "{}")
            cand = (chunk.get("candidates") or [{}])[0]
            for p in (cand.get("content") or {}).get("parts") or []:
                if p.get("text") and not p.get("thought"):
                    texts.append(p["text"])
            finish = cand.get("finishReason") or finish
            usage = chunk.get("usageMetadata") or usage
    return {"candidates": [{"content": {"parts": [{"text": "".join(texts)}]}, "finishReason": finish}],
            "usageMetadata": usage}


def status() -> dict:
    """For the UI: how many keys, how many resting now per model (no key values)."""
    now = time.time()
    keys = gemini_keys()
    models = gemini_models()
    return {"keys": len(keys), "models": models,
            "resting": {m: sum(_resting(k, m, now) for k in keys) for m in models},
            "models_skipped": [m for m in models if _model_resting(m, now)]}


def generate(body: dict, models: list[str] | None = None, timeout: int = 120, log=None) -> tuple[dict, str]:
    """Stream generateContent, rotating keys on quota errors and moving to the next model when one is
    retired (404) or stalls (no data for `timeout` seconds). Returns (response, model)."""
    global _cursor
    keys = gemini_keys()
    if not keys:
        raise RuntimeError("Chưa có key Gemini: điền GEMINI_API_KEYS trong .env")
    errors: list[str] = []
    for model in models or gemini_models():
        if _model_resting(model, time.time()):
            continue
        tried = 0
        server_retries = 0
        stalls = 0
        with _lock:
            start = _cursor
            _cursor = (_cursor + 1) % len(keys)  # spread load: each call starts at the next key
        i = 0
        while tried < len(keys):
            key = keys[(start + i) % len(keys)]
            i += 1
            now = time.time()
            if _resting(key, model, now):
                tried += 1
                continue
            try:
                return _post_stream(model, key, body, timeout), model
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")[:2000]
                kind, secs = classify_error(e.code, text)
                label = f"key#{(start + i - 1) % len(keys) + 1}"
                if kind == "model_gone":
                    _rest_model(model, now + secs, f"model unavailable ({e.code})")
                    errors.append(f"{model}: unavailable")
                    if log:
                        log(f"gemini: {model} unavailable for these keys, trying next model")
                    break
                if kind == "minute":
                    _rest(key, model, now + secs, "per-minute quota")
                elif kind == "day":
                    _rest(key, model, _next_daily_reset(now), "daily quota")
                elif kind == "invalid":
                    _rest(key, "*", now + secs, f"invalid key ({e.code})")
                elif kind == "retry" and server_retries < 2:
                    server_retries += 1
                    time.sleep(3 * server_retries)
                    i -= 1  # same key again after a short wait
                    continue
                elif kind == "fatal":
                    raise RuntimeError(f"Gemini {model} HTTP {e.code}: {text[:300]}") from None
                errors.append(f"{model} {label}: {kind}")
                if log:
                    log(f"gemini: {label} {kind} on {model}, switching key")
                tried += 1
            except (TimeoutError, OSError) as e:  # socket.timeout / URLError(timeout) / connection reset
                reason = getattr(e, "reason", e)
                if isinstance(reason, TimeoutError) or "timed out" in str(e).lower():
                    stalls += 1
                    errors.append(f"{model}: no data for {timeout}s")
                    if stalls >= 2:  # model is stalling, not the key: rest it and move on
                        _rest_model(model, time.time() + 15 * 60, "stalled")
                        if log:
                            log(f"gemini: {model} stalled twice, resting it 15 min")
                        break
                else:
                    errors.append(f"{model}: network {e}")
                tried += 1
        else:
            if log:
                log(f"gemini: all {len(keys)} keys resting for {model}, trying next model")
    raise AllKeysExhausted("Mọi key Gemini đều đang hết lượt (" + "; ".join(errors[-6:]) + "). "
                           "Thử lại sau hoặc thêm key.")
