"""What a reskin must keep, read from the ripped Unity project (giai đoạn 2), and a validator for a reskinned pack.

objects/<Name>/constraints.json
  textures[]   per texture any material slot uses: size, import settings from .meta (type, sRGB, mipmaps, filter, wrap,
               aniso, max size, readable, alpha, sprite pivot/PPU/border), the format the build used and its GPU memory
  physics      colliders (type, size/radius/mesh, centre in prefab space, trigger, convex, physic material), rigidbodies
               (mass, drag, gravity, kinematic, constraints…), layer + tag of every GameObject
  components   scripts and other behaviour components on the prefab (gameplay that must keep working)
  budget       tris, verts, submeshes (≈ draw calls), materials, texture count + memory: the original is the budget

validate(pack, candidate) compares a reskinned copy (same layout, only changed files needed) against the original and
returns pass / warn / fail checks grouped like the QA checklist of the research doc (Technical, Performance, Gameplay).
"""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import numpy as np
import yaml

# Unity TextureFormat → (name, bits per pixel)
TEXTURE_FORMATS = {
    1: ("Alpha8", 8), 3: ("RGB24", 24), 4: ("RGBA32", 32), 5: ("ARGB32", 32), 7: ("RGB565", 16), 10: ("DXT1", 4),
    12: ("DXT5", 8), 13: ("RGBA4444", 16), 25: ("BC7", 8), 34: ("ETC_RGB4", 4), 45: ("ETC2_RGB", 4),
    46: ("ETC2_RGBA1", 4), 47: ("ETC2_RGBA8", 8), 48: ("ASTC_4x4", 8), 49: ("ASTC_5x5", 5.12), 50: ("ASTC_6x6", 3.56),
    51: ("ASTC_8x8", 2), 52: ("ASTC_10x10", 1.28), 53: ("ASTC_12x12", 0.89), 54: ("ASTC_RGBA_4x4", 8),
    55: ("ASTC_RGBA_5x5", 5.12), 56: ("ASTC_RGBA_6x6", 3.56), 57: ("ASTC_RGBA_8x8", 2), 63: ("R8", 8), 64: ("ETC_RGB4Crunched", 4),
    65: ("ETC2_RGBA8Crunched", 8),
}
TEXTURE_TYPES = {0: "Default", 1: "NormalMap", 2: "GUI", 6: "Lightmap", 7: "Cookie", 8: "Sprite", 10: "SingleChannel"}
FILTER = {0: "Point", 1: "Bilinear", 2: "Trilinear"}
WRAP = {0: "Repeat", 1: "Clamp", 2: "Mirror", 3: "MirrorOnce", -1: "default"}
COLLIDERS = {"BoxCollider", "SphereCollider", "CapsuleCollider", "MeshCollider", "WheelCollider", "TerrainCollider",
             "BoxCollider2D", "CircleCollider2D", "PolygonCollider2D", "CapsuleCollider2D", "EdgeCollider2D",
             "CompositeCollider2D"}
BODIES = {"Rigidbody", "Rigidbody2D"}
RENDER = {"Transform", "RectTransform", "GameObject", "MeshFilter", "MeshRenderer", "SkinnedMeshRenderer"}


