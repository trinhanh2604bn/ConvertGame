"""Media from the AssetRipper project when UnityPy could not export it.

UnityPy and AssetRipper read the same serialized files, but UnityPy can silently fail on newer Unity versions
(e.g. 2022.3.6x: textures it cannot decode are skipped without an error), while AssetRipper still writes them.
Smash Fest (Unity 2022.3.62f3): UnityPy exported 2 of 10 931 objects; AssetRipper had 436 textures, 364 sprites,
27 audio clips, 294 meshes. This fills the manifest from the AssetRipper export for every asset UnityPy missed:
  - Texture2D/*.png              → image
  - Sprite/*.asset               → sprite, cropped from its texture (m_Rect, texture GUID)
  - AudioClip/*.ogg|wav|mp3      → audio (bgm/sfx/ui label + duration)
  - Font/*.ttf|otf               → font
  - Mesh/*.asset                 → mesh (.obj: positions, normals, uv0, triangles decoded from m_VertexData)
"""

from __future__ import annotations

import re
import shutil
import struct
import subprocess
from pathlib import Path

import yaml

from ..manifest import Asset, Manifest

AUDIO_EXT = {".ogg", ".wav", ".mp3", ".m4a", ".aif", ".aiff"}
# Unity VertexFormat → (struct code, bytes)
VFMT = {0: ("f", 4), 1: ("e", 2), 2: ("B", 1), 3: ("b", 1), 4: ("H", 2), 5: ("h", 2), 6: ("B", 1), 7: ("b", 1),
        8: ("H", 2), 9: ("h", 2), 10: ("I", 4), 11: ("i", 4)}
NORMALIZED = {2: 255.0, 3: 127.0, 4: 65535.0, 5: 32767.0}


def _guid(meta: Path) -> str | None:
    try:
        m = re.search(r"guid:\s*([0-9a-f]{32})", meta.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1) if m else None


