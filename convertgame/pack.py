"""Package extracted assets into a game-ready layout ("GamePack").

GamePack/
  Sprites/            individual sprites (PNG, transparent)
  Textures/           full textures / atlases / backgrounds (PNG)
  Audio/Music|SFX|Voice|UI|Raw
  Fonts/  Models/  Animations/<spine|live2d|dragonbones|unity>/  Data/
  assets.csv          name, category, size, duration, source, original path
  README.txt

Drop the folders straight into Unity `Assets/`, Godot `res://`, Cocos `assets/`.
"""

from __future__ import annotations

import csv
import os
import hashlib
import io
import json
import zipfile
from pathlib import Path


def build_ingredients_zip(workspace: Path, dest: Path) -> None:
    """Export current ingredients and build source without caches or account state."""
    workspace = workspace.resolve()
    excluded = {"library", "temp", "obj", "logs", ".git", ".vs", "node_modules",
                "__pycache__", "usersettings", ".credentials", ".ssh"}
    roots = [workspace / name for name in
             ("output", "code", "research", "unity_project", "videos", "build/project")]
    files = [p for p in workspace.iterdir()
             if p.is_file() and p.suffix.lower() in {".md", ".json", ".html", ".csv"}
             and p.name not in {"nodecanvas.json", "job.json", "ingest.json"}]
    for root in roots:
        if not root.is_dir() or root.is_symlink():
            continue
        for folder, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d.lower() not in excluded
                             and not (Path(folder) / d).is_symlink())
            files.extend(Path(folder) / name for name in sorted(names))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        archive.writestr("Ingredients/README.txt",
                         "ConvertGame ingredients export\n"
                         "Original assets: output/ and unity_project/. Code: code/.\n"
                         "Rules, feel, GDD and producer brief: root documents.\n"
                         "Reference video/screenshots: videos/. Research: research/.\n"
                         "Current build source (if present): build/project/.\n"
                         "Only existing files are included. Unity caches and account state are omitted.\n")
        for path in files:
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(workspace):
                continue
            name = path.name.lower()
            if (name.startswith(".env") or name in {"auth.json", "credentials.json", "tokens.json",
                                                   "nodecanvas.json"}
                    or path.suffix.lower() in {".pem", ".key", ".pfx"}):
                continue
            archive.write(path, "Ingredients/" + path.relative_to(workspace).as_posix())

CATEGORY_LABELS = {
    "sprites": "Sprites",
    "textures": "Textures",
    "music": "Audio/Music",
    "sfx": "Audio/SFX",
    "voice": "Audio/Voice",
    "ui_audio": "Audio/UI",
    "audio_raw": "Audio/Raw",
    "fonts": "Fonts",
    "models": "Models",
    "animations": "Animations",
    "data": "Data",
    "scenes": "Unity/Scenes",
    "prefabs": "Unity/Prefabs",
    "regenerated": "Regenerated",  # NodeCanvas: clean assets redrawn from screenshots
}


def load_manifest(workspace: Path) -> dict:
    return json.loads((workspace / "manifest.json").read_text(encoding="utf-8"))


def asset_file(workspace: Path, asset: dict) -> Path | None:
    """Absolute file for a manifest entry (paths are relative to output/ or, for AssetRipper, workspace/)."""
    if not asset.get("path"):
        return None
    base = workspace if (asset.get("meta") or {}).get("root") == "workspace" else workspace / "output"
    p = (base / asset["path"]).resolve()
    ws = workspace.resolve()
    if ws not in p.parents or not p.is_file():
        return None
    return p


def category(asset: dict) -> str | None:
    t, sub = asset["type"], asset.get("subtype")
    if asset.get("origin") == "regenerated":
        return "regenerated"
    if t == "sprite":
        return "sprites"
    if t == "image":
        return "textures"
    if t == "audio":
        return {"bgm": "music", "voice": "voice", "ui": "ui_audio", "middleware": "audio_raw"}.get(sub, "sfx")
    if t == "font":
        return "fonts"
    if t == "model":
        return "objects"
    if t == "material":
        return "materials"  # assembled prefab: mesh + materials + textures (what the player sees)
    if t == "mesh":
        return "models"
    if t == "animation":
        return "animations"
    if t in ("text", "data"):
        return "levels" if sub == "level" else "data"
    if t == "scene":
        return "scenes"
    if t == "prefab":
        return "vfx" if sub == "vfx" else "prefabs"
    return None