# ------------------------------------------------------------------ texture import settings
def texture_import(tex: Path) -> dict:
    """Import settings of a texture from its .meta (as AssetRipper wrote them = what the build used)."""
    meta = Path(str(tex) + ".meta")
    try:
        data = yaml.safe_load(meta.read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, yaml.YAMLError):
        return {"meta": False}
    ti = data.get("TextureImporter") or {}
    mip = ti.get("mipmaps") or {}
    ts = ti.get("textureSettings") or {}
    fmt = ti.get("textureFormat")
    fname, bpp = TEXTURE_FORMATS.get(fmt, (f"format {fmt}" if fmt not in (None, -1) else "auto", None))
    out = {"meta": True, "type": TEXTURE_TYPES.get(ti.get("textureType"), ti.get("textureType")),
           "srgb": bool(mip.get("sRGBTexture", 1)), "mipmaps": bool(mip.get("enableMipMap", 0)),
           "filter": FILTER.get(ts.get("filterMode"), ts.get("filterMode")), "aniso": ts.get("aniso"),
           "wrap_u": WRAP.get(ts.get("wrapU"), ts.get("wrapU")), "wrap_v": WRAP.get(ts.get("wrapV"), ts.get("wrapV")),
           "max_size": ti.get("maxTextureSize"), "readable": bool(ti.get("isReadable", 0)),
           "alpha_usage": ti.get("alphaUsage"), "alpha_is_transparency": bool(ti.get("alphaIsTransparency", 0)),
           "npot_scale": ti.get("nPOTScale"), "build_format": fname, "bits_per_pixel": bpp,
           "platform_overrides": [{"target": p.get("buildTarget"), "max_size": p.get("maxTextureSize"),
                                   "format": p.get("textureFormat"), "overridden": bool(p.get("overridden", 0))}
                                  for p in ti.get("platformSettings") or [] if isinstance(p, dict) and p.get("overridden")]}
    if ti.get("textureType") == 8 or ti.get("spriteMode"):
        b = ti.get("spriteBorder") or {}
        out["sprite"] = {"mode": ti.get("spriteMode"), "pixels_per_unit": ti.get("spritePixelsToUnits"),
                         "pivot": ti.get("spritePivot"), "alignment": ti.get("alignment"),
                         "border_lbrt": [b.get(k, 0) for k in "xyzw"]}
    return out


def texture_memory(size: list[int], bpp: float | None, mipmaps: bool) -> int | None:
    if not bpp or not size:
        return None
    return int(size[0] * size[1] * bpp / 8 * (4 / 3 if mipmaps else 1))


# ------------------------------------------------------------------ prefab physics / components
def _world(by_id: dict, tr_of_go: dict, go) -> np.ndarray:
    from .models import _trs
    m, tid, seen = np.eye(4), tr_of_go.get(go), set()
    while tid and tid in by_id and tid not in seen:
        seen.add(tid)
        t = by_id[tid][1]
        m = _trs(t) @ m
        tid = (t.get("m_Father") or {}).get("fileID")
    return m


def _v(d, keys="xyz", default=0.0):
    d = d or {}
    return [round(float(d.get(k, default)), 5) for k in keys]


def prefab_constraints(prefab: Path, idx: dict, phys_mats: dict, scripts: dict) -> dict:
    from .models import _g, _mesh_ref
    from .physics import _load
    objs = _load(prefab)
    by_id = {fid: (t, b) for t, fid, b in objs}
    tr_of_go = {(b.get("m_GameObject") or {}).get("fileID"): fid for t, fid, b in objs if t in ("Transform", "RectTransform")}
    gos = {fid: b for t, fid, b in objs if t == "GameObject"}
    mesh_names = {g: Path(p).stem for g, p in idx["mesh"].items()}
    colliders, bodies, comps = [], [], {}
    for t, fid, b in objs:
        go = (b.get("m_GameObject") or {}).get("fileID")
        gname = (gos.get(go) or {}).get("m_Name")
        if t in COLLIDERS:
            w = _world(by_id, tr_of_go, go)
            scale = [round(float(np.linalg.norm(w[:3, i])), 5) for i in range(3)]
            c = {"object": gname, "type": t, "enabled": bool(b.get("m_Enabled", 1)), "trigger": bool(b.get("m_IsTrigger", 0)),
                 "scale_in_prefab": scale}
            centre = b.get("m_Center") or b.get("m_Offset")
            if centre is not None:
                local = np.r_[_v(centre), 1.0] if "z" in centre else np.r_[_v(centre, "xy"), 0.0, 1.0]
                c["centre_prefab"] = [round(float(v), 5) for v in (w @ local)[:3]]
            if "m_Size" in b:
                c["size"] = _v(b["m_Size"], "xyz" if "z" in (b["m_Size"] or {}) else "xy")
            for k in ("m_Radius", "m_Height", "m_Direction", "m_Convex", "m_CookingOptions"):
                if k in b:
                    c[k[2:].lower()] = b[k]
            if t == "MeshCollider":
                ref = _mesh_ref(b.get("m_Mesh"))
                c["mesh"] = mesh_names.get(ref, ref)
            pm = _g((b.get("m_Material") or {}).get("guid"))
            if pm:
                c["physic_material"] = phys_mats.get(pm, pm)
            colliders.append(c)
        elif t in BODIES:
            keys = ("m_Mass", "m_Drag", "m_AngularDrag", "m_UseGravity", "m_IsKinematic", "m_Interpolate", "m_Constraints",
                    "m_CollisionDetection", "m_BodyType", "m_GravityScale", "m_LinearDrag")
            bodies.append({"object": gname, "type": t, **{k[2:].lower(): b[k] for k in keys if k in b}})
        elif t == "MonoBehaviour":
            sg = _g((b.get("m_Script") or {}).get("guid"))
            name = scripts.get(sg) or (f"script:{sg[:8]}" if sg else "script:?")
            comps[name] = comps.get(name, 0) + 1
        elif t not in RENDER and t not in COLLIDERS:
            comps[t] = comps.get(t, 0) + 1
    layers = sorted({(g.get("m_Layer", 0), g.get("m_TagString", "Untagged")) for g in gos.values()})
    return {"physics": {"colliders": colliders, "rigidbodies": bodies},
            "layers_tags": [{"layer": la, "tag": tg} for la, tg in layers], "components": comps,
            "root": (gos.get(next((fid for fid, (t, b) in by_id.items() if t in ("Transform", "RectTransform")
                                   and not (b.get("m_Father") or {}).get("fileID")), None)) or {}).get("m_Name")}


