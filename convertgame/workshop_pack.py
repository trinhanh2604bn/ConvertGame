"""Workshop pack: a slim, lazily loadable copy of a layer pack for a web Asset Workshop.

The layer pack (`layerpack.py`) is the full ingredient set (~700 MB: GLB + FBX + views + UV maps …). A browser
editor needs far less: per material the real layer switches and parameter values, the textures those layers
sample, a thumbnail per object, and short summaries of VFX / UI / 2D / rig / scene lighting. This module copies
exactly that, values untouched (no recomputation), and maps the game's own GLB material names onto pack materials.

Layout written to `out/`:

    index.json        light list for the library: families, objects, material summaries, textures, vfx, ui,
                      sprites, 2d, rigs, scene lighting, game GLB → material map, thumbnail atlases
    materials.json    per material: layers on/off, flat params, ranges/enums, texture ids, render state
    objects.json      per object: budget, bounds, reskin levels/notes, palette, UV facts
    vfx.json          per effect: systems summary + recolour list (colours[] with JSON paths)
    ui.json           per screen: texts[], colours[], sprites used
    tex/<id>.webp     every texture a material samples (original size)
    thumb/<kind>.webp one atlas per kind (obj, sprite, vfx, ui, 2d, rig); rows carry [kind, cell index]

Few files on purpose: the web build is published as an artifact, where every file counts.
"""

from __future__ import annotations

import json
import re
import shutil
import struct
from pathlib import Path
from typing import Callable

from PIL import Image

KIND = "smashfest-workshop-pack"
SCHEMA = 2

# Object families for the library: (regex on object name, id, Vietnamese label). First match wins.
FAMILIES = [
    (r"^(Can_Cone|Can_Conical3DParticle|Can_TntConical3DParticle)$", "lon-non", "Lon nón"),
    (r"^(Can_Square|CanSquare_)", "lon-vuong", "Lon vuông"),
    (r"^Can_", "lon-tru", "Lon trụ"),
    (r"^JamJar_", "hu-mut", "Hũ mứt"),
    (r"^Stone", "da", "Đá"),
    (r"^Box_", "go", "Thùng gỗ"),
    (r"^Ice", "bang", "Băng"),
    (r"^(Tnt|Rocket)", "no", "TNT & tên lửa"),
    (r"^(WormHole|Wormhole)", "ho-den", "Hố đen"),
    (r"", "khac", "Bàn, bóng & vật cản"),
]

# Pack layer ids in the order the workshop numbers them.
LAYER_ORDER = ["base", "shading", "indirect", "specular", "rim", "matcap", "emission", "outline", "reflection",
               "normal", "occlusion", "detail", "vertex_color", "surface"]

SHADER_FAMILY = [
    ("Toony Colors Pro 2/Hybrid", "tcp2"),
    ("Toony Colors Pro 2", "tcp2-demo"),
    ("Shader Graphs/Transparent3D", "graph-toon"),
    ("Universal Render Pipeline/Lit", "urp-lit"),
    ("Universal Render Pipeline/Unlit", "urp-unlit"),
]


def family_of(name: str) -> tuple[str, str]:
    for rx, fid, label in FAMILIES:
        if re.search(rx, name):
            return fid, label
    return "khac", "Khác"


def variant_of(name: str) -> str:
    if "_Ground_" in name:
        return "mảnh vỡ chạm đất"
    if "Tnt3DParticle" in name or "TntConical3DParticle" in name:
        return "mảnh vỡ TNT"
    if "3DParticle" in name:
        return "mảnh vỡ"
    return "nguyên"


def shader_family(shader: str | None) -> str:
    for prefix, fam in SHADER_FAMILY:
        if (shader or "").startswith(prefix):
            return fam
    return "custom"


def strip_slot(name: str) -> str:
    """Game GLB materials carry Unity's sub-asset suffix (`Can_Conical_0`); the pack uses the .mat name."""
    return re.sub(r"_\d+$", "", name)


