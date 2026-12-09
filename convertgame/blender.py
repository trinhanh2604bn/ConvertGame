"""Headless Blender for GLB → FBX (Blender 4.5 LTS; see tools/README.md).

Lookup order: BLENDER_EXE env var → tools/blender/blender(.exe) in the repo → `blender` on PATH.
Blender is optional: without it the layer pack keeps GLB + sidecar data and marks FBX as skipped.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).with_name("blender_glb2fbx.py")


def find_blender() -> Path | None:
    env = os.environ.get("BLENDER_EXE")
    if env and Path(env).is_file():
        return Path(env)
    exe = "blender.exe" if sys.platform == "win32" else "blender"
    local = ROOT / "tools" / "blender" / exe
    if local.is_file():
        return local
    found = shutil.which("blender")
    return Path(found) if found else None


def glb_to_fbx(jobs: list[dict], log=print, timeout: int = 3600) -> list[dict]:
    """jobs [{glb, fbx}] → one result row per job ({ok, before, after, lost} or {ok: False, error})."""
    exe = find_blender()
    if not exe:
        return [{**j, "ok": False, "skipped": "không tìm thấy Blender (đặt BLENDER_EXE hoặc tools/blender)"} for j in jobs]
    if not jobs:
        return []
    with tempfile.TemporaryDirectory() as td:
        jf, rf = Path(td) / "jobs.json", Path(td) / "result.json"
        jf.write_text(json.dumps([{"glb": str(j["glb"]), "fbx": str(j["fbx"])} for j in jobs]), encoding="utf-8")
        cmd = [str(exe), "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(SCRIPT), "--", str(jf), str(rf)]
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        log(f"      fbx: Blender {exe.parent.name} chuyển {len(jobs)} model…")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            return [{**j, "ok": False, "error": f"Blender quá {timeout}s"} for j in jobs]
        if not rf.exists():
            tail = (proc.stderr or proc.stdout or "")[-600:]
            return [{**j, "ok": False, "error": f"Blender lỗi (exit {proc.returncode}): {tail}"} for j in jobs]
        return json.loads(rf.read_text(encoding="utf-8"))


def version() -> str | None:
    exe = find_blender()
    if not exe:
        return None
    try:
        out = subprocess.run([str(exe), "-v"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.splitlines()[0].strip() if out else None
