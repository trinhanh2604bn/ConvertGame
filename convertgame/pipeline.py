"""End-to-end run: ingest → fingerprint → extract → manifest → report."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import fingerprint as fpmod
from .extractors.loose import extract_loose
from .ingest import ingest
from .manifest import Manifest
from .report import write_report


def run(input_path: str | Path, workspace: str | Path, *, keep_extracted: bool = False,
        make_zip: bool = False, use_assetripper: bool = True, log=print) -> dict:
    t0 = time.time()
    ws = Path(workspace)
    ws.mkdir(parents=True, exist_ok=True)
    # re-run into the same workspace: drop previous outputs so names don't get _1 suffixes.
    # Hand-made files (gdd.md, job.json) are kept.
    # NodeCanvas results cost AI quota: keep output/regenerated and their manifest entries across re-runs
    kept_regen: list[dict] = []
    regen_dir, regen_tmp = ws / "output" / "regenerated", ws / "_regenerated_keep"
    if regen_dir.is_dir():
        shutil.rmtree(regen_tmp, ignore_errors=True)
        shutil.move(str(regen_dir), regen_tmp)
        try:
            old = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
            kept_regen = [a for a in old.get("assets", []) if a.get("origin") == "regenerated"]
        except (OSError, ValueError):
            pass
    for stale in ("output", "_downloads", "code", "extracted"):
        shutil.rmtree(ws / stale, ignore_errors=True)
    if regen_tmp.is_dir():
        (ws / "output").mkdir(parents=True, exist_ok=True)
        shutil.move(str(regen_tmp), regen_dir)

    log(f"[1/5] ingest {input_path}")
    ing = ingest(input_path, ws)
    root = Path(ing.root)
    log(f"      {ing.file_count} files from {len(ing.parts)} part(s)")

    log("[2/5] fingerprint")
    fp = fpmod.fingerprint(root)
    fpmod.save(fp, ws)
    log(f"      engine={fp.engine} variant={fp.variant} version={fp.version}")
    for w in fp.warnings:
        log(f"      ! {w}")

    log("[3/5] extract")
    manifest = Manifest(ws)
    stats: dict = {}
    unity_data = root / "assets" / "bin" / "Data"
    if fp.engine == "unity":
        from .extractors.unity import extract_unity
        stats["unity"] = extract_unity(root, manifest, log=log)
        if use_assetripper:
            from .extractors.assetripper import extract_with_assetripper
            try:
                stats["assetripper"] = extract_with_assetripper(root, manifest, log=log)
            except Exception as e:  # the flat export above is still useful on its own
                manifest.error("assetripper", repr(e))
                log(f"      ! assetripper failed: {e}")
            project_dir = ws / "unity_project" / "ExportedProject"
            if project_dir.is_dir():
                from .extractors.ripper_media import import_media
                try:  # textures/sprites/audio/fonts/meshes UnityPy could not export (newer Unity versions)
                    stats["ripper_media"] = import_media(manifest, project_dir, log=log)
                except Exception as e:
                    manifest.error("ripper_media", repr(e))
                    log(f"      ! assetripper media import failed: {e}")
                from .models import build_models
                try:  # 3D props as the player sees them (cans, crates…): prefab → textured GLB + thumbnail
                    stats["models"] = build_models(ws, manifest, log=log)
                except Exception as e:
                    manifest.error("models", repr(e))
                    log(f"      ! 3D model assembly failed: {e}")
    else:
        log(f"      engine '{fp.engine}': only loose files are extracted in this MVP")
    extract_loose(root, manifest, unity_data_dir=unity_data if fp.engine == "unity" else None)

    if fp.engine == "unity" and fp.variant == "il2cpp":
        from .extractors.il2cpp import extract_code
        log("      il2cpp: dumping code with Il2CppDumper")
        try:
            stats["code"] = extract_code(root, ws, log=log)
        except Exception as e:
            manifest.error("il2cppdumper", repr(e))
            log(f"      ! il2cpp dump failed: {e}")

    project = ws / "unity_project" / "ExportedProject"
    if fp.engine == "unity" and project.is_dir():
        from .unity_fix import fix_project
        try:  # make the AssetRipper project open cleanly (real packages instead of stub DLLs)
            stats["unity_fix"] = fix_project(project, ws / "code" / "dump.cs", log=log)
        except Exception as e:
            manifest.error("unity_fix", repr(e))
            log(f"      ! unity project fix failed: {e}")
        from .levels import export_levels
        from .manifest import Asset
        try:
            stats["levels"] = export_levels(ws, log=log)
            for f in sorted((ws / "output" / "levels").glob("*.json")):
                if not f.name.startswith("_"):
                    manifest.add(Asset("data", manifest.rel(f), f"assetripper:{f.stem}.prefab", subtype="level"))
        except Exception as e:
            manifest.error("levels", repr(e))
            log(f"      ! level export failed: {e}")
        from .feel import build_feel_profile
        from .rules import difficulty_curve
        for name, fn in (("feel", build_feel_profile), ("difficulty", difficulty_curve)):
            try:  # deterministic game-feel profile and difficulty curve from the game's own data
                stats[name] = fn(ws, log=log)
            except Exception as e:
                manifest.error(name, repr(e))
                log(f"      ! {name} failed: {e}")

    from .postprocess import audio_to_ogg, sprite_sequences
    log("      post-process: audio → OGG, sprite sequences → GIF")
    audio_to_ogg(manifest, log=log)
    sprite_sequences(manifest, log=log)

    if kept_regen:
        from .manifest import Asset
        for a in kept_regen:
            if (ws / "output" / a["path"]).exists():
                manifest.add(Asset(**{k: a[k] for k in ("type", "path", "source", "subtype", "origin", "meta", "id")
                                      if k in a}))
        log(f"      kept {len(kept_regen)} NodeCanvas asset(s) from the previous run")

    log("[4/5] manifest")
    result = {
        "ingest": ing.to_dict(),
        "fingerprint": fp.to_dict(),
        "stats": stats,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    manifest.save(result)
    log(f"      {json.dumps(manifest.summary(), ensure_ascii=False)}")

    try:  # audio feel needs the saved manifest (clip list): levels, attack/tail, BPM, event → clip table
        from .audio_feel import build_audio_feel
        stats["audio_feel"] = build_audio_feel(ws, log=log)
    except Exception as e:
        log(f"      ! audio feel failed: {e}")

    try:  # is every exported asset listed, and could some content live outside the APK (bundles, asset packs)?
        from .audit import build_audit
        stats["audit"] = build_audit(ws, log=log)
    except Exception as e:
        log(f"      ! asset audit failed: {e}")
    try:
        from .refresh import stamp
        stamp(ws)
    except Exception as e:
        log(f"      ! pipeline stamp failed: {e}")

    try:  # app identity, SDKs, UI text, palette, VFX… and the "what is still missing" checklist
        from .kit import build_kit
        stats["kit"] = build_kit(ws, log=log)
    except Exception as e:
        log(f"      ! kit failed: {e}")

    log("[5/5] report + game digest")
    report = write_report(ws)
    try:
        from .digest import build_digest
        build_digest(ws)
    except Exception as e:
        log(f"      ! digest failed: {e}")
    if not keep_extracted:
        shutil.rmtree(root, ignore_errors=True)
    if make_zip:
        archive = shutil.make_archive(str(ws.parent / ws.name), "zip", ws)
        result["zip"] = archive
    result["report"] = str(report)
    result["summary"] = manifest.summary()
    log(f"done in {time.time() - t0:.1f}s → {report}")
    return result