def _jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _finite(v):
    """Strict JSON for browsers: Unity's Infinity/NaN (e.g. _CameraFadeParams) stay as text, unchanged in meaning."""
    if isinstance(v, float) and v != v:
        return "NaN"
    if isinstance(v, float) and v in (float("inf"), float("-inf")):
        return "Infinity" if v > 0 else "-Infinity"
    if isinstance(v, dict):
        return {k: _finite(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_finite(x) for x in v]
    return v


def _jdump(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_finite(data), ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")


def _webp(src: Path, dst: Path, quality: int = 90) -> list[int] | None:
    if not src.is_file():
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        size = list(im.size)
        im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
        im.save(dst, "WEBP", quality=quality, method=4)
    return size


# Texture slots holding data rather than colour (masks, normals): never recoloured or redrawn in the workshop.
DATA_SLOTS = {"_MatCapMask", "_BumpMap", "_NormalMap", "_DetailNormalMap", "_OcclusionMap", "_MetallicGlossMap",
              "_SpecGlossMap", "_ParallaxMap", "_MaskMap"}


def _uv_image(sources: list, size: list[int], dst: Path) -> bool:
    """Union of every object's UV mask (R, white = texel used) and UV wire (G) at the texture's size, lossless."""
    import numpy as np
    w, h = size
    mask = np.zeros((h, w), np.uint8)
    wire = np.zeros((h, w), np.uint8)
    for mk, wr in sources:
        if not mk.is_file():
            continue
        with Image.open(mk) as im:
            mask = np.maximum(mask, np.asarray(im.convert("L").resize((w, h), Image.NEAREST)))
        if wr and wr.is_file():
            with Image.open(wr) as im:
                im = im.convert("RGBA").resize((w, h), Image.NEAREST)
                wire = np.maximum(wire, np.asarray(im)[..., 3])
    if not mask.any():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    rgb = np.dstack([mask, wire, np.zeros_like(mask)])
    Image.fromarray(rgb, "RGB").save(dst, "WEBP", lossless=True, method=4)
    return True


def _tex_id(guid: str | None, name: str | None) -> str:
    if guid:
        return guid[:12]
    return re.sub(r"[^A-Za-z0-9_-]+", "_", Path(name or "tex").stem)[:40]


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]+', "_", str(name))


class Atlas:
    """Thumbnails of one kind packed into a single grid image (letterboxed, transparent)."""

    def __init__(self, kind: str, cell: tuple[int, int]):
        self.kind, self.cell, self.items = kind, cell, []

    def add(self, src: Path) -> list | None:
        if not src.is_file():
            return None
        with Image.open(src) as im:
            im = im.convert("RGBA")
            im.thumbnail(self.cell, Image.LANCZOS)
            self.items.append(im.copy())
        return [self.kind, len(self.items) - 1]

    def save(self, out: Path) -> dict | None:
        if not self.items:
            return None
        n = len(self.items)
        w, h = self.cell
        cols = max(1, min(n, int((n * h / w) ** .5 + .999)))
        rows = (n + cols - 1) // cols
        sheet = Image.new("RGBA", (cols * w, rows * h), (0, 0, 0, 0))
        for i, im in enumerate(self.items):
            sheet.paste(im, ((i % cols) * w + (w - im.width) // 2, (i // cols) * h + (h - im.height) // 2), im)
        rel = f"thumb/{self.kind}.webp"
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out / rel, "WEBP", quality=85, method=4)
        return {"file": rel, "cell": [w, h], "cols": cols, "rows": rows, "count": n}


def probe_ambient(path: Path) -> dict | None:
    """Mean colour of the reflection probe's up / side / down faces (sRGB 0..1): a stand-in for the skybox
    ambient (Unity's spherical harmonics are not in the rip). Preview only; never written back to the game."""
    if not path.is_file():
        return None
    with Image.open(path) as im:
        im = im.convert("RGB")
        f = im.width
        if im.height != 6 * f:
            return None
        faces = [im.crop((0, i * f, f, (i + 1) * f)).resize((1, 1), Image.BOX).getpixel((0, 0)) for i in range(6)]

    def mean(cs):
        return [round(sum(c[k] for c in cs) / len(cs) / 255, 4) for k in range(3)]
    return {"up": mean([faces[2]]), "side": mean([faces[0], faces[1], faces[4], faces[5]]), "down": mean([faces[3]]),
            "note": "trung bình màu các mặt reflection probe (+Y / ngang / −Y), chỉ để xem trước"}


# ---------------------------------------------------------------------------------------------- game GLB mapping
def glb_materials(path: Path) -> list[str]:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        return []
    length, kind = struct.unpack_from("<II", data, 12)
    if kind != 0x4E4F534A:
        return []
    doc = json.loads(data[20:20 + length].decode("utf-8"))
    return [m.get("name") or "" for m in doc.get("materials", [])]


def map_game(game_src: Path, pack_materials: set[str], pack_objects: set[str]) -> dict:
    """Game GLBs under `game_src` (targets/*.glb, models/*.glb) → pack materials/objects."""
    files, material_map, unmapped = {}, {}, set()
    for sub in ("targets", "models"):
        for glb in sorted((game_src / sub).glob("*.glb")):
            mats = glb_materials(glb)
            files[glb.stem] = {"file": f"{sub}/{glb.name}", "materials": mats,
                               "object": glb.stem if glb.stem in pack_objects else None}
            for m in mats:
                hit = m if m in pack_materials else strip_slot(m) if strip_slot(m) in pack_materials else None
                if hit:
                    material_map[m] = hit
                else:
                    unmapped.add(m)
    return {"glb": files, "material_map": dict(sorted(material_map.items())), "unmapped": sorted(unmapped)}


# ---------------------------------------------------------------------------------------------- materials
def _material_record(m: dict, objects: list[str], tex_ids: dict) -> dict:
    rec = m["record"]
    params, ranges, enums, textures, toggles, layers = {}, {}, {}, {}, {}, {}
    for la in m["layers"]:
        row = layers[la["id"]] = {"on": bool(la["enabled"]), "label": la.get("label"), "gate": la.get("gate") or [],
                                  "confidence": la.get("confidence"), "params": []}
        for p in la["params"]:
            n = p["name"]
            if p.get("type") == "Texture" or "guid" in p:
                tid = tex_ids.get(p.get("pack_file") or "")
                if tid:
                    textures[n] = tid
                    row["params"].append(n)
                st = p.get("st")
                if st and st != [1, 1, 0, 0]:
                    params[n + "_ST"] = st
                continue
            if "value" not in p or p["value"] is None:
                continue
            params.setdefault(n, p["value"])
            row["params"].append(n)
            if p.get("range"):
                ranges[n] = p["range"]
            if p.get("enum"):
                enums[n] = p["enum"]
            if p.get("toggle"):
                toggles[n] = p.get("keyword")
    for u in m.get("unknown") or []:
        if u.get("value") is not None:
            params.setdefault(u["name"], u["value"])
    shader = (rec.get("shader") or {}).get("name")
    return {
        "name": m["name"], "file": rec.get("file"), "shader": shader, "family": shader_family(shader),
        "used_by": objects, "layers": layers, "params": params, "ranges": ranges, "enums": enums,
        "toggles": toggles, "textures": textures, "keywords": rec.get("keywords") or [],
        "render_queue": rec.get("render_queue"), "in_gltf": m.get("in_gltf"), "not_in_fbx": m.get("not_in_fbx") or [],
    }


# ---------------------------------------------------------------------------------------------- build
def build_workshop_pack(layerpack: Path, out: Path, game_src: Path | None = None,
                        log: Callable[[str], None] = print) -> dict:
    layerpack = Path(layerpack)
    if (layerpack / "layerpack").is_dir():
        layerpack = layerpack / "layerpack"
    idx = _jload(layerpack / "index.json")
    out = Path(out)
    if out.exists():
        old = out / "index.json"
        if (not old.is_file() or _jload(old).get("kind") != KIND) and any(out.iterdir()):
            raise FileExistsError(f"{out} có dữ liệu không phải workshop pack, không ghi đè")
        # empty it but keep the folder itself (a dev server may be watching it)
        for child in out.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    atlases = {k: Atlas(k, c) for k, c in {"obj": (128, 128), "sprite": (112, 112), "vfx": (192, 80),
                                            "ui": (108, 192), "2d": (160, 96), "rig": (128, 128)}.items()}

    # 1. objects + materials -----------------------------------------------------------------------
    mat_raw: dict[str, dict] = {}
    mat_objects: dict[str, list[str]] = {}
    objects, details, tex_meta = [], {}, {}

    def add_tex(t: dict, owner: str) -> None:
        pf = t.get("pack_file")
        if not pf:
            return
        tid = _tex_id(t.get("guid"), t.get("name"))
        meta = tex_meta.setdefault(tid, {"name": t.get("name"), "src": pf, "slots": set(), "materials": set(),
                                         "objects": set(), "copies": set(), "guid": None, "mode": None, "uv": []})
        meta["slots"].add(t.get("slot"))
        meta["materials"].add(t.get("material"))
        meta["objects"].add(owner)
        meta["copies"].add(pf)
        meta["guid"] = meta["guid"] or t.get("guid")
        meta["mode"] = meta["mode"] or t.get("mode")

    def param_textures(lay: dict) -> list[dict]:
        return [{"pack_file": p["pack_file"], "guid": p.get("guid"), "name": Path(p["pack_file"]).name,
                 "slot": p["name"], "material": m["name"]}
                for m in lay["materials"] for la in m["layers"] for p in la["params"] if p.get("pack_file")]

    for o in idx.get("objects", []):
        name = o["name"]
        odir = layerpack / "objects" / name
        lay = _jload(odir / "layers.json")
        con = _jload(odir / "constraints.json") if (odir / "constraints.json").is_file() else {}
        rsk = _jload(odir / "reskin" / "reskin.json") if (odir / "reskin" / "reskin.json").is_file() else {}
        for t in con.get("textures", []) + param_textures(lay):
            add_tex(t, name)
        # the UV area each object paints on its textures (mask = texels used, wire = UV edges), from reskin/uv/
        by_name = {t.get("name"): _tex_id(t.get("guid"), t.get("name")) for t in con.get("textures", []) if t.get("pack_file")}
        for u in rsk.get("uv") or []:
            tid, files = by_name.get(u.get("texture")), u.get("files") or {}
            if tid in tex_meta and files.get("mask"):
                tex_meta[tid]["uv"].append((odir / "reskin" / files["mask"],
                                            odir / "reskin" / files["wire"] if files.get("wire") else None))
        for m in lay["materials"]:
            mat_raw.setdefault(m["name"], m)
            mat_objects.setdefault(m["name"], []).append(name)
        fid, _ = family_of(name)
        objects.append({"name": name, "family": fid, "variant": variant_of(name),
                        "materials": [m["name"] for m in lay["materials"]], "tris": o.get("tris"),
                        "thumb": atlases["obj"].add(odir / "preview.png")})
        details[name] = {
            "prefab": o.get("prefab"), "tris": lay.get("tris"), "verts": lay.get("verts"),
            "submeshes": lay.get("submeshes"), "vertex_colors": lay.get("vertex_colors"),
            "budget": o.get("budget"), "colliders": o.get("colliders"), "rigidbodies": o.get("rigidbodies"),
            "bounds": rsk.get("bounds_unity") or con.get("bounds_unity"),
            "physics": con.get("physics"), "layers_tags": con.get("layers_tags"), "rules": con.get("rules"),
            "levels": rsk.get("levels"), "may_change": rsk.get("may_change"), "must_keep": rsk.get("must_keep"),
            "palette": rsk.get("palette_visible"),
            "uv": [{k: u.get(k) for k in ("texture", "size", "materials", "islands", "coverage", "tiled_or_outside_0_1")}
                   for u in rsk.get("uv", [])],
            "textures": [{k: t.get(k) for k in ("material", "slot", "name", "size", "gpu_bytes")} |
                         {"id": _tex_id(t.get("guid"), t.get("name"))}
                         for t in con.get("textures", []) if t.get("pack_file")],
        }
    # skinned rigs (e.g. the cannon) are not in objects: their materials live in rigs/<name>/layers.json
    rig_mats: dict[str, list[str]] = {}
    for e in idx.get("rigs", []):
        lp = layerpack / Path(e["file"]).parent / "layers.json"
        if not lp.is_file():
            continue
        lay = _jload(lp)
        rig_mats[e["name"]] = [m["name"] for m in lay.get("materials", [])]
        for m in lay.get("materials", []):
            mat_raw.setdefault(m["name"], m)
            mat_objects.setdefault(m["name"], []).append(e["name"])
        recs = {m["name"]: (m.get("record") or {}).get("textures") or {} for m in lay.get("materials", [])}
        for t in param_textures(lay):          # shared with an object: that object's copy already covers it
            if _tex_id(t.get("guid"), t.get("name")) in tex_meta:
                continue
            unity = (recs.get(t["material"]) or {}).get(t["slot"]) or {}
            if t.get("guid") and unity.get("name"):            # the Unity file name, as the .mat record gives it
                t["name"] = unity["name"]
            add_tex(t, e["name"])

    tex_ids, textures = {}, {}
    for tid, meta in sorted(tex_meta.items()):
        size = _webp(layerpack / meta["src"], out / "tex" / f"{tid}.webp")
        if size is None:
            log(f"workshop-pack: thiếu texture {meta['src']}")
            continue
        tex_ids[meta["src"]] = tid
        textures[tid] = {"name": meta["name"], "file": f"tex/{tid}.webp", "size": size,
                         "slots": sorted(s for s in meta["slots"] if s), "materials": sorted(meta["materials"]),
                         "objects": len(meta["objects"]), "guid": meta["guid"],
                         "alpha": "A" in (meta["mode"] or "RGBA"), "data": bool(set(meta["slots"]) & DATA_SLOTS),
                         "copies": sorted(meta["copies"])}
        if _uv_image(meta["uv"], size, out / "uv" / f"{tid}.webp"):
            textures[tid]["uv"] = f"uv/{tid}.webp"
    # a shared texture is copied once per object folder: map every copy's path to the one id
    for m in mat_raw.values():
        for la in m["layers"]:
            for p in la["params"]:
                pf = p.get("pack_file")
                tid = _tex_id(p.get("guid"), Path(pf).name) if pf else None
                if pf and pf not in tex_ids and tid in textures:
                    tex_ids[pf] = tid

    materials, mat_full = {}, {}
    for name in sorted(mat_raw):
        rec = _material_record(mat_raw[name], sorted(mat_objects[name]), tex_ids)
        mat_full[name] = rec
        materials[name] = {"shader": rec["shader"], "family": rec["family"], "used_by": rec["used_by"],
                           "layers_on": [k for k in LAYER_ORDER if rec["layers"].get(k, {}).get("on")],
                           "textures": sorted(set(rec["textures"].values()))}

    # 2. dynamic layers --------------------------------------------------------------------------------
    vfx, vfx_full = [], {}
    for e in idx.get("vfx", []):
        vdir = layerpack / Path(e["file"]).parent
        data = _jload(layerpack / e["file"])
        systems = [{"path": s.get("path"), "duration": (s.get("main") or {}).get("duration"),
                    "looping": (s.get("main") or {}).get("looping"),
                    "max_particles": (s.get("main") or {}).get("max_particles"),
                    "render_mode": (s.get("renderer") or {}).get("render_mode"),
                    "modules": sorted((s.get("modules") or {}).keys())} for s in data.get("systems", [])]
        vfx_full[e["name"]] = {"systems": systems, "colours": data.get("colours", []),
                               "textures": [{k: t.get(k) for k in ("file", "size", "used_by")} |
                                            {"flipbook": bool(t.get("flipbook")), "builtin": bool(t.get("builtin"))}
                                            for t in data.get("textures") or []],
                               "reskin": data.get("reskin")}
        vfx.append({"name": e["name"], "source": e.get("source"), "object": data.get("object"),
                    "scene": data.get("scene"), "systems": e.get("systems"), "colours": e.get("colours"),
                    "textures": e.get("textures"), "flipbooks": e.get("flipbooks"),
                    "thumb": atlases["vfx"].add(vdir / "swatches.png")})

    ui, ui_full = [], {}
    for e in idx.get("ui", []):
        udir = layerpack / Path(e["file"]).parent
        data = _jload(layerpack / e["file"])
        els = data.get("elements", [])
        debug = e["name"].startswith(("SR", "DebugUI")) or any(
            str(el.get("name", "")).startswith("SR_") for el in els[:8])
        ui_full[e["name"]] = {"canvas_size": data.get("canvas_size"), "texts": data.get("texts", []),
                              "colours": data.get("colours", []), "sprites_used": data.get("sprites_used", []),
                              "reskin": data.get("reskin"), "notes": data.get("notes")}
        ui.append({"name": e["name"], "source": e.get("source"), "elements": e.get("elements"),
                   "images": e.get("images"), "texts": e.get("texts"), "debug": debug,
                   "thumb": atlases["ui"].add(udir / "layout.png")})

    sprites = []
    sp = layerpack / "2d" / "sprites.json"
    for s in (_jload(sp).get("sprites", []) if sp.is_file() else []):
        sprites.append({"name": s["name"], "size_px": s.get("size_px"), "pivot": s.get("pivot"),
                        "nine_slice": s.get("nine_slice"), "border_lbrt": s.get("border_lbrt"),
                        "atlas": s.get("texture"), "shares_atlas": len(s.get("same_texture") or []),
                        "used_by": s.get("used_by") or [],
                        "thumb": atlases["sprite"].add(layerpack / s["file"]) if s.get("file") else None})

    layered = []
    for e in idx.get("layered_2d", []):
        ldir = layerpack / Path(e["file"]).parent
        data = _jload(layerpack / e["file"])
        layered.append({"name": e["name"], "source": e.get("source"),
                        "layers": [{k: la.get(k) for k in ("name", "path", "draw_index", "sprite", "tint",
                                                           "sorting_order")} for la in data.get("layers", [])],
                        "thumb": atlases["2d"].add(ldir / "composite.png")})

    rigs = []
    for e in idx.get("rigs", []):
        rdir = layerpack / Path(e["file"]).parent
        data = _jload(layerpack / e["file"])
        states = ((data.get("animator") or {}).get("controller") or {}).get("states", [])
        clips = data.get("clips")
        rigs.append({"name": e["name"], "source": e.get("source"), "bones": e.get("bones"),
                     "materials": rig_mats.get(e["name"], data.get("materials") or []),
                     "clips": [{"name": c.get("name"), "length": c.get("length"), "loop": c.get("loop")}
                               for c in clips] if isinstance(clips, list) else e.get("clips"),
                     "states": [{k: st.get(k) for k in ("name", "speed", "default", "clip")} for st in states],
                     "thumb": atlases["rig"].add(rdir / "preview.png")})

    scene = None
    lp = layerpack / "lighting.json"
    if lp.is_file():
        lt = _jload(lp)
        scenes = []
        for s in lt.get("scenes", []):
            rs = s.get("render_settings") or {}
            scenes.append({"scene": s.get("scene"), "lights": s.get("lights", []), "cameras": s.get("cameras", []),
                           "ambient": {k: rs.get(k) for k in ("m_AmbientMode", "m_AmbientSkyColor",
                                                              "m_AmbientEquatorColor", "m_AmbientGroundColor",
                                                              "m_AmbientIntensity")},
                           "fog": {k: rs.get(k) for k in ("m_Fog", "m_FogColor", "m_FogMode", "m_FogDensity",
                                                          "m_LinearFogStart", "m_LinearFogEnd")},
                           "reflection": {k: rs.get(k) for k in ("m_ReflectionIntensity", "m_DefaultReflectionMode")}})
        probes = []
        for p in lt.get("reflection_probes", []):
            rel = f"thumb/probe-{_safe(p['name'])}.webp"
            if _webp(layerpack / p["file"], out / rel) is not None:
                probes.append({**{k: p.get(k) for k in ("name", "size", "layout", "face_order", "face_size")},
                               "file": rel, "ambient": probe_ambient(layerpack / p["file"])})
        scene = {"scenes": scenes, "reflection_probes": probes, "not_captured": lt.get("not_captured")}

    # 3. bundles + index ---------------------------------------------------------------------------------
    fam_mats: dict[str, set] = {}
    for o in objects:
        fam_mats.setdefault(o["family"], set()).update(o["materials"])
    families = [{"id": fid, "label": label, "objects": sum(1 for o in objects if o["family"] == fid),
                 "materials": sorted(fam_mats[fid])}
                for _, fid, label in FAMILIES if fid in fam_mats]
    game = map_game(Path(game_src), set(materials), {o["name"] for o in objects}) if game_src else None
    for o in objects:
        o["in_game"] = bool(game and o["name"] in game["glb"])
    for name, data in (("materials", mat_full), ("objects", details), ("vfx", vfx_full), ("ui", ui_full)):
        _jdump(out / f"{name}.json", data)
    sheets = {k: a.save(out) for k, a in atlases.items()}
    index = {
        "kind": KIND, "schema": SCHEMA, "game": idx.get("game"), "source_created": idx.get("created"),
        "layer_order": LAYER_ORDER, "atlases": {k: v for k, v in sheets.items() if v},
        "families": families, "objects": objects, "materials": materials, "textures": textures,
        "vfx": vfx, "ui": ui, "sprites": sprites, "layered_2d": layered, "rigs": rigs, "scene": scene,
        "game_map": game,
        "counts": {"objects": len(objects), "materials": len(materials), "textures": len(textures), "vfx": len(vfx),
                   "ui": len(ui), "sprites": len(sprites), "layered_2d": len(layered), "rigs": len(rigs),
                   "game_glb": len(game["glb"]) if game else 0,
                   "game_materials_mapped": len(game["material_map"]) if game else 0,
                   "game_materials_unmapped": len(game["unmapped"]) if game else 0},
    }
    _jdump(out / "index.json", index)
    files = [f for f in out.rglob("*") if f.is_file()]
    index["counts"]["files"] = len(files)
    index["counts"]["bytes"] = sum(f.stat().st_size for f in files)
    _jdump(out / "index.json", index)
    log(f"workshop-pack: {json.dumps(index['counts'], ensure_ascii=False)}")
    return index["counts"]


# ---------------------------------------------------------------------------------------------- textures back
TEXTURES_KIND = "smashfest-textures"


def import_textures(pack: Path, export: Path, out: Path, log: Callable[[str], None] = print) -> dict:
    """Workshop texture export (zip or folder) → a reskin folder with the layer pack's layout, then validate it.

    The workshop draws from lossy webp copies, so a pixel the edit did not touch is restored from the original
    PNG (``changed/<id>.png`` says which pixels the edit changed). Every copy of a shared texture is written,
    plus ``unity/<name>`` once per texture with its GUID in ``unity/README.txt``.
    """
    import io
    import zipfile

    import numpy as np

    from .constraints import to_markdown, validate

    pack = Path(pack)
    if (pack / "layerpack").is_dir():
        pack = pack / "layerpack"
    export, out = Path(export), Path(out)
    if export.is_file():
        with zipfile.ZipFile(export) as z:
            files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    else:
        files = {p.relative_to(export).as_posix(): p.read_bytes() for p in export.rglob("*") if p.is_file()}
    manifest = json.loads(files.get("textures.json", b"{}") or b"{}")
    fx = json.loads(files.get("vfx-edits.json", b"{}") or b"{}")
    ui = json.loads(files.get("ui-edits.json", b"{}") or b"{}")
    sc = json.loads(files.get("scene-edits.json", b"{}") or b"{}")
    lk = json.loads(files.get("smashfest-looks.json", b"{}") or b"{}")
    if (manifest.get("kind") != TEXTURES_KIND and fx.get("kind") != VFX_EDITS_KIND and ui.get("kind") != UI_EDITS_KIND
            and sc.get("kind") != SCENE_EDITS_KIND and lk.get("kind") != LOOKS_KIND):
        raise ValueError("không phải gói của Xưởng asset (thiếu textures.json / smashfest-looks.json / vfx-edits.json / "
                         "ui-edits.json / scene-edits.json)")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} đã có nội dung: chọn thư mục trống")
    out.mkdir(parents=True, exist_ok=True)
    root = pack.resolve()
    written, readme = [], ["Texture đã sửa trong Xưởng asset. Trong Unity: ghi đè file cùng tên (giữ file .meta/GUID).", ""]
    for tid, row in sorted((manifest.get("textures") or {}).items() if manifest.get("kind") == TEXTURES_KIND else []):
        copies = [c for c in row.get("files") or [] if c.startswith("objects/")
                  and (root / c).resolve().is_relative_to(root) and (root / c).is_file()]
        if not copies or f"edited/{tid}.png" not in files:
            log(f"workshop-import: bỏ {tid} ({row.get('name')}): không có file gốc hoặc ảnh sửa")
            continue
        with Image.open(root / copies[0]) as o:
            mode = "RGBA" if "A" in o.getbands() else "RGB"
            orig = np.asarray(o.convert("RGBA"))
        with Image.open(io.BytesIO(files[f"edited/{tid}.png"])) as e:
            new = np.asarray(e.convert("RGBA"))
        if new.shape != orig.shape:
            log(f"workshop-import: {row.get('name')} cỡ {new.shape[1]}x{new.shape[0]} khác gốc: giữ nguyên để validator báo")
            final = new
        else:
            changed = files.get(f"changed/{tid}.png")
            if changed:
                with Image.open(io.BytesIO(changed)) as c:
                    keep = np.asarray(c.convert("L").resize((orig.shape[1], orig.shape[0]), Image.NEAREST)) < 128
                final = np.where(keep[..., None], orig, new)
            else:
                final = new
        img = Image.fromarray(final.astype(np.uint8), "RGBA").convert(mode)
        for c in copies:
            dst = out / c
            dst.parent.mkdir(parents=True, exist_ok=True)
            img.save(dst, "PNG")
            written.append(c)
        name = Path(row.get("name") or Path(copies[0]).name).name
        (out / "unity").mkdir(parents=True, exist_ok=True)
        img.save(out / "unity" / name, "PNG")
        readme.append(f"{name}  guid={row.get('guid') or '?'}  ({', '.join(sorted({Path(c).parts[1] for c in copies}))})")
    if manifest.get("kind") == TEXTURES_KIND or fx.get("kind") == VFX_EDITS_KIND:   # ui/scene-only: no empty README
        (out / "unity").mkdir(parents=True, exist_ok=True)
        (out / "unity" / "README.txt").write_text("\n".join(readme) + "\n", encoding="utf-8")
    fx_res = import_vfx_edits(pack, fx, files, out, log) if fx.get("kind") == VFX_EDITS_KIND else None
    ui_res = import_ui_edits(pack, ui, files, out, log) if ui.get("kind") == UI_EDITS_KIND else None
    sc_res = import_scene_edits(pack, sc, files, out, log) if sc.get("kind") == SCENE_EDITS_KIND else None
    lk_res = import_looks(pack, lk, out, log) if lk.get("kind") == LOOKS_KIND else None
    rep = validate(pack, out)
    for res in (fx_res, ui_res, sc_res, lk_res):
        if not res:
            continue
        rep["checks"].extend(res["checks"])
        for r in res["checks"]:
            rep["summary"][r["status"]] = rep["summary"].get(r["status"], 0) + 1
        rep["ok"] = rep["ok"] and not any(r["status"] == "fail" for r in res["checks"])
    (out / "report.md").write_text(to_markdown(rep), encoding="utf-8")
    log(f"workshop-import: {len(written)} file texture"
        + (f", {lk_res['materials']} chất liệu ({lk_res['files']} layers.json, {lk_res['mat_files']} file .mat)"
           if lk_res else "")
        + (f", {fx_res['effects']} hiệu ứng, {fx_res['images']} ảnh hạt" if fx_res else "")
        + (f", {ui_res['sprites']} sprite UI" if ui_res else "")
        + (f", {sc_res['changes']} thay đổi ánh sáng cảnh" if sc_res else "")
        + f", kiểm tra {rep['summary']}")
    return {"files": len(written), "summary": rep["summary"], "ok": rep["ok"], "report": str(out / "report.md"),
            "vfx_effects": fx_res["effects"] if fx_res else 0, "vfx_images": fx_res["images"] if fx_res else 0,
            "ui_sprites": ui_res["sprites"] if ui_res else 0, "scene_changes": sc_res["changes"] if sc_res else 0,
            "materials": lk_res["materials"] if lk_res else 0}


# ---------------------------------------------------------------------------------------------- vfx edits back
VFX_EDITS_KIND = "smashfest-vfx-edits"
SIZE_KEYS = ("startSize", "startSizeY", "startSizeZ")
SIZE_FIELDS = ("value", "min", "max", "multiplier")


def _path_tokens(path: str) -> list:
    """``systems[0].modules.X.color_keys[1].rgb`` → ['systems', 0, 'modules', 'X', 'color_keys', 1, 'rgb']."""
    import re
    out = []
    for part in str(path).split("."):
        m = re.fullmatch(r"([^\[\]]+)((?:\[\d+\])*)", part)
        if not m:
            return []
        out.append(m.group(1))
        out.extend(int(i) for i in re.findall(r"\[(\d+)\]", m.group(2)))
    return out


def _resolve(doc, tokens: list):
    """(parent, key) of a path inside doc, or None when any step is missing."""
    node = doc
    for t in tokens[:-1]:
        try:
            node = node[t]
        except (KeyError, IndexError, TypeError):
            return None
    last = tokens[-1] if tokens else None
    if isinstance(node, dict) and last in node or isinstance(node, list) and isinstance(last, int) and last < len(node):
        return node, last
    return None


def import_vfx_edits(pack: Path, fx: dict, files: dict, out: Path, log: Callable[[str], None] = print) -> dict:
    """vfx-edits.json of a workshop export → ``vfx/<effect>/vfx.json`` (colour values replaced at their paths,
    start size multiplied) and the particle images under ``unity/vfx/``. Only values the edit names change; a path
    that is missing or whose current value differs from the edit's ``from`` is skipped and reported (the export was
    made from another pack). Returns {effects, images, checks}."""
    from .vfx import _hex

    pack, out = Path(pack), Path(out)
    checks: list[dict] = []

    def check(obj, group, cid, status, msg):
        checks.append({"object": obj, "group": group, "check": cid, "status": status, "message": msg})

    n_fx = 0
    in_pack = {f.parent.name for f in (pack / "vfx").glob("*/vfx.json")}
    for name, e in sorted((fx.get("effects") or {}).items()):
        obj = f"vfx:{name}"
        src = pack / "vfx" / str(name) / "vfx.json"
        if name not in in_pack:
            check(obj, "Gameplay & Delivery", "exists", "fail", "hiệu ứng không có trong gói gốc")
            continue
        doc = _jload(src)
        colours = {c.get("path"): c for c in doc.get("colours") or []}
        done, skipped = 0, []
        for ch in e.get("changes") or []:
            path, to = ch.get("path"), ch.get("to")
            hit = _resolve(doc, _path_tokens(path)) if path in colours else None
            cur = hit[0][hit[1]] if hit else None
            ok = (isinstance(cur, list) and isinstance(to, list) and len(to) >= len(cur) >= 3
                  and all(isinstance(v, (int, float)) for v in to[:len(cur)])
                  and all(abs(float(a) - float(b)) <= 2 / 255 for a, b in zip(cur, ch.get("from") or [])))
            if not ok:
                skipped.append(path)
                continue
            new = [round(float(v), 4) for v in to[:len(cur)]]
            hit[0][hit[1]] = new
            if isinstance(hit[0], dict) and "hex" in hit[0]:
                hit[0]["hex"] = _hex(new)
            c = colours[path]
            c["rgba"] = new[:3] + (new[3:4] or list((c.get("rgba") or [0, 0, 0, 1])[3:4]))
            c["hex"] = _hex(new)
            done += 1
        size = e.get("size", 1)
        size = float(size) if isinstance(size, (int, float)) and 0.1 <= float(size) <= 10 else None
        sized = 0
        if size is None:
            check(obj, "Art Direction", "size", "fail", f"hệ số cỡ hạt không hợp lệ ({e.get('size')!r}): giữ nguyên")
        elif size != 1:
            for s in doc.get("systems") or []:
                init = (s.get("modules") or {}).get("InitialModule") or {}
                for k in SIZE_KEYS:
                    v = init.get(k)
                    for f in SIZE_FIELDS if isinstance(v, dict) else ():
                        if isinstance(v.get(f), (int, float)):
                            v[f] = round(v[f] * size, 5)
                            sized += 1
        if not done and not sized:
            if skipped:
                check(obj, "Technical", "colours", "fail", f"{len(skipped)} màu không khớp bản gốc, không áp: {', '.join(skipped[:3])}")
            continue
        dst = out / "vfx" / name / "vfx.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        _jdump(dst, doc)
        n_fx += 1
        if skipped:
            check(obj, "Technical", "colours_skipped", "warn",
                  f"{len(skipped)} màu không khớp bản gốc (gói khác?), bỏ qua: {', '.join(skipped[:3])}")
        if sized:
            check(obj, "Art Direction", "size", "warn" if not 0.5 <= size <= 2 else "pass",
                  f"cỡ hạt ×{size:g} ({sized} giá trị startSize): kiểm tra va chạm thị giác với vật xung quanh")
        log(f"workshop-import: {name}: {done} màu, cỡ ×{size:g}" + (f", bỏ {len(skipped)}" if skipped else ""))

    # particle images: the web build's own sprite files, so they are copied for Unity by name, not into the pack
    imgs = fx.get("images") or {}
    known = {}
    for f in (pack / "vfx").glob("*/vfx.json"):
        for t in _jload(f).get("textures") or []:
            if t.get("name") and not t.get("builtin"):
                known.setdefault(t["name"], t)
    lines, n_img = ["Ảnh hạt (particle) sửa trong Xưởng asset, theo tên sprite/texture của game.", ""], 0

    base = (out / "unity" / "vfx").resolve()

    def copy(rel: str) -> Path | None:
        target = (base / rel[len("vfx-images/"):]).resolve()
        if not rel.startswith("vfx-images/") or rel not in files or not target.is_relative_to(base):
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[rel])
        return target

    sprites = _sprite_index(pack)
    for name, r in sorted((imgs.get("redrawn") or {}).items()):
        t = copy(str(r.get("file", "")))
        if not t:
            check(f"vfx-image:{name}", "Technical", "file", "fail", "thiếu file ảnh trong gói xuất")
            continue
        n_img += 1
        with Image.open(t) as im:
            w, h = im.size
        orig, sp = known.get(name), sprites.get(name)
        # a particle image that is also a Unity 2D sprite: written at its pack path so the validator compares it
        sp_dst = _sprite_target(out, sp) if sp else None
        if sp_dst:
            sp_dst.parent.mkdir(parents=True, exist_ok=True)
            sp_dst.write_bytes(t.read_bytes())
        note = (f"thay {orig['file']} (guid={orig.get('guid')}, {orig.get('size')})" if orig
                else f"sprite 2D {sp['file']} ({_sprite_note(sp)})" if sp_dst
                else "không có trong layer pack (sprite của bản web): thay texture cùng tên trong Unity")
        if orig and sp_dst:
            note += f"; cũng là sprite 2D {sp['file']} ({_sprite_note(sp)})"
        lines.append(f"{t.relative_to(base).as_posix()}  {w}x{h}  alpha={r.get('alpha', 'keep')}  {note}")
        if orig and orig.get("size") and list(orig["size"]) != [w, h]:
            check(f"vfx-image:{name}", "Technical", "size", "warn", f"{w}x{h} khác texture Unity {orig['size']}: phóng lại cùng cỡ")
    for effect, r in sorted((imgs.get("recoloured") or {}).items()):
        for sprite, s in sorted((r.get("sprites") or {}).items()):
            t = copy(str(s.get("file", "")))
            if not t:
                continue
            n_img += 1
            lines.append(f"{t.relative_to(base).as_posix()}  bản đổi màu của {sprite} cho "
                         f"{', '.join(r.get('prefabs') or [effect])}: nhân bản texture + material, giữ bản gốc cho hiệu ứng khác")
    if n_img:
        (base / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"effects": n_fx, "images": n_img, "checks": checks}


