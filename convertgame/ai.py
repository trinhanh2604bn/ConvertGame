"""Optional AI labelling with Gemini (free tier works). Needs GEMINI_API_KEYS in .env (keys rotate on quota errors).

The key is read from the environment only; it is sent as a header, never put in URLs or files.
Model can be changed with env GEMINI_MODEL.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .audio import ffmpeg_exe

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
LABELS = ("bgm", "sfx", "voice", "ui")

PROMPT = """You label audio files extracted from a mobile game so a developer can reuse them.
File name: {name}. Duration: {duration}.
Listen and answer JSON only:
{{"label": one of "bgm" (background music / looping track), "sfx" (gameplay sound effect, incl. animal sounds),
"voice" (human speech or singing voice line), "ui" (button click, popup, menu sound),
"description": short English description (max 12 words), "confidence": 0..1}}"""


def gemini_available() -> bool:
    from .keys import gemini_keys
    return bool(gemini_keys())


def _clip_for_upload(path: Path, max_sec: int = 30) -> tuple[bytes, str]:
    """Return (bytes, mime). Long/large files are cut to the first `max_sec` seconds as OGG."""
    exe = ffmpeg_exe()
    if exe and (path.suffix.lower() != ".ogg" or path.stat().st_size > 1_500_000):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "clip.ogg"
            subprocess.run([exe, "-y", "-loglevel", "error", "-i", str(path), "-t", str(max_sec),
                            "-ac", "1", "-c:a", "libvorbis", "-q:a", "3", str(out)],
                           check=True, capture_output=True, timeout=120)
            return out.read_bytes(), "audio/ogg"
    mime = {".wav": "audio/wav", ".mp3": "audio/mp3", ".ogg": "audio/ogg"}.get(path.suffix.lower(), "audio/wav")
    return path.read_bytes(), mime


def label_audio(path: Path, name: str, duration: float | None) -> dict:
    from .keys import generate
    data, mime = _clip_for_upload(path)
    body = {
        "contents": [{"parts": [
            {"text": PROMPT.format(name=name, duration=f"{duration:.1f}s" if duration else "unknown")},
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}},
        ]}],
        "generationConfig": {"response_mime_type": "application/json", "temperature": 0},
    }
    resp, model = generate(body, timeout=120)  # rotates keys / models when one runs out of free quota
    text = resp["candidates"][0]["content"]["parts"][0]["text"]
    out = json.loads(text)
    label = str(out.get("label", "")).lower()
    if label not in LABELS:
        label = "sfx"
    return {"label": label, "description": str(out.get("description", ""))[:120],
            "confidence": float(out.get("confidence", 0.5)), "model": model}