def object_constraints(prefab: Path, parts: list[dict], doc: dict, idx: dict, phys_mats: dict, scripts: dict,
                       tex_files: dict[str, Path], bounds: dict | None) -> dict:
    from PIL import Image
    textures, mem_total = [], 0
    for m in doc["materials"]:
        for slot, t in m["record"]["textures"].items():
            src = tex_files.get(t.get("guid") or "")
            if not src:
                continue
            try:
                with Image.open(src) as im:
                    size, mode = list(im.size), im.mode
            except OSError:
                continue
            imp = texture_import(src)
            mem = texture_memory(size, imp.get("bits_per_pixel"), imp.get("mipmaps", False))
            mem_total += mem or 0
            textures.append({"material": m["name"], "slot": slot, "name": src.name, "guid": t.get("guid"),
                             "pack_file": t.get("pack_file"), "size": size, "mode": mode, "import": imp,
                             "gpu_bytes": mem})
    uniq = {t["guid"]: t for t in textures}
    pc = prefab_constraints(prefab, idx, phys_mats, scripts)
    budget = {"tris": doc["tris"], "verts": doc["verts"], "submeshes": doc["submeshes"],
              "materials": len(doc["materials"]), "textures": len(uniq),
              "texture_gpu_bytes": sum(t["gpu_bytes"] or 0 for t in uniq.values()),
              "max_texture_size": max((max(t["size"]) for t in uniq.values()), default=0),
              "note": "giá trị của bản gốc = ngân sách; validator cho phép vượt tối đa 10% tris/verts"}
    return {"object": doc["object"], "prefab": doc["prefab"], "textures": textures, **pc, "budget": budget,
            "bounds_unity": bounds,
            "rules": ["Giữ tên file + kích thước texture (GUID/import settings đi theo tên file)",
                      "Giữ collider/rigidbody/layer/tag: reskin thuần mỹ thuật không đổi gameplay",
                      "Giữ pivot và kích thước tương đối với collider (bounds)",
                      "Không vượt budget (tris, texture memory)"]}