# ---------------------------------------------------------------------------------------------- ui edits back
UI_EDITS_KIND = "smashfest-ui-edits"
UI_SOURCES = {"redrawn": "vẽ lại", "recoloured": "đổi màu", "both": "vẽ lại + đổi màu"}


def _sprite_index(pack: Path) -> dict:
    """name → entry of ``2d/sprites.json`` (empty when the pack has no 2D sprites)."""
    p = Path(pack) / "2d" / "sprites.json"
    doc = _jload(p) if p.is_file() else {}
    return {s["name"]: s for s in (doc or {}).get("sprites") or []
            if isinstance(s, dict) and s.get("name") and s.get("file")}


def _sprite_target(out: Path, s: dict) -> Path | None:
    """``out/<entry.file>`` when the entry's file is a plain ``2d/sprites/<x>.png`` inside the output folder."""
    rel = str(s.get("file") or "")
    base = (Path(out) / "2d" / "sprites").resolve()
    target = (Path(out) / rel).resolve()
    if not re.fullmatch(r"2d/sprites/[^/\\]+\.png", rel) or target.parent != base:
        return None
    return target


def _sprite_note(s: dict) -> str:
    """guid, atlas texture + rect when the sprite shares its texture, 9-slice border: what Unity needs to know."""
    parts = [f"guid={s.get('guid') or '?'}"]
    if s.get("same_texture"):
        parts.append(f"cắt từ atlas {s.get('texture')}, rect {s.get('rect')} (x, y, w, h; y tính từ dưới): "
                     "dán lại vào atlas hoặc tách sprite")
    else:
        parts.append(f"texture {s.get('texture')}")
    if s.get("nine_slice"):
        parts.append(f"9-slice border L,B,R,T = {s.get('border_lbrt')}: góc phải nằm gọn trong border")
    return ", ".join(parts)


