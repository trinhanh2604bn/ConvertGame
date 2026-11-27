"""Unity extractor built on UnityPy: textures, sprites, audio, meshes, text, fonts, MonoBehaviours.

Full scene/prefab/animation reconstruction is delegated to AssetRipper (see PLAN.md);
this module produces the flat, AI-friendly export plus the manifest.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..audio import classify, wav_duration
from ..manifest import Asset, Manifest

UNITYFS_MAGIC = b"UnityFS"
SERIALIZED_NAMES = re.compile(r"^(globalgamemanagers|level\d+|sharedassets\d+\.assets|resources\.assets|.*\.assets|data\.unity3d|mainData)$", re.I)

SAFE = re.compile(r"[^\w\-. ]+", re.UNICODE)


def _safe(name: str, fallback: str) -> str:
    name = SAFE.sub("_", (name or "").strip())[:120].strip(" .")
    return name or fallback


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    i = 1
    while True:
        cand = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not cand.exists():
            return cand
        i += 1


def find_unity_inputs(root: Path) -> list[Path]:
    """Data folder files + any UnityFS bundle anywhere in the tree."""
    inputs: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file() or p.stat().st_size < 32:
            continue
        if SERIALIZED_NAMES.match(p.name) or p.suffix.lower() in {".ress", ".resource"}:
            inputs.append(p)
            continue
        try:
            with p.open("rb") as f:
                if f.read(7) == UNITYFS_MAGIC:
                    inputs.append(p)
        except OSError:
            pass
    return inputs


def _read(obj):
    # UnityPy >= 1.20 prefers parse_as_object(); older versions use read()
    fn = getattr(obj, "parse_as_object", None) or obj.read
    return fn()


def extract_unity(root: Path, manifest: Manifest, log=print) -> dict:
    import UnityPy  # imported lazily so other engines work without it

    inputs = find_unity_inputs(root)
    stats = {"inputs": len(inputs), "objects": 0, "exported": 0, "skipped_types": {}, "undecoded": {},
             "undecoded_formats": {}, "types": {}}
    if not inputs:
        log("unity: no Unity serialized files or bundles found")
        return stats

    out = manifest.output / "unity"
    log(f"unity: loading {len(inputs)} file(s) with UnityPy")
    env = UnityPy.load(*[str(p) for p in inputs])
    tex_cache: dict = {}

    for obj in env.objects:
        stats["objects"] += 1
        tname = obj.type.name
        stats["types"][tname] = stats["types"].get(tname, 0) + 1
        source = f"{Path(getattr(obj.assets_file, 'name', '') or '?').name}#PathID={obj.path_id}"
        container = getattr(obj, "container", None)
        try:
            if tname in ("Texture2D", "Sprite"):
                data = _read(obj)
                if tname == "Texture2D" and not getattr(data, "m_Width", 1):
                    continue  # empty placeholder (e.g. dynamic font texture)
                img = None
                if tname == "Sprite":
                    img = _sprite_full_rect(data, env, tex_cache)
                if img is None:
                    img = _image_with_stream_fallback(data, env)
                if img is None or img.width == 0:
                    stats["undecoded"][tname] = stats["undecoded"].get(tname, 0) + 1
                    fmt = str(getattr(data, "m_TextureFormat", "") or "")
                    if fmt:
                        stats["undecoded_formats"][fmt] = stats["undecoded_formats"].get(fmt, 0) + 1
                    continue
                kind = "image" if tname == "Texture2D" else "sprite"
                dest = _unique(out / ("textures" if kind == "image" else "sprites") / f"{_safe(data.m_Name, str(obj.path_id))}.png")
                dest.parent.mkdir(parents=True, exist_ok=True)
                img.save(dest)
                meta = {"w": img.width, "h": img.height, "container": container}
                if tname == "Sprite":
                    meta.update(_sprite_meta(data))
                manifest.add(Asset(kind, manifest.rel(dest), source, meta=meta))
            elif tname == "AudioClip":
                data = _read(obj)
                for name, raw in (data.samples or {}).items():
                    dest = _unique(out / "audio" / _safe(name, f"{obj.path_id}.wav"))
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(raw)
                    dur = wav_duration(dest)
                    label, conf = classify(f"{container or ''}/{name}", dur)
                    manifest.add(Asset("audio", manifest.rel(dest), source, subtype=label,
                                       meta={"duration": dur, "container": container,
                                             "label_confidence": conf, "label_by": "heuristic"}))
            elif tname == "Mesh":
                data = _read(obj)
                text = data.export()
                if not text:
                    continue
                dest = _unique(out / "meshes" / f"{_safe(data.m_Name, str(obj.path_id))}.obj")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(text, encoding="utf-8")
                manifest.add(Asset("mesh", manifest.rel(dest), source, meta={"container": container}))
            elif tname == "TextAsset":
                data = _read(obj)
                script = data.m_Script
                raw = script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)
                name = _safe(data.m_Name, str(obj.path_id))
                ext = ".json" if raw[:1] in (b"{", b"[") else (".txt" if _looks_text(raw) else ".bytes")
                dest = _unique(out / "text" / f"{name}{ext}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
                subtype = _text_subtype(data.m_Name, raw)
                manifest.add(Asset("text", manifest.rel(dest), source, subtype=subtype, meta={"container": container}))
            elif tname == "Font":
                data = _read(obj)
                font = data.m_FontData
                if not font:
                    continue
                raw = bytes(font)
                ext = ".otf" if raw[:4] == b"OTTO" else ".ttf"
                dest = _unique(out / "fonts" / f"{_safe(data.m_Name, str(obj.path_id))}{ext}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
                manifest.add(Asset("font", manifest.rel(dest), source))
            elif tname == "MonoBehaviour":
                try:
                    tree = obj.read_typetree()
                except Exception:
                    continue  # IL2CPP without typetree: AssetRipper's prefab/scene YAML has the fields
                if set(tree) <= {"m_GameObject", "m_Enabled", "m_Script", "m_Name", "m_EditorHideFlags",
                                 "m_EditorClassIdentifier", "m_ObjectHideFlags"}:
                    stats["skipped_types"]["MonoBehaviour(stripped)"] = stats["skipped_types"].get(
                        "MonoBehaviour(stripped)", 0) + 1
                    continue  # stripped build: only base fields, nothing useful
                name = _safe(tree.get("m_Name", ""), str(obj.path_id))
                dest = _unique(out / "monobehaviour" / f"{name}.json")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(json.dumps(tree, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
                manifest.add(Asset("data", manifest.rel(dest), source, subtype="monobehaviour",
                                   meta={"container": container}))
            elif tname == "AnimationClip":
                data = _read(obj)
                gif = _clip_gif(data, out / "anim_previews")
                if gif:
                    path, frames, fps = gif
                    manifest.add(Asset("animation", manifest.rel(path), source, subtype="sprite_frames",
                                       meta={"name": data.m_Name, "frames": frames, "fps": fps,
                                             "container": container}))
                else:
                    manifest.add(Asset("animation", "", source, subtype="unity_clip",
                                       meta={"name": data.m_Name, "container": container,
                                             "note": "transform/property animation: see AssetRipper .anim"}))
            else:
                stats["skipped_types"][tname] = stats["skipped_types"].get(tname, 0) + 1
                continue
            stats["exported"] += 1
        except Exception as e:  # keep going: one broken object must not stop the run
            manifest.error(source, f"{tname}: {e}")
    log(f"unity: {stats['objects']} objects, {stats['exported']} exported, {len(manifest.errors)} errors")
    media = {k: stats["types"].get(k, 0) for k in ("Texture2D", "Sprite", "AudioClip", "Mesh", "Font")}
    log(f"unity: media seen {media}")
    if stats["undecoded"]:  # silent before: textures UnityPy cannot decode (format/version) were just skipped
        log(f"unity: ! {sum(stats['undecoded'].values())} ảnh không giải mã được {stats['undecoded']} "
            f"(định dạng {stats['undecoded_formats']}); lấy bản AssetRipper thay thế")
    if not any(media.values()) and stats["objects"] > 1000:
        log("unity: ! không thấy object media nào: UnityPy có thể không đọc được phiên bản Unity này; dùng bản AssetRipper")
    return stats


def _sprite_full_rect(sprite, env, cache: dict):
    """Crop the sprite's full m_Rect from its texture.

    UnityPy's sprite.image is trimmed to the opaque area (textureRect), which shifts the
    pivot and breaks 9-slice borders. For sprites that are not packed into a SpriteAtlas,
    m_Rect is in the source texture's pixel space, so we cut it directly (Unity origin is bottom-left).
    Returns None when that is not possible, so the caller falls back to sprite.image.
    """
    try:
        if sprite.m_SpriteAtlas and sprite.m_SpriteAtlas.m_PathID:
            return None
        pptr = sprite.m_RD.texture
        key = (getattr(pptr.assetsfile, "name", ""), pptr.m_FileID, pptr.m_PathID)
        if key not in cache:
            tex = pptr.deref_parse_as_object()
            cache[key] = _image_with_stream_fallback(tex, env)
            if len(cache) > 64:  # keep memory bounded on big games
                cache.pop(next(iter(cache)))
        tex_img = cache[key]
        r = sprite.m_Rect
        x, y, w, h = round(r.x), round(r.y), round(r.width), round(r.height)
        if w <= 0 or h <= 0 or x + w > tex_img.width or y + h > tex_img.height:
            return None
        top = tex_img.height - y - h
        return tex_img.crop((x, top, x + w, top + h))
    except Exception:
        return None


def _sprite_meta(sprite) -> dict:
    """Pivot (0..1), 9-slice border (px: left,bottom,right,top), pixels-per-unit, source texture/atlas."""
    meta: dict = {}
    try:
        p = sprite.m_Pivot
        meta["pivot"] = [round(p.x, 4), round(p.y, 4)]
    except Exception:
        pass
    try:
        b = sprite.m_Border
        border = [round(b.x), round(b.y), round(b.z), round(b.w)]
        if any(border):
            meta["border"] = border
    except Exception:
        pass
    try:
        meta["ppu"] = round(float(sprite.m_PixelsToUnits), 3)
    except Exception:
        pass
    try:
        r = sprite.m_Rect
        meta["rect"] = [round(r.x), round(r.y), round(r.width), round(r.height)]
    except Exception:
        pass
    try:
        tex = sprite.m_RD.texture.deref_parse_as_object()
        meta["texture"] = tex.m_Name
        meta["texture_size"] = [tex.m_Width, tex.m_Height]
    except Exception:
        pass
    try:
        if sprite.m_SpriteAtlas and sprite.m_SpriteAtlas.m_PathID:
            meta["atlas"] = sprite.m_SpriteAtlas.deref_parse_as_object().m_Name
    except Exception:
        pass
    return meta


def _clip_gif(clip, out_dir: Path):
    """AnimationClip that swaps sprites (frame-by-frame) → GIF preview. Returns (path, frame names, fps)."""
    from ..postprocess import save_gif

    try:
        mapping = clip.m_ClipBindingConstant.pptrCurveMapping
    except Exception:
        return None
    if not mapping or len(mapping) < 2:
        return None
    frames, names = [], []
    for pptr in mapping:
        try:
            spr = pptr.deref_parse_as_object()
            frames.append(spr.image)
            names.append(spr.m_Name)
        except Exception:
            continue
    if len(frames) < 2:
        return None
    fps = 12.0
    try:
        mc = clip.m_MuscleClip
        length = float(mc.m_StopTime) - float(mc.m_StartTime)
        if length > 0:
            fps = max(1.0, min(60.0, len(frames) / length))
    except Exception:
        pass
    dest = _unique(out_dir / f"{_safe(clip.m_Name, 'clip')}.gif")
    if not save_gif(frames, dest, fps):
        return None
    return dest, names, round(fps, 2)


def _find_resource_reader(env, name: str):
    """Find a .resS/.resource entry by file name in any loaded file or bundle."""
    stack = list(env.files.values())
    while stack:
        f = stack.pop()
        for key, child in (getattr(f, "files", None) or {}).items():
            if key.split("/")[-1] == name and hasattr(child, "read_bytes"):
                return child
            stack.append(child)
    return None


def _image_with_stream_fallback(data, env):
    """data.image, but resolve m_StreamData across files in the same bundle when UnityPy can't.

    Seen in Unity 2022 builds: resources.assets textures streamed from sharedassets1.assets.resS.
    """
    try:
        return data.image
    except (OSError, ValueError):
        sd = getattr(data, "m_StreamData", None)
        if not sd or not sd.path or not sd.size:
            raise
        reader = _find_resource_reader(env, sd.path.split("/")[-1])
        if reader is None:
            raise
        reader.Position = sd.offset
        data.image_data = reader.read_bytes(sd.size)
        data.m_StreamData = None
        return data.image


def _looks_text(raw: bytes) -> bool:
    sample = raw[:2048]
    if not sample:
        return True
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return sum(b < 9 for b in sample) == 0


def _text_subtype(name: str, raw: bytes) -> str | None:
    low = name.lower()
    if low.endswith(".skel") or low.endswith(".atlas") or b'"spine"' in raw[:200]:
        return "spine"
    if low.endswith(".moc3") or raw[:4] == b"MOC3":
        return "live2d"
    return None