# ------------------------------------------------------------------ GLB reading for validation
def glb_stats(path: Path) -> dict:
    """Triangles, vertices, materials, UV sets and POSITION bounds of a GLB (any writer)."""
    data = Path(path).read_bytes()
    magic, _, _ = struct.unpack_from("<III", data)
    if magic != 0x46546C67:
        raise ValueError("không phải GLB")
    jlen = struct.unpack_from("<I", data, 12)[0]
    g = json.loads(data[20:20 + jlen])
    acc = g.get("accessors") or []
    tris = verts = 0
    uvsets = set()
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    uv_sig = []
    for mesh in g.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            a = prim.get("attributes") or {}
            if "POSITION" in a:
                pa = acc[a["POSITION"]]
                verts += pa.get("count", 0)
                if "min" in pa and "max" in pa:
                    lo, hi = np.minimum(lo, pa["min"]), np.maximum(hi, pa["max"])
                n = acc[prim["indices"]]["count"] if "indices" in prim else pa.get("count", 0)
                tris += n // 3
            uvsets.update(k for k in a if k.startswith("TEXCOORD_"))
            if "TEXCOORD_0" in a:
                ua = acc[a["TEXCOORD_0"]]
                uv_sig.append((ua.get("count"), tuple(ua.get("min") or []), tuple(ua.get("max") or [])))
    return {"tris": tris, "verts": verts, "materials": len(g.get("materials") or []), "uv_sets": sorted(uvsets),
            "bounds_min": lo.tolist() if np.isfinite(lo).all() else None,
            "bounds_max": hi.tolist() if np.isfinite(hi).all() else None, "uv_signature": uv_sig}


# ------------------------------------------------------------------ validator
def _check(rows, obj, group, cid, status, msg):
    rows.append({"object": obj, "group": group, "check": cid, "status": status, "message": msg})