def import_ui_edits(pack: Path, doc: dict, files: dict, out: Path, log: Callable[[str], None] = print) -> dict:
    """ui-edits.json of a workshop export → ``2d/sprites/<name>.png`` (the pack's own path, so the validator checks
    size, changed pixels, 9-slice and atlas) plus ``unity/ui/<name>.png`` and ``unity/ui/README.txt`` (GUID, atlas
    rect, 9-slice border). The PNG is already at the Unity sprite's pixel size; it is copied byte for byte.
    Returns {sprites, checks}."""
    import io

    pack, out = Path(pack), Path(out)
    checks: list[dict] = []

    def check(obj, group, cid, status, msg):
        checks.append({"object": obj, "group": group, "check": cid, "status": status, "message": msg})

    sprites = _sprite_index(pack)
    base = (out / "unity" / "ui").resolve()
    lines = ["Sprite UI sửa trong Xưởng asset. Trong Unity: ghi đè texture cùng tên (giữ file .meta/GUID);",
             "sprite cắt từ atlas thì dán lại vào atlas đúng rect hoặc tách thành sprite riêng.", ""]
    n = 0
    for name, r in sorted((doc.get("sprites") or {}).items()):
        name, r = str(name), r if isinstance(r, dict) else {}
        obj = f"sprite:{name}"
        s = sprites.get(name)
        if not s:
            check(obj, "Gameplay & Delivery", "exists", "fail", "sprite không có trong gói gốc")
            continue
        rel = str(r.get("file", ""))
        m = re.fullmatch(r"ui-images/([^/\\]+)\.png", rel)
        if not m or m.group(1) in (".", "..") or rel not in files:
            check(obj, "Technical", "file", "fail", f"đường dẫn ảnh không hợp lệ hoặc thiếu trong gói xuất: {rel!r}")
            continue
        dst, uni = _sprite_target(out, s), (base / f"{name}.png").resolve()
        if not dst or uni.parent != base:
            check(obj, "Technical", "file", "fail", f"tên/đường dẫn sprite trong gói gốc không an toàn: {s.get('file')!r}")
            continue
        try:
            with Image.open(io.BytesIO(files[rel])) as im:
                im.load()
                (w, h), fmt = im.size, im.format
        except Exception:
            check(obj, "Technical", "file", "fail", "file ảnh hỏng, không đọc được")
            continue
        if fmt != "PNG":
            check(obj, "Technical", "file", "fail", f"ảnh không phải PNG ({fmt})")
            continue
        for t in (dst, uni):
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(files[rel])
        n += 1
        src = UI_SOURCES.get(r.get("source"), str(r.get("source") or "?"))
        alpha = "tách nền (alpha mới)" if r.get("alpha") == "key" else "giữ alpha gốc"
        check(obj, "Art Direction", "source", "pass",
              f"ảnh {src}, {alpha}, {w}x{h}" + (", có công thức đổi màu" if r.get("recolor") else ""))
        if isinstance(r.get("size"), list) and list(r["size"]) != [w, h]:
            check(obj, "Technical", "declared_size", "warn",
                  f"ui-edits.json ghi cỡ {r['size']} nhưng ảnh là {w}x{h}: xuất lại từ Xưởng asset")
        lines.append(f"{name}.png  {w}x{h}  (gốc {s.get('size_px')})  {_sprite_note(s)}")
        log(f"workshop-import: sprite {name}: {w}x{h}, {src}")
    if n:
        (base / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"sprites": n, "checks": checks}


