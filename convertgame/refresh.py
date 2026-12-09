"""Bring an already-extracted project up to the current ingredient pipeline, without the APK.

Projects extracted before a step existed never got it (Kitty Jam had no 3D/2D objects, no audit, no audio feel).
The source APK is usually gone (the extracted folder is deleted after a run), so everything here works from what the
workspace keeps: the AssetRipper project, the IL2CPP dump, the manifest and the uploaded videos.

Steps (each one is independent; a failing step is reported and the others still run):
  media     textures, sprites, audio, fonts, meshes, data, materials, VFX tags UnityPy missed (ripper_media)
  objects   3D prefabs → textured GLB, 2D sprite prefabs → composite PNG (models)
  feel      timing params, curves, clips + physics (feel / physics)
  audio     audio feel: levels, attack/tail, BPM, event → clip table (audio_feel)
  motion    motion measured from gameplay videos, if any (motion)
  screens   original sprites located on the video reference screens, if any (screens.locate_elements)
  audit     completeness against the AssetRipper export + content outside the APK (audit)
The manifest gets "pipeline_version"; a project with an older one is shown as needing a refresh.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

PIPELINE_VERSION = 7  # bump when a new ingredient step is added, so older projects are offered a refresh
STEPS = ("media", "objects", "feel", "audio", "motion", "screens", "audit")
OPTIONAL_STEPS = ("layers",)  # heavy (Blender FBX): only when asked, e.g. steps=STEPS + OPTIONAL_STEPS


def pipeline_version(ws: Path) -> int:
    try:
        return int(json.loads((Path(ws) / "manifest.json").read_text(encoding="utf-8")).get("pipeline_version") or 0)
    except (OSError, ValueError):
        return 0


def needs_refresh(ws: Path) -> bool:
    ws = Path(ws)
    return (ws / "manifest.json").exists() and (ws / "unity_project" / "ExportedProject").is_dir() \
        and pipeline_version(ws) < PIPELINE_VERSION


def stamp(ws: Path) -> None:
    f = Path(ws) / "manifest.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["pipeline_version"] = PIPELINE_VERSION
    f.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def refresh_workspace(ws: Path, steps: tuple[str, ...] = STEPS, log=print) -> dict:
    ws = Path(ws)
    project = ws / "unity_project" / "ExportedProject"
    report: dict[str, dict] = {}

    def run(name, fn):
        if name not in steps:
            return
        t = time.time()
        try:
            report[name] = {"ok": True, "result": fn(), "sec": round(time.time() - t, 1)}
        except Exception as e:  # noqa: BLE001 - keep going, report the step
            report[name] = {"ok": False, "error": repr(e)[:300], "sec": round(time.time() - t, 1)}
            log(f"      ! {name}: {e}")

    if project.is_dir():
        from .extractors.ripper_media import repair_workspace
        run("media", lambda: repair_workspace(ws, log=log))
        from .models import build_models
        run("objects", lambda: build_models(ws, log=log))
        if "layers" in steps:
            from .layerpack import build_layerpack
            run("layers", lambda: build_layerpack(ws, log=log))
        from .feel import build_feel_profile
        run("feel", lambda: build_feel_profile(ws, log=log))
    from .audio_feel import build_audio_feel
    run("audio", lambda: build_audio_feel(ws, log=log))
    has_video = (ws / "videos" / "_uploads").is_dir() and any((ws / "videos" / "_uploads").iterdir())
    if has_video:
        from .motion import process_videos
        run("motion", lambda: len(process_videos(ws, log=log)))
        if (ws / "ui_reference.json").exists():
            from .screens import locate_elements
            run("screens", lambda: bool(locate_elements(ws, log=log)))
    from .audit import build_audit
    run("audit", lambda: build_audit(ws, log=log))
    if all(r["ok"] for r in report.values()):
        stamp(ws)
    (ws / "refresh.json").write_text(json.dumps({"at": time.time(), "version": PIPELINE_VERSION, "steps": report},
                                                ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return report