def validate(pack: Path, candidate: Path, tolerance: float = 0.10) -> dict:
    """Compare a reskinned pack (same layout; unchanged files may be left out) with the original layer pack."""
    from PIL import Image
    pack, candidate = Path(pack), Path(candidate)
    if (pack / "layerpack").is_dir():
        pack = pack / "layerpack"
    if (candidate / "layerpack").is_dir():
        candidate = candidate / "layerpack"
    deps = json.loads((pack / "dependencies.json").read_text(encoding="utf-8")) if (pack / "dependencies.json").exists() else {}
    shared_by_name: dict[str, set] = {}
    for d in (deps.get("textures") or {}).values():
        shared_by_name.setdefault(d.get("name"), set()).update(d.get("objects") or [])
    rows: list[dict] = []
    objs = sorted(p.name for p in (candidate / "objects").iterdir() if p.is_dir()) if (candidate / "objects").is_dir() else []
    for name in objs:
        orig, new = pack / "objects" / name, candidate / "objects" / name
        if not orig.is_dir():
            _check(rows, name, "Gameplay & Delivery", "object_exists", "fail", "vật thể không có trong gói gốc (đổi tên?)")
            continue
        cons = json.loads((orig / "constraints.json").read_text(encoding="utf-8")) if (orig / "constraints.json").exists() else {}
        budget = cons.get("budget") or {}
        rk = json.loads((orig / "reskin" / "reskin.json").read_text(encoding="utf-8")) if (orig / "reskin" / "reskin.json").exists() else {}
        masks = {u["texture"]: orig / "reskin" / u["files"]["mask"] for u in rk.get("uv") or [] if u.get("texture")}
        tex_by_file = {Path(t["pack_file"]).name: t for t in cons.get("textures") or [] if t.get("pack_file")}
        # textures
        for f in sorted((new / "textures").glob("*")) if (new / "textures").is_dir() else []:
            o = orig / "textures" / f.name
            if not o.exists():
                _check(rows, name, "Technical", f"texture:{f.name}", "fail",
                       "file texture mới không có trong bản gốc: giữ đúng tên file để GUID/material còn trỏ đúng")
                continue
            with Image.open(o) as a, Image.open(f) as b:
                if a.size != b.size:
                    _check(rows, name, "Technical", f"texture_size:{f.name}", "fail",
                           f"kích thước {b.size[0]}x{b.size[1]} khác gốc {a.size[0]}x{a.size[1]} (UV/texel density/import)")
                    continue
                aa, bb = np.asarray(a.convert("RGBA"), np.int16), np.asarray(b.convert("RGBA"), np.int16)
            changed = (np.abs(aa - bb).max(axis=2) > 3)
            if not changed.any():
                _check(rows, name, "Visual Quality", f"texture_changed:{f.name}", "warn", "texture giống hệt bản gốc")
                continue
            if ("A" in a.mode) != ("A" in b.mode) or (np.abs(aa[..., 3] - bb[..., 3]) > 3).mean() > 0.01:
                _check(rows, name, "Technical", f"alpha:{f.name}", "warn",
                       "kênh alpha thay đổi: kiểm tra cutout/transparent và cờ alphaIsTransparency")
            info = tex_by_file.get(f.name) or {}
            src = info.get("name")
            # a shared texture is painted by every object using it: the area is the union of their UV masks
            mks = [m for m in [masks.get(src)] + [_uv_mask_file(pack / "objects" / o, src)
                                                   for o in sorted((shared_by_name.get(src) or set()) - {name})]
                   if m and m.exists()]
            if mks:
                mask = np.zeros((a.size[1], a.size[0]), bool)
                for mk in mks:
                    with Image.open(mk) as mi:
                        mask |= np.asarray(mi.convert("L").resize(a.size)) > 127
                out = float((changed & ~mask).sum() / max(changed.sum(), 1))
                _check(rows, name, "Technical", f"mask:{f.name}", "warn" if out > 0.02 else "pass",
                       f"{out:.1%} pixel thay đổi nằm ngoài vùng UV các vật thể dùng" if out > 0.02 else "chỉ đổi trong vùng UV")
            others = sorted((shared_by_name.get(src) or set()) - {name})
            if others:
                _check(rows, name, "Gameplay & Delivery", f"shared:{f.name}", "warn",
                       f"texture {src} dùng chung với {len(others)} vật thể khác ({', '.join(others[:6])}"
                       f"{'…' if len(others) > 6 else ''}): chúng cũng đổi theo")
            imp = (info.get("import") or {})
            if imp.get("type") == "NormalMap" or "bump" in f.name.lower() or "normal" in f.name.lower():
                _check(rows, name, "Technical", f"normal:{f.name}", "warn", "đây là normal map: giữ dữ liệu tuyến tính (không sRGB)")
            _check(rows, name, "Visual Quality", f"texture_changed:{f.name}", "pass",
                   f"{changed.mean():.1%} pixel thay đổi, cùng kích thước")
        # model
        if (new / "model.glb").exists():
            try:
                s_new, s_old = glb_stats(new / "model.glb"), glb_stats(orig / "model.glb")
            except (OSError, ValueError, KeyError) as e:
                _check(rows, name, "Technical", "glb", "fail", f"không đọc được GLB: {e}")
                s_new = None
            if s_new:
                lim = budget.get("tris", s_old["tris"]) * (1 + tolerance)
                _check(rows, name, "Performance", "tris", "fail" if s_new["tris"] > lim else "pass",
                       f"{s_new['tris']} tris (gốc {s_old['tris']}, trần {int(lim)})")
                vlim = budget.get("verts", s_old["verts"]) * (1 + tolerance)
                _check(rows, name, "Performance", "verts", "warn" if s_new["verts"] > vlim else "pass",
                       f"{s_new['verts']} đỉnh (gốc {s_old['verts']})")
                _check(rows, name, "Technical", "materials",
                       "fail" if s_new["materials"] != s_old["materials"] else "pass",
                       f"{s_new['materials']} material slot (gốc {s_old['materials']})")
                if "TEXCOORD_0" not in s_new["uv_sets"]:
                    _check(rows, name, "Technical", "uv", "fail", "mất UV0: texture không còn đặt lên được")
                elif s_new["uv_signature"] != s_old["uv_signature"]:
                    _check(rows, name, "Technical", "uv", "warn", "UV đã thay đổi: texture cũ không còn khớp, phải vẽ lại theo UV mới")
                if s_new["bounds_min"] and s_old["bounds_min"]:
                    so = np.subtract(s_old["bounds_max"], s_old["bounds_min"])
                    sn = np.subtract(s_new["bounds_max"], s_new["bounds_min"])
                    ratio = float(np.max(np.abs(sn - so) / np.maximum(so, 1e-6)))
                    co = (np.add(s_old["bounds_max"], s_old["bounds_min"])) / 2
                    cn = (np.add(s_new["bounds_max"], s_new["bounds_min"])) / 2
                    shift = float(np.max(np.abs(cn - co)) / max(float(so.max()), 1e-6))
                    _check(rows, name, "Gameplay & Delivery", "bounds",
                           "fail" if ratio > 0.5 else "warn" if ratio > 0.15 else "pass",
                           f"kích thước lệch {ratio:.0%} so với gốc (collider giữ nguyên: hình hiển thị phải khớp vùng va chạm)")
                    _check(rows, name, "Technical", "pivot", "warn" if shift > 0.1 else "pass",
                           f"tâm bounds dịch {shift:.0%} kích thước: kiểm tra pivot/gốc toạ độ")
        # layers.json edits
        if (new / "layers.json").exists():
            a = json.loads((orig / "layers.json").read_text(encoding="utf-8"))
            b = json.loads((new / "layers.json").read_text(encoding="utf-8"))
            ma, mb = {m["name"]: m for m in a["materials"]}, {m["name"]: m for m in b.get("materials") or []}
            if set(ma) != set(mb):
                _check(rows, name, "Technical", "material_names", "fail",
                       f"tên material khác gốc: thiếu {sorted(set(ma) - set(mb))}, thừa {sorted(set(mb) - set(ma))}")
            for mn in set(ma) & set(mb):
                ra, rb = ma[mn]["record"], mb[mn].get("record") or {}
                if ra["shader"].get("name") != (rb.get("shader") or {}).get("name"):
                    _check(rows, name, "Technical", f"shader:{mn}", "warn",
                           f"đổi shader {ra['shader'].get('name')} → {(rb.get('shader') or {}).get('name')}: cần shader đó trong project")
                for kind in ("floats", "colors", "textures", "ints"):
                    missing = set(ra.get(kind) or {}) - set(rb.get(kind) or {})
                    if missing:
                        _check(rows, name, "Technical", f"properties:{mn}:{kind}", "fail",
                               f"mất property {sorted(missing)[:8]}: giữ đủ tên property của shader")
                changed = sum(1 for k, v in (rb.get("colors") or {}).items() if (ra.get("colors") or {}).get(k) != v) + \
                    sum(1 for k, v in (rb.get("floats") or {}).items() if (ra.get("floats") or {}).get(k) != v)
                _check(rows, name, "Visual Quality", f"material_edit:{mn}", "pass", f"{changed} giá trị màu/số thay đổi")
        if (new / "constraints.json").exists() and (orig / "constraints.json").exists():
            a = json.loads((orig / "constraints.json").read_text(encoding="utf-8"))
            b = json.loads((new / "constraints.json").read_text(encoding="utf-8"))
            for k in ("physics", "layers_tags", "components"):
                if a.get(k) != b.get(k):
                    _check(rows, name, "Gameplay & Delivery", f"gameplay:{k}", "fail",
                           f"{k} khác gốc: reskin thuần mỹ thuật không được đổi collider/rigidbody/layer/tag/script")
    n_dyn = _validate_dynamic(pack, candidate, rows)
    summary = {s: sum(r["status"] == s for r in rows) for s in ("pass", "warn", "fail")}
    return {"pack": str(pack.name), "objects_checked": len(objs) + n_dyn, "summary": summary, "ok": summary["fail"] == 0,
            "checks": rows}


