"""Copy loose (non-packed) media files found in the APK into categorised folders.

Works for every engine: Cocos/Flutter/libGDX games often ship plain PNG/OGG/JSON,
and Unity games keep StreamingAssets as plain files.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..audio import MIDDLEWARE_EXTS, classify, decode_with_vgmstream, wav_duration
from ..manifest import Asset, Manifest

CATEGORIES: dict[str, set[str]] = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga", ".ktx", ".pvr", ".astc", ".dds"},
    "audio": {".ogg", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".opus"},
    "audio_middleware": MIDDLEWARE_EXTS,
    "video": {".mp4", ".webm", ".usm", ".mov"},
    "font": {".ttf", ".otf", ".fnt"},
    "model": {".fbx", ".obj", ".gltf", ".glb", ".dae"},
    "data": {".json", ".xml", ".csv", ".txt", ".plist", ".yaml", ".yml", ".bytes", ".pb", ".lua", ".js"},
}
# Spine / Live2D / DragonBones are recognised by name pattern
ANIM_PATTERNS = {
    "spine": (".skel", ".atlas"),
    "live2d": (".moc3", ".motion3.json", ".model3.json", ".physics3.json"),
    "dragonbones": ("_ske.json", "_tex.json", "_ske.dbbin"),
}
# Folders that are engine internals, not loose media
SKIP_DIRS = {"META-INF", "lib", "res", "kotlin", "okhttp3", "org", "com"}


def _anim_kind(name: str) -> str | None:
    low = name.lower()
    for kind, suffixes in ANIM_PATTERNS.items():
        if low.endswith(suffixes):
            return kind
    return None


def extract_loose(root: Path, manifest: Manifest, unity_data_dir: Path | None = None) -> None:
    out = manifest.output / "loose"
    for src in sorted(root.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(root)
        if rel.parts and rel.parts[0] in SKIP_DIRS:
            continue
        if unity_data_dir and unity_data_dir in src.parents:
            continue  # handled by the Unity extractor
        ext = src.suffix.lower()
        anim = _anim_kind(src.name)
        category = "animation" if anim else next((c for c, exts in CATEGORIES.items() if ext in exts), None)
        if not category:
            continue
        dest = out / category / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        source = rel.as_posix()

        if category == "audio":
            dur = wav_duration(dest) if ext == ".wav" else None
            label, conf = classify(source, dur)
            manifest.add(Asset("audio", manifest.rel(dest), source, subtype=label,
                               meta={"duration": dur, "label_confidence": conf, "label_by": "heuristic"}))
        elif category == "audio_middleware":
            manifest.add(Asset("audio", manifest.rel(dest), source, subtype="middleware",
                               meta={"format": ext.lstrip(".")}))
            for wav in decode_with_vgmstream(dest, out / "audio_decoded" / rel.parent):
                dur = wav_duration(wav)
                label, conf = classify(wav.name, dur)
                manifest.add(Asset("audio", manifest.rel(wav), f"{source} (vgmstream)", subtype=label,
                                   meta={"duration": dur, "label_confidence": conf, "label_by": "heuristic"}))
        elif category == "animation":
            manifest.add(Asset("animation", manifest.rel(dest), source, subtype=anim))
        else:
            manifest.add(Asset(category, manifest.rel(dest), source))