def _yaml_body(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^%.*$", "", text, flags=re.M)
    text = re.sub(r"^--- !u!\d+ &-?\d+.*$", "---", text, flags=re.M)
    for doc in yaml.safe_load_all(text):
        if isinstance(doc, dict) and len(doc) == 1:
            return next(iter(doc.values())) or {}
    return {}


def _duration(path: Path) -> float | None:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return round(float(out), 3) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


# ------------------------------------------------------------------ mesh YAML → OBJ
def _packed(text: str, name: str) -> dict | None:
    """One PackedBitVector block of m_CompressedMesh, read from the raw YAML text."""
    m = re.search(rf"\n    {name}:\n((?:      .*\n)+)", text)
    if not m:
        return None
    body = m.group(1)

    def f(key, cast=float, default=0):
        v = re.search(rf"{key}: *(\S*)", body)
        return cast(v.group(1)) if v and v.group(1) else default
    return {"n": f("m_NumItems", int), "range": f("m_Range"), "start": f("m_Start"), "bits": f("m_BitSize", int),
            "data": bytes.fromhex(f("m_Data", str, ""))}


def _unpack(pv: dict, scale: bool) -> list:
    """PackedBitVector → values (bits LSB first), the same as Unity/AssetStudio."""
    n, bits, data = pv["n"], pv["bits"], pv["data"]
    if not n or not bits:
        return []
    out, index, bitpos = [], 0, 0
    top = (1 << bits) - 1
    for _ in range(n):
        x, got = 0, 0
        while got < bits:
            if index >= len(data):
                return out
            take = min(bits - got, 8 - bitpos)
            x |= ((data[index] >> bitpos) & ((1 << take) - 1)) << got
            got += take
            bitpos += take
            if bitpos == 8:
                index, bitpos = index + 1, 0
        out.append(x / top * pv["range"] + pv["start"] if scale else x)
    return out


def _submeshes(m: dict, idx: list[int], size: int) -> list[list[int]]:
    out = []
    for sm in m.get("m_SubMeshes") or []:
        if sm.get("topology", 0) != 0:
            out.append([])
            continue
        first = int(sm.get("firstByte", 0)) // size
        base = int(sm.get("baseVertex", 0))
        out.append([i + base for i in idx[first:first + int(sm.get("indexCount", 0))]])
    return out or [idx]


def mesh_arrays(asset: Path) -> dict | None:
    """Mesh asset (raw or m_CompressedMesh) → positions, normals, uv0 (Unity space) and triangle lists per sub-mesh."""
    import numpy as np
    m = _yaml_body(asset)
    # hex blobs are read from the raw text: YAML turns an all-digit blob into an int and drops leading zeros
    text = asset.read_text(encoding="utf-8", errors="replace")
    if m.get("m_MeshCompression"):
        vp = _packed(text, "m_Vertices")
        if not vp or not vp["n"]:
            return None
        v = _unpack(vp, True)
        n = len(v) // 3
        tri = _unpack(_packed(text, "m_Triangles") or {"n": 0, "bits": 0, "data": b""}, False)
        uvp = _packed(text, "m_UV")
        uv = _unpack(uvp, True) if uvp else []
        im = re.search(r"m_UVInfo: *(\d+)", text)
        info = int(im.group(1)) if im else 0
        has_uv = (info == 0 or (info & 4 and (info & 3) + 1 >= 2)) and len(uv) >= 2 * n
        return {"name": m.get("m_Name", asset.stem), "positions": np.array(v[:3 * n], np.float32).reshape(n, 3),
                "normals": None, "uvs": np.array(uv[:2 * n], np.float32).reshape(n, 2) if has_uv else None,
                "submeshes": _submeshes(m, tri, 2)}
    vd = m.get("m_VertexData") or {}
    n = int(vd.get("m_VertexCount") or 0)
    hx = re.search(r"_typelessdata: *([0-9a-fA-F]*)", text)
    raw_hex = hx.group(1) if hx else ""
    if not n or not raw_hex:
        return None
    data = bytes.fromhex(raw_hex)
    chans = vd.get("m_Channels") or []
    # per-stream stride (streams are stored one after another, each aligned to 16 bytes)
    strides: dict[int, int] = {}
    for c in chans:
        if c.get("dimension"):
            size = VFMT.get(c["format"], ("f", 4))[1] * (c["dimension"] & 0xF)
            strides[c["stream"]] = max(strides.get(c["stream"], 0), c["offset"] + size)
    starts, pos = {}, 0
    for s in sorted(strides):
        starts[s] = pos
        pos += strides[s] * n
        pos = (pos + 15) // 16 * 16

    def read(ch: int, want: int):
        if ch >= len(chans) or not chans[ch].get("dimension"):
            return None
        c = chans[ch]
        code, size = VFMT.get(c["format"], ("f", 4))
        dim = c["dimension"] & 0xF
        out = np.zeros((n, want), np.float32)
        for i in range(n):
            off = starts[c["stream"]] + i * strides[c["stream"]] + c["offset"]
            vals = struct.unpack_from("<" + code * dim, data, off)[:want]
            if c["format"] in NORMALIZED:
                vals = tuple(v / NORMALIZED[c["format"]] for v in vals)
            out[i, :len(vals)] = vals
        return out

    try:
        verts, normals, uvs = read(0, 3), read(1, 3), read(4, 2)
    except struct.error:
        return None
    try:  # optional channels (Unity 2018+ layout): 3 = vertex colour, 5 = second UV set (lightmap / custom data)
        colors, uvs1 = read(3, 4), read(5, 2)
    except struct.error:
        colors = uvs1 = None
    if verts is None:
        return None
    skin = {}
    try:  # 12 = blend weights, 13 = blend indices (skinned meshes); bind poses map mesh space → bone space
        w, j = read(12, 4), read(13, 4)
        if w is not None and j is not None:
            bp = [[[float(e.get(f"e{r}{c}", 0)) for c in range(4)] for r in range(4)]
                  for e in (m.get("m_BindPose") or []) if isinstance(e, dict)]
            hh = re.search(r"m_BoneNameHashes: *([0-9a-fA-F]*)", text)
            hb = bytes.fromhex(hh.group(1)) if hh and hh.group(1) else b""
            skin = {"weights": w, "joints": j.astype(np.int64), "bind_poses": np.array(bp, np.float64).reshape(-1, 4, 4),
                    "bone_name_hashes": list(struct.unpack("<" + "I" * (len(hb) // 4), hb)),
                    "root_bone_hash": int(m.get("m_RootBoneNameHash") or 0)}
    except struct.error:
        skin = {}
    ihx = re.search(r"m_IndexBuffer: *([0-9a-fA-F]*)", text)
    ib = bytes.fromhex(ihx.group(1) if ihx else "")
    fmt, size = ("I", 4) if m.get("m_IndexFormat") else ("H", 2)
    idx = list(struct.unpack("<" + fmt * (len(ib) // size), ib))
    return {"name": m.get("m_Name", asset.stem), "positions": verts, "normals": normals, "uvs": uvs,
            "colors": colors, "uvs1": uvs1, "submeshes": _submeshes(m, idx, size), **({"skin": skin} if skin else {})}


def mesh_to_obj(asset: Path) -> str | None:
    arr = mesh_arrays(asset)
    if not arr:
        return None
    v, nrm, uv = arr["positions"], arr["normals"], arr["uvs"]
    L = [f"# {arr['name']} (from AssetRipper Mesh asset)"]
    L += [f"v {-x:.6f} {y:.6f} {z:.6f}" for x, y, z in v]  # Unity is left-handed: mirror X for OBJ
    if nrm is not None:
        L += [f"vn {-x:.6f} {y:.6f} {z:.6f}" for x, y, z in nrm]
    if uv is not None:
        L += [f"vt {a:.6f} {b:.6f}" for a, b in uv]
    for tri in arr["submeshes"]:
        for k in range(0, len(tri) - 2, 3):
            a, b, c = (tri[k + j] + 1 for j in (0, 2, 1))  # flip winding with the X mirror
            if nrm is not None and uv is not None:
                L.append(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}")
            elif uv is not None:
                L.append(f"f {a}/{a} {b}/{b} {c}/{c}")
            else:
                L.append(f"f {a} {b} {c}")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ import
def import_media(manifest: Manifest, project: Path, log=print) -> dict:
    """Add textures, sprites, audio, fonts and meshes from the AssetRipper project that the manifest lacks."""
    from PIL import Image

    from ..audio import classify
    assets = project / "Assets"
    have = {(a.type, Path(a.path).stem.lower()) for a in manifest.assets}
    done_sources = {a.source for a in manifest.assets if a.source.startswith("assetripper:")}  # idempotent re-runs
    out = manifest.output / "unity"
    stats = {"image": 0, "sprite": 0, "audio": 0, "font": 0, "mesh": 0, "sprite_failed": 0, "mesh_failed": 0}

    def files(*globs):
        for g in globs:
            for p in sorted(assets.rglob(g)):
                if p.is_file() and not p.name.endswith(".meta"):
                    yield p

    tex_by_guid: dict[str, Path] = {}
    for p in files("*.png", "*.jpg", "*.tga", "*.exr"):
        if "ConvertGame" in p.parts:
            continue
        g = _guid(Path(str(p) + ".meta"))
        if g:
            tex_by_guid[g] = p
        if ("image", p.stem.lower()) in have:
            continue
        dest = out / "textures" / p.name
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
        try:
            with Image.open(dest) as im:
                w, h = im.size
        except OSError:
            continue
        manifest.add(Asset("image", manifest.rel(dest), f"assetripper:{p.relative_to(assets).as_posix()}",
                           meta={"w": w, "h": h, "via": "assetripper"}))
        have.add(("image", p.stem.lower()))
        stats["image"] += 1

    opened: dict[Path, Image.Image] = {}
    for p in files("*.asset"):
        if p.parent.name != "Sprite" and "Sprite:" not in p.read_text(encoding="utf-8", errors="replace")[:200]:
            continue
        if ("sprite", p.stem.lower()) in have or f"assetripper:{p.relative_to(assets).as_posix()}" in done_sources:
            continue
        try:
            s = _yaml_body(p)
            r = s.get("m_Rect") or {}
            g = re.search(r"texture: *\{[^}]*guid: *([0-9a-f]{32})", p.read_text(encoding="utf-8", errors="replace"))
            tex = tex_by_guid.get(g.group(1) if g else "")  # raw text: YAML would turn an all-digit GUID into an int
            if not tex or not r.get("width"):
                stats["sprite_failed"] += 1
                continue
            im = opened.get(tex) or opened.setdefault(tex, Image.open(tex).convert("RGBA"))
            H = im.height
            x, y, w, h = (float(r[k]) for k in ("x", "y", "width", "height"))
            box = (int(round(x)), int(round(H - y - h)), int(round(x + w)), int(round(H - y)))
            crop = im.crop(box)
            name = s.get("m_Name") if isinstance(s.get("m_Name"), str) and s.get("m_Name") else p.stem  # "01" → int in YAML
            dest = out / "sprites" / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.png"
            k = 1
            while dest.exists():
                dest = dest.with_name(f"{dest.stem.rsplit('__', 1)[0]}__{k}.png")
                k += 1
            dest.parent.mkdir(parents=True, exist_ok=True)
            crop.save(dest)
            manifest.add(Asset("sprite", manifest.rel(dest), f"assetripper:{p.relative_to(assets).as_posix()}",
                               meta={"w": crop.width, "h": crop.height, "texture": tex.stem, "via": "assetripper",
                                     "pivot": s.get("m_Pivot"), "ppu": s.get("m_PixelsToUnits"), "border": s.get("m_Border")}))
            have.add(("sprite", p.stem.lower()))
            stats["sprite"] += 1
        except Exception:  # noqa: BLE001 - one odd sprite must not stop the import
            stats["sprite_failed"] += 1

    for p in files(*[f"*{e}" for e in AUDIO_EXT]):
        if ("audio", p.stem.lower()) in have:
            continue
        dest = out / "audio" / p.name
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
        dur = _duration(dest)
        label, conf = classify(p.stem, dur)
        manifest.add(Asset("audio", manifest.rel(dest), f"assetripper:{p.relative_to(assets).as_posix()}", subtype=label,
                           meta={"duration": dur, "label_confidence": conf, "label_by": "heuristic", "via": "assetripper"}))
        have.add(("audio", p.stem.lower()))
        stats["audio"] += 1

    for p in files("*.ttf", "*.otf"):
        if ("font", p.stem.lower()) in have:
            continue
        dest = out / "fonts" / p.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
        manifest.add(Asset("font", manifest.rel(dest), f"assetripper:{p.relative_to(assets).as_posix()}", meta={"via": "assetripper"}))
        stats["font"] += 1

    mesh_dir = assets / "Mesh"
    for p in sorted(mesh_dir.glob("*.asset")) if mesh_dir.is_dir() else []:
        if ("mesh", p.stem.lower()) in have:
            continue
        try:
            obj = mesh_to_obj(p)
        except Exception:  # noqa: BLE001
            obj = None
        if not obj:
            stats["mesh_failed"] += 1
            continue
        dest = out / "meshes" / f"{p.stem}.obj"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(obj, encoding="utf-8")
        manifest.add(Asset("mesh", manifest.rel(dest), f"assetripper:{p.relative_to(assets).as_posix()}",
                           meta={"via": "assetripper", "vertices": obj.count("\nv ")}))
        stats["mesh"] += 1
    stats.update(import_rest(manifest, project, done_sources))
    stats["vfx"] = tag_vfx(manifest)
    if any(stats[k] for k in ("image", "sprite", "audio", "font", "mesh", "data", "material")):
        log(f"assetripper: +{stats['image']} ảnh, +{stats['sprite']} sprite, +{stats['audio']} audio, +{stats['font']} font, "
            f"+{stats['mesh']} mesh, +{stats['material']} material, +{stats['data']} dữ liệu lấy từ project AssetRipper")
    return stats


# everything else a game ships that is not code: data, configs, materials, shaders, physics, lighting
REST = {".json": "data", ".txt": "data", ".bytes": "data", ".csv": "data", ".xml": "data", ".asset": "data", ".mat": "material",
        ".shader": "data", ".shadervariants": "data", ".cginc": "data", ".hlsl": "data", ".physicmaterial": "data", ".physicsmaterial2d": "data",
        ".lighting": "data", ".mixer": "data", ".spriteatlas": "data", ".spriteatlasv2": "data", ".playable": "data",
        ".signal": "data", ".mask": "data", ".overridecontroller": "data", ".mp4": "video", ".webm": "video"}
SKIP_DIRS = {"Scripts", "Plugins", "ConvertGame", "Editor", "Mesh", "Sprite"}  # code, or already imported above


def _rest_subtype(rel: str, ext: str, text: str) -> str | None:
    low = rel.lower()
    if ext in (".shader", ".shadervariants", ".cginc", ".hlsl"):
        return "shader"
    if ext in (".physicmaterial", ".physicsmaterial2d"):
        return "physics"
    if ext == ".lighting" or "lightingdata" in low or "lightprobes" in low:
        return "lighting"
    if "/levels/" in low or re.search(r"(^|/)(level|stage|map)[ _-]?\d+", low):
        return "level"
    if ext in (".json", ".txt", ".csv", ".xml", ".bytes"):
        return "config" if re.search(r"(config|setting|remote|version|billing)", low) else "text"
    if ext == ".asset":
        if "\nMonoBehaviour:" in text[:400]:
            return "scriptable"
        return "unity_asset"
    return None


def tag_vfx(manifest: Manifest) -> int:
    """Prefabs that hold particle systems are the game's effects: subtype "vfx" (own category in the asset tab)."""
    n = 0
    for a in manifest.assets:
        if a.type != "prefab" or a.subtype:
            continue
        f = manifest.workspace / a.path if (a.meta or {}).get("root") == "workspace" else manifest.output / a.path
        try:
            if "\nParticleSystem:" in f.read_text(encoding="utf-8", errors="replace"):
                a.subtype = "vfx"
                n += 1
        except OSError:
            continue
    return n


def import_rest(manifest: Manifest, project: Path, done_sources: set[str]) -> dict:
    assets = project / "Assets"
    out = manifest.output / "unity" / "data"
    stats = {"data": 0, "material": 0}
    known_paths = {a.path for a in manifest.assets}
    mat_rows = []
    for p in sorted(assets.rglob("*")):
        ext = p.suffix.lower()
        if not p.is_file() or ext not in REST:
            continue
        rel = p.relative_to(assets).as_posix()
        if rel.split("/")[0] in SKIP_DIRS or f"assetripper:{rel}" in done_sources:
            continue
        dest = out / rel
        if manifest.rel(dest) in known_paths:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(p.read_bytes())
        kind = REST[ext]
        text = dest.read_text(encoding="utf-8", errors="replace")[:600] if ext == ".asset" else ""
        sub = _rest_subtype(rel, ext, text)
        a = manifest.add(Asset(kind, manifest.rel(dest), f"assetripper:{rel}", subtype=sub, meta={"via": "assetripper"}))
        if kind == "material":
            mat_rows.append((a, p))
            stats["material"] += 1
        else:
            stats["data"] += 1
    if mat_rows:
        try:  # sphere previews so materials are recognisable in the asset grid
            from ..models import index, material_preview
            idx = index(project)
            for a, p in mat_rows:
                thumb = manifest.output / "unity" / "material_previews" / f"{Path(a.path).stem}.png"
                if material_preview(p, idx, thumb):
                    a.meta["thumb"] = manifest.rel(thumb)
        except Exception:  # noqa: BLE001 - previews are a convenience
            pass
    return stats


def repair_workspace(ws: Path, log=print) -> dict:
    """Re-run the import on an existing workspace (the APK may be gone): loads manifest.json, adds, saves."""
    import json
    from dataclasses import fields
    ws = Path(ws)
    data = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    man = Manifest(ws)
    keys = {f.name for f in fields(Asset)}
    man.assets = [Asset(**{k: v for k, v in a.items() if k in keys}) for a in data.get("assets", [])]
    man.errors = data.get("errors", [])
    stats = import_media(man, ws / "unity_project" / "ExportedProject", log=log)
    extra = {k: v for k, v in data.items() if k not in ("summary", "assets", "errors")}
    extra.setdefault("stats", {})["ripper_media"] = stats
    man.save(extra)
    return stats