def _uv_mask_file(odir: Path, texture: str | None) -> Path | None:
    """reskin/uv/<tex>__mask.png of one object for a texture (by original file name), if it exists."""
    rk = odir / "reskin" / "reskin.json"
    if not texture or not rk.is_file():
        return None
    for u in json.loads(rk.read_text(encoding="utf-8")).get("uv") or []:
        if u.get("texture") == texture and (u.get("files") or {}).get("mask"):
            return odir / "reskin" / u["files"]["mask"]
    return None


def _jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _image_pair(rows, obj, orig: Path, new: Path) -> bool:
    """Same file name + same pixel size as the original; returns True when the image changed."""
    from PIL import Image
    if not orig.exists():
        _check(rows, obj, "Technical", f"file:{new.name}", "fail", "file mới không có trong bản gốc: giữ đúng tên file")
        return False
    with Image.open(orig) as a, Image.open(new) as b:
        if a.size != b.size:
            _check(rows, obj, "Technical", f"size:{new.name}", "fail",
                   f"kích thước {b.size[0]}x{b.size[1]} khác gốc {a.size[0]}x{a.size[1]}")
            return False
        aa, bb = np.asarray(a.convert("RGBA"), np.int16), np.asarray(b.convert("RGBA"), np.int16)
    diff = np.abs(aa - bb).max(axis=2) > 3
    if (np.abs(aa[..., 3] - bb[..., 3]) > 3).mean() > 0.01:
        _check(rows, obj, "Technical", f"alpha:{new.name}", "warn", "kênh alpha thay đổi: kiểm tra viền/độ trong suốt")
    _check(rows, obj, "Visual Quality", f"changed:{new.name}", "pass" if diff.any() else "warn",
           f"{diff.mean():.1%} pixel thay đổi, cùng kích thước" if diff.any() else "giống hệt bản gốc")
    return bool(diff.any())