# ---------------------------------------------------------------------------------------------- scene edits back
SCENE_EDITS_KIND = "smashfest-scene-edits"
SCALE_RANGE = (0.1, 5.0)


def _num(v) -> bool:
    import math
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def euler_to_rotation(euler) -> list[float]:
    """Unity euler degrees → quaternion [x, y, z, w] (Z, then X, then Y: q = qY·qX·qZ), w ≥ 0, 6 dp like lighting.json."""
    from .rig import euler_to_quat
    q = euler_to_quat([float(v) for v in euler])
    if q[3] < 0:
        q = -q
    return [round(float(v), 6) + 0.0 for v in q]


def _hex3(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(float(v) * 255))):02x}" for v in c[:3])


def import_scene_edits(pack: Path, doc: dict, files: dict, out: Path, log: Callable[[str], None] = print) -> dict:
    """scene-edits.json of a workshop export → ``lighting.json`` with only the named values changed (light colour,
    intensity, yaw; ambient intensity), every other value copied from the pack, plus ``unity/scene/README.txt``
    saying what to set in the Unity Inspector / Lighting window. Cameras, light type, shadows and fog are never
    touched. Returns {changes, checks}."""
    import copy as _copy

    pack, out = Path(pack), Path(out)
    checks: list[dict] = []

    def check(obj, group, cid, status, msg):
        checks.append({"object": obj, "group": group, "check": cid, "status": status, "message": msg})

    edits = doc.get("scenes") or {}
    src = _jload(pack / "lighting.json") if (pack / "lighting.json").is_file() else None
    if not isinstance(src, dict):
        for name in sorted(edits):
            check(f"scene:{name}", "Gameplay & Delivery", "exists", "fail", "gói gốc không có lighting.json")
        return {"changes": 0, "checks": checks}
    light = _copy.deepcopy(src)
    scenes = {s.get("scene"): s for s in light.get("scenes") or [] if isinstance(s, dict)}
    lo, hi = SCALE_RANGE
    n = 0
    lines = ["Ánh sáng cảnh sửa trong Xưởng asset: đặt lại trong Unity (trước → sau).",
             "Camera, loại đèn, bóng đổ, sương mù giữ nguyên.", ""]
    for sname, e in sorted(edits.items()):
        obj = f"scene:{sname}"
        e = e if isinstance(e, dict) else {}
        sc = scenes.get(sname)
        if sc is None:
            check(obj, "Gameplay & Delivery", "exists", "fail", "cảnh không có trong gói gốc")
            continue
        block = []
        lights = {l.get("name"): l for l in sc.get("lights") or [] if isinstance(l, dict)}
        for lname, le in sorted((e.get("lights") or {}).items()):
            le = le if isinstance(le, dict) else {}
            lt, cid = lights.get(lname), f"light:{lname}"
            if lt is None:
                check(obj, "Gameplay & Delivery", cid, "fail", f"đèn \"{lname}\" không có trong cảnh gốc")
                continue
            todo = []
            col = le.get("color")
            if col is not None:
                if not (isinstance(col, list) and len(col) == 3 and all(_num(v) and 0 <= v <= 1 for v in col)):
                    check(obj, "Art Direction", f"{cid}:color", "fail", f"màu không hợp lệ ({col!r}): giữ nguyên")
                elif not isinstance(lt.get("color"), list):
                    check(obj, "Art Direction", f"{cid}:color", "fail", "gói gốc không có màu đèn: không áp")
                else:
                    new = [round(float(v), 4) for v in col]
                    before, temp = list(lt["color"]), bool(lt.get("use_color_temperature"))
                    if new != [round(float(v), 4) for v in before[:3]] or temp:
                        lt["color"] = new
                        msg = f"Color: {before} ({_hex3(before)}) → {new} ({_hex3(new)})"
                        if temp:
                            ct = lt.get("color_temperature")
                            ct = f"{ct:g} K" if _num(ct) else "?"
                            lt["use_color_temperature"] = False
                            check(obj, "Art Direction", f"{cid}:color_temperature", "warn",
                                  f"đã tắt nhiệt độ màu ({ct}) để màu đã chọn hiện đúng như vậy trong Unity")
                            msg += f"; bỏ tick Use Color Temperature (trước: bật, {ct})"
                        todo.append(msg)
                        check(obj, "Art Direction", f"{cid}:color", "pass", f"màu {_hex3(before)} → {_hex3(new)}")
            k = le.get("intensity_scale")
            if k is not None:
                if not (_num(k) and lo <= k <= hi):
                    check(obj, "Art Direction", f"{cid}:intensity", "fail",
                          f"hệ số cường độ không hợp lệ ({k!r}, cho phép {lo:g}–{hi:g}): giữ nguyên")
                elif not _num(lt.get("intensity")):
                    check(obj, "Art Direction", f"{cid}:intensity", "fail", "gói gốc không có intensity: không áp")
                elif k != 1:
                    before = lt["intensity"]
                    lt["intensity"] = round(before * k, 4)
                    todo.append(f"Intensity: {before:g} → {lt['intensity']:g}")
                    check(obj, "Art Direction", f"{cid}:intensity", "pass",
                          f"cường độ {before:g} → {lt['intensity']:g} (×{k:g})")
            yaw = le.get("yaw")
            if yaw is not None:
                eu = lt.get("euler")
                if not (_num(yaw) and -180 <= yaw <= 180):
                    check(obj, "Art Direction", f"{cid}:yaw", "fail",
                          f"góc xoay không hợp lệ ({yaw!r}, cho phép −180…180): giữ nguyên")
                elif not (isinstance(eu, list) and len(eu) == 3 and all(_num(v) for v in eu)):
                    check(obj, "Art Direction", f"{cid}:yaw", "fail", "gói gốc không có euler của đèn: không áp")
                elif yaw != 0:
                    ny = round((float(eu[1]) + float(yaw)) % 360, 4)
                    ny = 0.0 if ny >= 360 else ny
                    before_e, before_q = list(eu), lt.get("rotation")
                    lt["euler"] = [eu[0], ny, eu[2]]
                    lt["rotation"] = euler_to_rotation(lt["euler"])
                    todo.append(f"Rotation X,Y,Z (hướng thế giới): {tuple(before_e)} → {tuple(lt['euler'])}")
                    check(obj, "Art Direction", f"{cid}:yaw", "pass",
                          f"xoay ngang {yaw:+g}°: euler Y {before_e[1]:g} → {ny:g}, quaternion {before_q} → {lt['rotation']}")
            if todo:
                n += len(todo)
                block.append(f"  Đèn \"{lname}\" ({lt.get('type')}): chọn trong Hierarchy, đặt trong Inspector:")
                block.extend(f"    {t}" for t in todo)
        amb = e.get("ambient") if isinstance(e.get("ambient"), dict) else {}
        k = amb.get("intensity_scale")
        if k is not None:
            rs = sc.get("render_settings") if isinstance(sc.get("render_settings"), dict) else {}
            if not (_num(k) and lo <= k <= hi):
                check(obj, "Art Direction", "ambient", "fail",
                      f"hệ số ánh sáng môi trường không hợp lệ ({k!r}, cho phép {lo:g}–{hi:g}): giữ nguyên")
            elif not _num(rs.get("m_AmbientIntensity")):
                check(obj, "Art Direction", "ambient", "fail", "gói gốc không có m_AmbientIntensity: không áp")
            elif k != 1:
                before = rs["m_AmbientIntensity"]
                rs["m_AmbientIntensity"] = round(before * k, 4)
                n += 1
                block.append("  Window → Rendering → Lighting → Environment → Environment Lighting:")
                block.append(f"    Intensity Multiplier: {before:g} → {rs['m_AmbientIntensity']:g}")
                check(obj, "Art Direction", "ambient", "pass",
                      f"ánh sáng môi trường {before:g} → {rs['m_AmbientIntensity']:g} (×{k:g})")
                if rs.get("m_AmbientMode") not in (None, 0):
                    check(obj, "Art Direction", "ambient_mode", "warn",
                          f"nguồn ambient không phải Skybox ({rs.get('ambient_mode_name') or rs.get('m_AmbientMode')}): "
                          "Unity có thể không dùng Intensity Multiplier, kiểm tra lại trong Lighting window")
        if block:
            lines.append(f"Cảnh {sname} ({sc.get('file') or sname}):")
            lines.extend(block)
            lines.append("")
            log(f"workshop-import: cảnh {sname}: {sum(1 for b in block if b.startswith('    '))} giá trị đổi")
    if n:
        _jdump(out / "lighting.json", light)
        (out / "unity" / "scene").mkdir(parents=True, exist_ok=True)
        (out / "unity" / "scene" / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"changes": n, "checks": checks}


