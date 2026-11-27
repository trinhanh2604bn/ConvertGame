"""Smoke tests on a synthetic APK (no real game data needed)."""

from __future__ import annotations

import io
import json
import struct
import wave
import zipfile
from pathlib import Path

from PIL import Image

from convertgame.audio import classify
from convertgame.fingerprint import fingerprint
from convertgame.pipeline import run


def _wav(seconds: float, rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(seconds * rate))
    return buf.getvalue()


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(buf, "PNG")
    return buf.getvalue()


def make_apk(path: Path, *, il2cpp: bool = True) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", b"\x03\x00")
        z.writestr("classes.dex", b"dex\n035\x00")
        z.writestr("lib/arm64-v8a/libunity.so", b"\x7fELF")
        if il2cpp:
            z.writestr("lib/arm64-v8a/libil2cpp.so", b"\x7fELF")
            z.writestr("assets/bin/Data/Managed/Metadata/global-metadata.dat", bytes.fromhex("AF1BB1FA") + b"\x00" * 60)
        z.writestr("assets/StreamingAssets/audio/bgm_main.wav", _wav(31))
        z.writestr("assets/StreamingAssets/audio/vo_hero_01.wav", _wav(2))
        z.writestr("assets/StreamingAssets/audio/hit.wav", _wav(0.5))
        z.writestr("assets/StreamingAssets/ui/icon.png", _png())
        z.writestr("assets/StreamingAssets/spine/hero.skel", b"\x00spine")
        z.writestr("assets/StreamingAssets/spine/hero.atlas", b"hero.png\n")
        z.writestr("../evil.txt", b"zip-slip must be ignored")
    return path


def test_fingerprint_unity_il2cpp(tmp_path):
    apk = make_apk(tmp_path / "g.apk")
    root = tmp_path / "x"
    with zipfile.ZipFile(apk) as z:
        z.extractall(root, members=[m for m in z.namelist() if not m.startswith("..")])
    fp = fingerprint(root)
    assert fp.engine == "unity" and fp.variant == "il2cpp"
    assert fp.abis == ["arm64-v8a"]
    assert not any("encrypted" in w for w in fp.warnings)


def test_classify_heuristics():
    assert classify("audio/vo_hero_01.wav", 2)[0] == "voice"
    assert classify("audio/bgm_main.wav", 31)[0] == "bgm"
    assert classify("audio/hit.wav", 0.5)[0] == "sfx"
    assert classify("x.wav", 45)[0] == "bgm"


def test_full_pipeline(tmp_path):
    apk = make_apk(tmp_path / "game.apk")
    ws = tmp_path / "ws"
    result = run(apk, ws, make_zip=True, use_assetripper=False, log=lambda *_: None)

    manifest = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    by_type = manifest["summary"]["by_type"]
    assert by_type.get("audio/bgm") == 1
    assert by_type.get("audio/voice") == 1
    assert by_type.get("audio/sfx") == 1
    assert by_type.get("image") == 1
    assert by_type.get("animation/spine") == 2
    assert (ws / "report.html").exists()
    assert Path(result["zip"]).exists()
    assert not (tmp_path / "evil.txt").exists()
    assert not (ws / "extracted").exists()  # cleaned up by default