def _moved(key: str, ea: list[dict], eb: list[dict]) -> list[str]:
    out = []
    for e, x in zip(ea, eb):
        if key == "elements":
            diff = e.get("rect") != x.get("rect")
        else:
            pick = ("position", "sorting_order", "sorting_layer_id", "scale", "rotation_z")
            diff = [e.get(k) for k in pick] != [x.get(k) for k in pick]
        if diff:
            out.append(e.get("path"))
    return out


def _validate_dynamic(pack: Path, cand: Path, rows: list[dict]) -> int:
    """VFX, sprites/2D, UI and rigs of a reskinned pack (GĐ3 layers). Returns how many items were checked."""
    from .vfx import recolor_check
    n = 0
    for d in sorted((cand / "vfx").iterdir()) if (cand / "vfx").is_dir() else []:
        n += 1
        obj, o = f"vfx:{d.name}", pack / "vfx" / d.name
        if not o.is_dir():
            _check(rows, obj, "Gameplay & Delivery", "exists", "fail", "hiệu ứng không có trong gói gốc")
            continue
        a, b = _jload(o / "vfx.json"), _jload(d / "vfx.json")
        if a and b:
            bad = recolor_check(a, b)
            for r in bad:
                _check(rows, obj, "Gameplay & Delivery", f"{r['check']}:{r['system']}", r["status"],
                       f"{r['message']}: nhịp/phát hạt gắn gameplay, chỉ đổi màu/texture")
            ca = {c["path"]: c["hex"] for c in a.get("colours") or []}
            changed = sum(1 for c in b.get("colours") or [] if ca.get(c["path"]) not in (None, c["hex"]))
            if not bad:
                _check(rows, obj, "Art Direction", "colours", "pass",
                       f"{changed} màu đổi, tham số thời gian/phát hạt giữ nguyên")
        for f in sorted((d / "textures").rglob("*.png")) if (d / "textures").is_dir() else []:
            _image_pair(rows, obj, o / f.relative_to(d), f)
    sp_a = {s["file"]: s for s in (_jload(pack / "2d" / "sprites.json") or {}).get("sprites") or [] if s.get("file")}
    for f in sorted((cand / "2d" / "sprites").glob("*.png")) if (cand / "2d" / "sprites").is_dir() else []:
        n += 1
        obj = f"sprite:{f.stem}"
        if _image_pair(rows, obj, pack / "2d" / "sprites" / f.name, f):
            s = sp_a.get(f"2d/sprites/{f.name}") or {}
            if s.get("nine_slice"):
                _check(rows, obj, "Technical", "nine_slice", "warn",
                       f"sprite 9-slice (border L,B,R,T = {s['border_lbrt']}): góc phải nằm gọn trong border, "
                       "phần giữa kéo giãn được")
            if s.get("same_texture"):
                _check(rows, obj, "Gameplay & Delivery", "atlas", "warn",
                       f"cắt từ cùng texture với {len(s['same_texture'])} sprite khác: ghép lại atlas đúng rect {s.get('rect')}")
    for kind, fname, key in (("ui", "ui.json", "elements"), ("2d/layered", "layers.json", "layers")):
        base = cand.joinpath(*kind.split("/"))
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            b = _jload(d / fname)
            if not b:
                continue
            n += 1
            obj = f"{kind.split('/')[-1]}:{d.name}"
            a = _jload(pack.joinpath(*kind.split("/"), d.name, fname))
            if not a:
                _check(rows, obj, "Gameplay & Delivery", "exists", "fail", "không có trong gói gốc")
                continue
            ea, eb = a.get(key) or [], b.get(key) or []
            if [e.get("path") for e in ea] != [e.get("path") for e in eb]:
                _check(rows, obj, "Gameplay & Delivery", "tree", "fail",
                       "cây phần tử/lớp khác gốc (thêm, bớt, đổi tên, đổi thứ tự)")
                continue
            moved = _moved(key, ea, eb)
            _check(rows, obj, "Gameplay & Delivery", "layout", "fail" if moved else "pass",
                   f"{len(moved)} phần tử đổi vị trí/anchor/thứ tự vẽ ({', '.join(moved[:4])})" if moved
                   else "bố cục, anchor, thứ tự vẽ giữ nguyên")
            if key == "elements":
                ta = {t["element"]: t["text"] for t in a.get("texts") or []}
                tx = [t["element"] for t in b.get("texts") or [] if ta.get(t["element"]) not in (None, t["text"])]
                if tx:
                    _check(rows, obj, "Gameplay & Delivery", "texts", "warn",
                           f"{len(tx)} text đổi nội dung: text do code điền (giá, số) sẽ bị ghi đè; bản địa hoá cần key")
    for d in sorted((cand / "rigs").iterdir()) if (cand / "rigs").is_dir() else []:
        if not (d / "model.glb").exists():
            continue
        n += 1
        obj, o = f"rig:{d.name}", pack / "rigs" / d.name / "model.glb"
        if not o.exists():
            _check(rows, obj, "Gameplay & Delivery", "exists", "fail", "rig không có trong gói gốc")
            continue
        ja, jb = _glb_json(o), _glb_json(d / "model.glb")
        ba = [ja["nodes"][j].get("name") for s in ja.get("skins") or [] for j in s["joints"]]
        bb = [jb["nodes"][j].get("name") for s in jb.get("skins") or [] for j in s["joints"]]
        aa = sorted(x.get("name") for x in ja.get("animations") or [])
        ab = sorted(x.get("name") for x in jb.get("animations") or [])
        _check(rows, obj, "Technical", "bones", "fail" if ba != bb else "pass",
               "tên/thứ tự xương khác gốc: animation và code bám theo tên xương" if ba != bb else f"{len(bb)} xương giữ nguyên")
        _check(rows, obj, "Gameplay & Delivery", "clips", "fail" if aa != ab else "pass", f"clip {ab} (gốc {aa})")
        sa, sb = glb_stats(o), glb_stats(d / "model.glb")
        _check(rows, obj, "Performance", "tris", "warn" if sb["tris"] > sa["tris"] * 1.1 else "pass",
               f"{sb['tris']} tris (gốc {sa['tris']})")
    return n