# ---------------------------------------------------------------------------------------------- material looks back
LOOKS_KIND = "smashfest-looks"


def _material_layers(pack: Path) -> dict[str, list[str]]:
    """Material name → the layers.json files (relative to the pack) that hold it: objects and skinned rigs."""
    found: dict[str, list[str]] = {}
    for lp in sorted([*pack.glob("objects/*/layers.json"), *pack.glob("rigs/*/layers.json")]):
        for m in (_jload(lp) or {}).get("materials") or []:
            found.setdefault(m.get("name"), []).append(lp.relative_to(pack).as_posix())
    return found


def _mat_source(pack: Path, file: str | None) -> Path | None:
    """The original Unity .mat next to the layer pack (workspace/<job>/unity_project or output/unity/data)."""
    if not file or not file.startswith("Assets/") or ".." in Path(file).parts:
        return None
    ws = pack.parent
    for p in (ws / "unity_project" / "ExportedProject" / file, ws / "output" / "unity" / "data" / file[len("Assets/"):]):
        if p.is_file():
            return p
    return None


def _yaml_num(v) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() else f"{v:.7g}"


def patch_mat(text: str, floats: dict, colors: dict, enable: list[str], disable: list[str]) -> tuple[str, list[str]]:
    """Set m_Floats / m_Ints / m_Colors values and the keyword lists of a Unity .mat (YAML text), touching nothing
    else. Returns (text, names that were not found)."""
    lines, out, done, section, i = text.splitlines(), [], set(), None, 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^(\s*)(m_ValidKeywords|m_InvalidKeywords|m_ShaderKeywords):[ \t]*(.*)$", line)
        if km:
            indent, key, rest = km.groups()
            i += 1
            if rest.startswith("["):
                items = [x.strip() for x in rest.strip("[]").split(",") if x.strip()]
            elif rest:                               # m_ShaderKeywords: A B C (older serialisation)
                items = rest.split()
            else:
                items = []
                while i < len(lines) and lines[i].startswith(f"{indent}- "):
                    items.append(lines[i][len(indent) + 2:].strip())
                    i += 1
            if key == "m_InvalidKeywords":
                items = [k for k in items if k not in enable]
            else:
                items = [k for k in items if k not in disable] + [k for k in enable if k not in items]
            if key == "m_ShaderKeywords":
                out.append(f"{indent}{key}: {' '.join(items)}".rstrip())
            elif items:
                out += [f"{indent}{key}:", *[f"{indent}- {k}" for k in items]]
            else:
                out.append(f"{indent}{key}: []")
            continue
        s = line.strip()
        if s in ("m_TexEnvs:", "m_Ints:", "m_Floats:", "m_Colors:"):
            section = s[:-1]
        elif s and len(line) - len(line.lstrip()) <= 4:
            section = None
        pm = re.match(r"^(\s+)(_\w+): (.*)$", line)
        if pm and section in ("m_Floats", "m_Ints") and pm.group(2) in floats:
            line = f"{pm.group(1)}{pm.group(2)}: {_yaml_num(floats[pm.group(2)])}"
            done.add(pm.group(2))
        elif pm and section == "m_Colors" and pm.group(2) in colors:
            r, g, b, a = colors[pm.group(2)]
            line = (f"{pm.group(1)}{pm.group(2)}: {{r: {_yaml_num(r)}, g: {_yaml_num(g)}, b: {_yaml_num(b)}, "
                    f"a: {_yaml_num(a)}}}")
            done.add(pm.group(2))
        out.append(line)
        i += 1
    missing = [n for n in [*floats, *colors] if n not in done]
    return "\n".join(out) + ("\n" if text.endswith("\n") else ""), missing