def _safe_dir(name: str) -> str:
    return "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip(" .") or "atlas"


def pack_path(asset: dict, file: Path) -> str:
    cat = category(asset) or "other"
    folder = CATEGORY_LABELS.get(cat, "Other")
    meta = asset.get("meta") or {}
    if cat == "sprites":
        group = meta.get("atlas") or meta.get("texture")
        if group and group != file.stem and not file.stem.startswith(group):
            folder = f"Sprites/{_safe_dir(group)}"  # sprites cut from the same atlas stay together
    elif cat == "animations":
        folder = f"Animations/{asset.get('subtype') or 'other'}"
    elif cat == "data" and asset.get("subtype") == "monobehaviour":
        folder = "Data/MonoBehaviour"
    elif cat == "data" and asset.get("subtype") == "level":
        folder = "Data/Levels"
    return f"{folder}/{file.name}"


def iter_pack(workspace: Path, ids: set[str] | None = None, categories: set[str] | None = None,
              audio_format: str = "ogg"):
    """Yield (asset, file, archive_name), de-duplicating names inside the archive."""
    used: set[str] = set()
    for a in load_manifest(workspace)["assets"]:
        if ids is not None and a["id"] not in ids:
            continue
        cat = category(a)
        if categories is not None and cat not in categories:
            continue
        if ids is None and cat in ("scenes", "prefabs"):
            continue  # those belong to the Unity project download
        f = asset_file(workspace, a)
        if not f:
            continue
        ogg = (a.get("meta") or {}).get("ogg")
        if a["type"] == "audio" and audio_format == "ogg" and ogg:
            f = asset_file(workspace, {"path": ogg}) or f
        name = pack_path(a, f)
        stem, dot, ext = name.rpartition(".")
        i = 1
        while name.lower() in used:
            name = f"{stem}_{i}.{ext}" if dot else f"{name}_{i}"
            i += 1
        used.add(name.lower())
        yield a, f, name


def unity_sprite_meta(name: str, meta: dict) -> str:
    """A TextureImporter .meta so Unity imports the PNG as a Sprite with the original pivot/9-slice/PPU.

    Unity fills every field not listed here with its defaults.
    """
    guid = hashlib.md5(f"convertgame:{name}".encode()).hexdigest()
    px, py = meta.get("pivot") or [0.5, 0.5]
    l, b, r, t = meta.get("border") or [0, 0, 0, 0]
    ppu = meta.get("ppu") or 100
    return f"""fileFormatVersion: 2
guid: {guid}
TextureImporter:
  serializedVersion: 12
  mipmaps:
    enableMipMap: 0
  textureFormat: 1
  maxTextureSize: 2048
  textureSettings:
    filterMode: 1
    wrapU: 1
    wrapV: 1
  alphaUsage: 1
  alphaIsTransparency: 1
  textureType: 8
  textureShape: 1
  spriteMode: 1
  spriteMeshType: 1
  alignment: 9
  spritePivot: {{x: {px}, y: {py}}}
  spritePixelsToUnits: {ppu}
  spriteBorder: {{x: {l}, y: {b}, z: {r}, w: {t}}}
  spriteGenerateFallbackPhysicsShape: 1
  userData: convertgame
  assetBundleName:
  assetBundleVariant:
"""