def _glb_json(path: Path) -> dict:
    import struct
    b = path.read_bytes()
    jl = struct.unpack_from("<I", b, 12)[0]
    return json.loads(b[20:20 + jl])


def to_markdown(rep: dict) -> str:
    icon = {"pass": "✅", "warn": "⚠️", "fail": "❌"}
    s = rep["summary"]
    lines = [f"# Kiểm tra gói reskin: {'ĐẠT' if rep['ok'] else 'CHƯA ĐẠT'}", "",
             f"{rep['objects_checked']} vật thể · ✅ {s['pass']} · ⚠️ {s['warn']} · ❌ {s['fail']}", ""]
    cur = None
    for r in sorted(rep["checks"], key=lambda r: (r["object"], {"fail": 0, "warn": 1, "pass": 2}[r["status"]])):
        if r["object"] != cur:
            cur = r["object"]
            lines += ["", f"## {cur}", ""]
        lines.append(f"- {icon[r['status']]} **{r['group']}** · `{r['check']}`: {r['message']}")
    return "\n".join(lines) + "\n"


def script_names(project: Path) -> dict[str, str]:
    """GUID → script name for MonoBehaviours (from .cs.meta and AssetRipper's MonoScript assets)."""
    out = {}
    for meta in (project / "Assets").rglob("*.cs.meta"):
        m = re.search(r"guid:\s*([0-9a-f]{32})", meta.read_text(encoding="utf-8", errors="replace"))
        if m:
            out[m.group(1)] = meta.name[:-8]
    return out