def import_looks(pack: Path, doc: dict, out: Path, log: Callable[[str], None] = print) -> dict:
    """smashfest-looks.json of a workshop export → every ``layers.json`` (objects and rigs) that uses an edited
    material, with the new values and keywords in the material record and its layers, so ``validate-reskin`` checks
    them; plus ``unity/materials/<name>.mat`` (the original .mat with only those values changed, when the Unity export
    sits next to the layer pack) and ``unity/materials/README.txt`` (before → after).
    Values are copied as the workshop exported them; a name the material does not have, a wrong type, a value outside
    the shader's range or an unknown option is refused and reported. A keyword option (e.g. _SpecularType) moves its
    keyword with it. Returns {materials, files, mat_files, checks}."""
    import copy as _copy

    pack, out = Path(pack), Path(out)
    checks: list[dict] = []

    def check(obj, group, cid, status, msg):
        checks.append({"object": obj, "group": group, "check": cid, "status": status, "message": msg})

    where = _material_layers(pack)
    docs: dict[str, dict] = {}          # relative layers.json → patched copy
    readme = ["Chất liệu sửa trong Xưởng asset. Trong Unity: chép nội dung file .mat dưới đây đè lên file cùng tên",
              "(giữ file .meta/GUID), hoặc đặt lại các giá trị trong Inspector (trước → sau).", ""]
    n_mats = n_mat_files = 0
    for name, e in sorted((doc.get("materials") or {}).items()):
        obj = f"material:{name}"
        e = e if isinstance(e, dict) else {}
        files = where.get(name)
        if not files:
            check(obj, "Gameplay & Delivery", "exists", "fail", "chất liệu không có trong gói gốc: bỏ qua")
            continue
        mrec = next(m for m in _jload(pack / files[0])["materials"] if m.get("name") == name)
        rec = mrec.get("record") or {}
        params = {p["name"]: p for la in mrec.get("layers") or [] for p in la.get("params") or []}
        if e.get("shader") and e["shader"] != (rec.get("shader") or {}).get("name"):
            check(obj, "Technical", "shader", "warn", f"gói xuất ghi shader {e['shader']}, gốc là "
                  f"{(rec.get('shader') or {}).get('name')}: chỉ nhận thuộc tính có trong gốc")
        floats, colors, todo, enable, disable = {}, {}, [], set(), set()
        for prop, v in sorted((e.get("properties") or {}).items()):
            cid = f"property:{prop}"
            if prop in (rec.get("colors") or {}):
                before = rec["colors"][prop]
                if not (isinstance(v, list) and len(v) == len(before) and all(_num(x) and x >= 0 for x in v)):
                    check(obj, "Technical", cid, "fail", f"{prop}: màu không hợp lệ ({v!r}), giữ nguyên")
                    continue
                new = [round(float(x), 6) for x in v]
                if new != [round(float(x), 6) for x in before]:
                    colors[prop] = new
                    todo.append(f"{prop}: {before} → {new}")
                continue
            kind = "floats" if prop in (rec.get("floats") or {}) else "ints" if prop in (rec.get("ints") or {}) else None
            if kind is None:
                check(obj, "Technical", cid, "fail", f"{prop}: chất liệu gốc không có thuộc tính này, bỏ qua")
                continue
            if not _num(v):
                check(obj, "Technical", cid, "fail", f"{prop}: không phải số ({v!r}), giữ nguyên")
                continue
            p = params.get(prop) or {}
            rng = p.get("range")
            if rng and not rng[0] - 1e-6 <= v <= rng[1] + 1e-6:
                check(obj, "Art Direction", cid, "fail", f"{prop} = {v:g} ngoài khoảng {rng[0]:g}–{rng[1]:g}, giữ nguyên")
                continue
            opts = p.get("enum") or []
            if opts and not any(abs(float(o.get("value", i)) - v) < 1e-6 for i, o in enumerate(opts)):
                check(obj, "Technical", cid, "fail", f"{prop} = {v:g}: lựa chọn không có trong shader, giữ nguyên")
                continue
            before = rec[kind][prop]
            if _num(before) and abs(float(before) - float(v)) < 1e-9:
                continue
            floats[prop] = v
            todo.append(f"{prop}: {before:g} → {v:g}" if _num(before) else f"{prop}: {before} → {v:g}")
            for i, o in enumerate(opts):               # a keyword option takes its keyword with it
                if o.get("keyword"):
                    (enable if abs(float(o.get("value", i)) - v) < 1e-6 else disable).add(o["keyword"])
        kw = e.get("keywords") or {}
        known = ({p.get("keyword") for p in params.values()}
                 | {o.get("keyword") for p in params.values() for o in p.get("enum") or []}
                 | set(rec.get("keywords") or []) | set(rec.get("keywords_inactive") or [])) - {None}
        for k in kw.get("enable") or []:
            if k not in known:
                check(obj, "Technical", f"keyword:{k}", "warn", f"keyword {k} không thấy trong shader gốc: vẫn ghi, "
                      "kiểm tra trong Unity")
            enable.add(k)
        disable = (disable | set(kw.get("disable") or [])) - enable
        old_kw = set(rec.get("keywords") or [])
        add, drop = sorted(enable - old_kw), sorted(disable & old_kw)
        if not floats and not colors and not add and not drop:
            check(obj, "Visual Quality", "unchanged", "warn", "không có giá trị nào khác gốc")
            continue
        n_mats += 1
        if add or drop:
            todo.append("Keywords: " + ", ".join([f"+{k}" for k in add] + [f"−{k}" for k in drop]))
        for rel in files:
            d = docs.setdefault(rel, _copy.deepcopy(_jload(pack / rel)))
            for m in d["materials"]:
                if m.get("name") != name:
                    continue
                r = m["record"]
                for prop, v in floats.items():
                    r["ints" if prop in (r.get("ints") or {}) else "floats"][prop] = v
                for prop, v in colors.items():
                    r["colors"][prop] = v
                r["keywords"] = sorted((set(r.get("keywords") or []) - set(drop)) | set(add))
                r["keywords_inactive"] = sorted(set(r.get("keywords_inactive") or []) - set(add))
                for la in m.get("layers") or []:
                    for p in la.get("params") or []:
                        if p["name"] in floats or p["name"] in colors:
                            p["value"] = floats.get(p["name"], colors.get(p["name"]))
                    gate = (la.get("gate") or [None])[0]
                    if gate in floats:
                        was = la.get("enabled")
                        la["enabled"] = bool(floats[gate])
                        la["why"] = f"toggle {gate} = {_yaml_num(floats[gate])} (Xưởng asset)"
                        if la["enabled"] and not was and rel == files[0]:
                            check(obj, "Performance", f"layer:{la.get('id')}", "warn",
                                  f"bật thêm lớp {la.get('id')}: thêm một phần tính trong shader trên máy yếu")
                for u in m.get("unknown") or []:
                    if u.get("name") in floats:
                        u["value"] = floats[u["name"]]
        users = sorted({Path(f).parts[1] for f in files})
        check(obj, "Art Direction", "look", "pass", f"{len(floats) + len(colors)} giá trị"
              + (f", keyword +{len(add)} −{len(drop)}" if add or drop else "") + f", dùng ở {len(users)} vật: "
              + ", ".join(users[:6]) + ("…" if len(users) > 6 else ""))
        src = _mat_source(pack, rec.get("file"))
        head = rec.get("file") or name
        if src:
            text, missing = patch_mat(src.read_text(encoding="utf-8"), floats, colors, add, drop)
            (out / "unity" / "materials").mkdir(parents=True, exist_ok=True)
            (out / "unity" / "materials" / src.name).write_text(text, encoding="utf-8")
            n_mat_files += 1
            head += f"  → unity/materials/{src.name}"
            if missing:
                check(obj, "Technical", "mat_file", "warn", f"file .mat gốc thiếu {missing[:6]}: đặt tay trong Inspector")
        else:
            check(obj, "Technical", "mat_file", "warn", "không thấy file .mat gốc cạnh layer pack: chỉ ghi README")
        readme += [head, *[f"  {t}" for t in todo], ""]
    for rel, d in docs.items():
        _jdump(out / rel, d)
    if n_mats:
        (out / "unity" / "materials").mkdir(parents=True, exist_ok=True)
        (out / "unity" / "materials" / "README.txt").write_text("\n".join(readme), encoding="utf-8")
    return {"materials": n_mats, "files": len(docs), "mat_files": n_mat_files, "checks": checks}