def build_zip(workspace: Path, dest: Path, ids: set[str] | None = None,
              categories: set[str] | None = None, root: str = "GamePack",
              audio_format: str = "ogg", unity_meta: bool = True) -> Path:
    rows = []
    sprites_json = {}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for a, f, name in iter_pack(workspace, ids, categories, audio_format):
            # PNG/OGG are already compressed
            ctype = zipfile.ZIP_STORED if f.suffix.lower() in (".png", ".ogg", ".mp3", ".jpg", ".gif") else zipfile.ZIP_DEFLATED
            z.write(f, f"{root}/{name}", compress_type=ctype)
            meta = a.get("meta") or {}
            if a["type"] == "sprite":
                sprites_json[name] = {k: meta[k] for k in ("w", "h", "pivot", "border", "ppu", "rect",
                                                           "texture", "atlas", "container") if meta.get(k) is not None}
                if unity_meta:
                    z.writestr(f"{root}/{name}.meta", unity_sprite_meta(name, meta))
            rows.append({
                "file": name,
                "category": category(a),
                "type": a["type"],
                "subtype": a.get("subtype") or "",
                "width": meta.get("w") or "",
                "height": meta.get("h") or "",
                "duration_sec": round(meta["duration"], 2) if meta.get("duration") else "",
                "pivot": " ".join(map(str, meta["pivot"])) if meta.get("pivot") else "",
                "nine_slice_lbrt": " ".join(map(str, meta["border"])) if meta.get("border") else "",
                "ppu": meta.get("ppu") or "",
                "atlas": meta.get("atlas") or meta.get("texture") or "",
                "ai_note": meta.get("ai_description") or "",
                "unity_path": meta.get("container") or "",
                "source": a["source"],
            })
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        z.writestr(f"{root}/assets.csv", "﻿" + buf.getvalue())  # BOM so Excel reads UTF-8
        if sprites_json:
            z.writestr(f"{root}/Sprites/_sprites.json", json.dumps(sprites_json, indent=1, ensure_ascii=False))
        kit_dir = workspace / "output" / "kit"
        if ids is None and categories is None and kit_dir.is_dir():  # full pack: icon, palette, UI text, kit.md
            for f in sorted(kit_dir.iterdir()):
                if f.is_file():
                    z.write(f, f"{root}/Kit/{f.name}")
        z.writestr(f"{root}/README.txt", README.format(count=len(rows)))
    return dest


def build_unity_project_zip(workspace: Path, dest: Path) -> Path | None:
    project = workspace / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for f in project.rglob("*"):
            if f.is_file():
                z.write(f, f"UnityProject/{f.relative_to(project).as_posix()}")
    return dest


README = """GamePack ({count} files), made by ConvertGame
==============================================

Sprites/      sprite rời, PNG nền trong suốt; sprite cắt từ cùng atlas nằm chung thư mục con.
              Mỗi PNG có file .meta cho Unity: kéo cả thư mục vào Assets/ là giữ nguyên pivot,
              viền 9-slice và Pixels Per Unit. Engine khác: đọc Sprites/_sprites.json.
Textures/     texture gốc (atlas, nền, UI)
Audio/        Music (nhạc nền), SFX, Voice, UI (âm thanh nút bấm), Raw (Wwise/FMOD chưa giải mã)
              Mặc định OGG Vorbis (nhẹ, Unity/Godot/Cocos đều đọc được); có thể chọn WAV gốc.
Fonts/        TTF/OTF
Models/       mesh OBJ
Animations/   sprite_frames (GIF xem trước của animation frame-by-frame, danh sách frame trong assets.csv),
              Spine (.skel/.atlas/.json), Live2D, DragonBones, unity_clip_yaml (clip Unity)
Data/         JSON/text cấu hình, MonoBehaviour (dữ liệu component dạng JSON)
Kit/          icon app, bảng màu, chữ UI (ui_texts.csv), bảng dịch (localization.csv), kit.md (checklist)
assets.csv    danh sách đầy đủ: kích thước, thời lượng, đường dẫn gốc trong game

Nhãn audio (Music/SFX/Voice/UI) được đoán tự động theo tên và thời lượng; nên nghe lại trước khi dùng.
Chỉ dùng cho game mà công ty bạn sở hữu quyền.
"""
