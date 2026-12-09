"""Assembled 3D objects: what a player actually sees (a can, a crate, the cannon), rebuilt from AssetRipper prefabs.

A 3D game object is not one file. In the export it is a prefab whose GameObjects carry Transforms, a MeshFilter (mesh
asset), a MeshRenderer (materials) and the materials point at textures. Listing meshes and textures one by one (an
untextured mesh + a flattened UV atlas) shows nothing recognisable, which is why "the cans are missing" although every
piece was extracted. Here each prefab with renderers is assembled:
  - world transform of every renderer (position, rotation quaternion, scale, parent chain),
  - mesh geometry (raw or compressed, ripper_media.mesh_arrays) per sub-mesh, with the matching material,
  - material → base texture (_BaseMap, _MainTex, _MainTexture, …) + base colour,
and written as a self-contained GLB (embedded PNG textures, opens in any viewer / Unity / Blender) plus a PNG
thumbnail from a small software rasteriser (textured, lit, 3/4 view). Manifest type "model", category "objects".
"""

from __future__ import annotations

import io
import json
import re
import struct
from pathlib import Path

import numpy as np

TEX_SLOTS = ("_BaseMap", "_MainTex", "_MainTexture", "_BaseTexture", "_Albedo", "_AlbedoMap", "_Diffuse", "_DiffuseMap",
             "_BaseColorMap", "_Texture", "_Tex")
SKIP_TEX = re.compile(r"(normal|bump|mask|emiss|metal|occlu|detail|height|parallax|spec|rough|noise|matcap|ramp|lut)", re.I)
COLOR_SLOTS = ("_BaseColor", "_Color", "_MainColor", "_Tint", "_TintColor", "_Albedo_Color")


# ------------------------------------------------------------------ project indexes
def _guid(meta: Path) -> str | None:
    try:
        m = re.search(r"guid:\s*([0-9a-f]{32})", meta.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1) if m else None


def index(project: Path) -> dict:
    assets = project / "Assets"
    out = {"mesh": {}, "mat": {}, "tex": {}}
    for meta in assets.rglob("*.meta"):
        f = meta.with_suffix("")
        ext = f.suffix.lower()
        kind = ("mat" if ext == ".mat" else "tex" if ext in (".png", ".jpg", ".tga") else
                "mesh" if ext == ".asset" and f.parent.name == "Mesh" else None)
        if kind:
            g = _guid(meta)
            if g:
                out[kind][g] = f
    return out


def material(path: Path, tex_index: dict) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    tex = None
    # both layouts AssetRipper/Unity write: "      _MainTex:" and "    - _MainTex:"
    envs = re.findall(r"\n *-? *(_\w+):\n +m_Texture: \{fileID: -?\d+(?:, guid: ([0-9a-f]{32}))?", text)
    named = {n: g for n, g in envs if g}
    for slot in TEX_SLOTS:
        if named.get(slot) in tex_index:
            tex = tex_index[named[slot]]
            break
    if tex is None:
        tex = next((tex_index[g] for n, g in named.items() if g in tex_index and not SKIP_TEX.search(n)), None)
    color = [1.0, 1.0, 1.0, 1.0]
    for slot in COLOR_SLOTS:
        m = re.search(rf"\n *-? *{slot}: \{{r: ([-\d.e]+), g: ([-\d.e]+), b: ([-\d.e]+), a: ([-\d.e]+)\}}", text)
        if m:
            color = [float(x) for x in m.groups()]
            break
    return {"name": path.stem, "texture": tex, "color": color}


BUILTIN_GUID = "0000000000000000e000000000000000"  # Unity's built-in resources (Cube, Sphere, Quad…)
BUILTIN_MESH = {10202: "Cube", 10206: "Cylinder", 10207: "Sphere", 10208: "Capsule", 10209: "Plane", 10210: "Quad"}


def _mesh_ref(ref) -> str | None:
    """Mesh GUID, or "builtin:<fileID>" for Unity's primitive meshes (they are not files in any export)."""
    if not isinstance(ref, dict):
        return None
    g = _g(ref.get("guid"))
    if g == BUILTIN_GUID:
        return f"builtin:{ref.get('fileID')}" if ref.get("fileID") in BUILTIN_MESH else None
    return g


def builtin_mesh(file_id: int) -> dict | None:
    """Unity primitive meshes rebuilt with Unity's dimensions (cube 1, sphere d=1, plane 10×10, quad 1×1…)."""
    kind = BUILTIN_MESH.get(file_id)
    if kind == "Sphere" or kind == "Capsule":
        s = _sphere(16)
        pos = s["positions"].copy()
        if kind == "Capsule":
            pos[:, 1] = np.where(pos[:, 1] > 0, pos[:, 1] + 0.5, pos[:, 1] - 0.5)
        return {"name": kind, "positions": pos, "normals": s["normals"] / 2, "uvs": s["uvs"], "submeshes": [s["indices"].tolist()]}
    if kind in ("Quad", "Plane"):
        h = 0.5 if kind == "Quad" else 5.0
        if kind == "Quad":
            pos = np.array([[-h, -h, 0], [h, -h, 0], [-h, h, 0], [h, h, 0]], np.float32)
            nrm = np.tile([0, 0, -1], (4, 1)).astype(np.float32)
        else:
            pos = np.array([[-h, 0, -h], [h, 0, -h], [-h, 0, h], [h, 0, h]], np.float32)
            nrm = np.tile([0, 1, 0], (4, 1)).astype(np.float32)
        return {"name": kind, "positions": pos, "normals": nrm, "uvs": np.array([[0, 0], [1, 0], [0, 1], [1, 1]], np.float32),
                "submeshes": [[0, 2, 1, 2, 3, 1]]}
    if kind == "Cube":
        pos, nrm, uv, tri = [], [], [], []
        for axis in range(3):
            for sign in (-1, 1):
                n = np.zeros(3)
                n[axis] = sign
                u, v = np.roll(np.eye(3), 1, axis=1)[axis], np.roll(np.eye(3), 2, axis=1)[axis]
                base = len(pos)
                for du, dv in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                    pos.append(0.5 * (n + du * u + dv * v))
                    nrm.append(n)
                    uv.append([(du + 1) / 2, (dv + 1) / 2])
                tri += [base, base + 2, base + 1, base + 2, base + 3, base + 1] if sign > 0 else [base, base + 1, base + 2, base + 2, base + 1, base + 3]
        return {"name": kind, "positions": np.array(pos, np.float32), "normals": np.array(nrm, np.float32),
                "uvs": np.array(uv, np.float32), "submeshes": [tri]}
    if kind == "Cylinder":
        n, pos, nrm, uv, tri = 24, [], [], [], []
        for i in range(n + 1):
            a = 2 * np.pi * i / n
            x, z = 0.5 * np.cos(a), 0.5 * np.sin(a)
            pos += [[x, -1, z], [x, 1, z]]
            nrm += [[np.cos(a), 0, np.sin(a)]] * 2
            uv += [[i / n, 0], [i / n, 1]]
        for i in range(n):
            a = 2 * i
            tri += [a, a + 1, a + 2, a + 1, a + 3, a + 2]
        return {"name": kind, "positions": np.array(pos, np.float32), "normals": np.array(nrm, np.float32),
                "uvs": np.array(uv, np.float32), "submeshes": [tri]}
    return None


def _g(v) -> str | None:
    """GUID as text: YAML reads an all-digit GUID as an int (and drops leading zeros)."""
    return str(v).zfill(32) if isinstance(v, int) else v


# ------------------------------------------------------------------ transforms
def _trs(t: dict) -> np.ndarray:
    p = t.get("m_LocalPosition") or {}
    q = t.get("m_LocalRotation") or {}
    s = t.get("m_LocalScale") or {}
    x, y, z, w = (float(q.get(k, d)) for k, d in (("x", 0), ("y", 0), ("z", 0), ("w", 1)))
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * np.array([float(s.get(k, 1)) for k in "xyz"])
    m[:3, 3] = [float(p.get(k, 0)) for k in "xyz"]
    return m


def assemble(prefab: Path, idx: dict, mesh_cache: dict, mat_cache: dict, mat_loader=None) -> list[dict]:
    """[{positions, normals, uvs, indices, material}] in prefab space for every rendered sub-mesh.

    mat_loader(path, tex_index) -> material dict (default: base texture + colour, see material()); the layer pack
    passes a richer loader. Parts also carry "colors" / "uvs1" / "node" when the mesh has them."""
    load_mat = mat_loader or material
    from .extractors.ripper_media import mesh_arrays
    from .physics import _load
    objs = _load(prefab)
    by_id = {fid: (t, b) for t, fid, b in objs}
    tr_of_go, mf, mr = {}, {}, {}
    for t, fid, b in objs:
        go = (b.get("m_GameObject") or {}).get("fileID")
        if t in ("Transform", "RectTransform"):
            tr_of_go[go] = fid
        elif t == "MeshFilter":
            mf[go] = _mesh_ref(b.get("m_Mesh"))
        elif t == "MeshRenderer" and b.get("m_Enabled", 1):
            mr[go] = [_g(m.get("guid")) for m in b.get("m_Materials") or [] if isinstance(m, dict)]
        elif t == "SkinnedMeshRenderer" and b.get("m_Enabled", 1):
            mf[go] = _mesh_ref(b.get("m_Mesh"))
            mr[go] = [_g(m.get("guid")) for m in b.get("m_Materials") or [] if isinstance(m, dict)]
    parts = []
    for go, mats in mr.items():
        g = mf.get(go)
        if not g:
            continue
        if g not in mesh_cache:
            if g.startswith("builtin:"):
                mesh_cache[g] = builtin_mesh(int(g.split(":")[1]))
            elif g in idx["mesh"]:
                mesh_cache[g] = mesh_arrays(idx["mesh"][g])
            else:
                continue
        arr = mesh_cache[g]
        if not arr:
            continue
        world = np.eye(4)
        tid = tr_of_go.get(go)
        seen = set()
        while tid and tid in by_id and tid not in seen:
            seen.add(tid)
            t = by_id[tid][1]
            world = _trs(t) @ world
            tid = (t.get("m_Father") or {}).get("fileID")
        pos = np.c_[arr["positions"], np.ones(len(arr["positions"]))] @ world.T
        nrm = arr["normals"] @ np.linalg.inv(world[:3, :3]).T if arr["normals"] is not None else None
        if nrm is not None:
            nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
        for k, tri in enumerate(arr["submeshes"]):
            if not len(tri):
                continue
            mg = mats[min(k, len(mats) - 1)] if mats else None
            if mg not in mat_cache:
                mat_cache[mg] = load_mat(idx["mat"][mg], idx["tex"]) if mg in idx["mat"] else {"name": "default", "texture": None, "color": [.8, .8, .8, 1]}
            parts.append({"positions": pos[:, :3].astype(np.float32), "normals": nrm.astype(np.float32) if nrm is not None else None,
                          "uvs": arr["uvs"], "indices": np.asarray(tri, np.uint32), "material": mat_cache[mg],
                          "colors": arr.get("colors"), "uvs1": arr.get("uvs1"), "node": go, "mesh": arr.get("name")})
    return parts


# ------------------------------------------------------------------ GLB
def _st_transform(st) -> dict | None:
    """Unity _ST (tiling x/y, offset x/y; v up) → KHR_texture_transform (v down): offset_y = 1 - scale_y - offset_y."""
    if not st:
        return None
    sx, sy, ox, oy = (float(v) for v in st)
    if (sx, sy, ox, oy) == (1.0, 1.0, 0.0, 0.0):
        return None
    return {"offset": [ox, 1.0 - sy - oy], "scale": [sx, sy]}


def to_glb(parts: list[dict], extras: dict | None = None, lights: list[dict] | None = None) -> bytes:
    """glTF 2.0 binary with embedded PNG textures. Unity (left-handed) → glTF (right-handed): mirror X, flip winding.

    Base material dict: {name, texture, color}. Optional keys (layer pack): st, normal, normal_scale, emission,
    emissive (linear rgb, may be > 1), occlusion, occlusion_strength, unlit, alpha_mode, alpha_cutoff, extras,
    vertex_colors ("COLOR_0" when the shader multiplies by them, else kept as custom "_UNITY_COLOR").
    Parts may carry "colors" (n×4) and "uvs1" (n×2). lights: [{name, type, color, intensity, rotation(xyzw Unity)}]."""
    from PIL import Image
    bin_, views, accessors, meshes_prims, materials, images, textures = bytearray(), [], [], [], [], [], []
    mat_ids: dict[int, int] = {}
    img_ids: dict[str, int] = {}
    used_ext: set[str] = set()

    def view(data: bytes, target=None) -> int:
        while len(bin_) % 4:
            bin_.append(0)
        views.append({"buffer": 0, "byteOffset": len(bin_), "byteLength": len(data), **({"target": target} if target else {})})
        bin_.extend(data)
        return len(views) - 1

    def acc(arr: np.ndarray, typ: str, ctype: int, target=None, minmax=False) -> int:
        a = {"bufferView": view(arr.tobytes(), target), "componentType": ctype, "count": len(arr), "type": typ}
        if minmax:
            a["min"], a["max"] = arr.min(axis=0).tolist(), arr.max(axis=0).tolist()
        accessors.append(a)
        return len(accessors) - 1

    def tex_ref(path, st=None) -> dict | None:
        """Texture info for a PNG path (each image embedded once)."""
        if not path:
            return None
        key = str(path)
        if key not in img_ids:
            try:
                buf = io.BytesIO()
                with Image.open(path) as im:
                    im.convert("RGBA").save(buf, "PNG")
            except OSError:
                return None
            images.append({"bufferView": view(buf.getvalue()), "mimeType": "image/png", "name": Path(path).stem})
            textures.append({"source": len(images) - 1})
            img_ids[key] = len(textures) - 1
        ref = {"index": img_ids[key]}
        tt = _st_transform(st)
        if tt:
            ref["extensions"] = {"KHR_texture_transform": tt}
            used_ext.add("KHR_texture_transform")
        return ref

    for p in parts:
        m = p["material"]
        if id(m) not in mat_ids:
            pbr = {"baseColorFactor": [float(c) for c in m["color"]], "metallicFactor": 0.0, "roughnessFactor": 0.8}
            gm = {"name": m["name"], "pbrMetallicRoughness": pbr, "doubleSided": m.get("double_sided", True)}
            ref = tex_ref(m.get("texture"), m.get("st"))
            if ref:
                pbr["baseColorTexture"] = ref
            ref = tex_ref(m.get("normal"), m.get("normal_st"))
            if ref:
                if m.get("normal_scale") not in (None, 1, 1.0):
                    ref["scale"] = float(m["normal_scale"])
                gm["normalTexture"] = ref
            ref = tex_ref(m.get("occlusion"))
            if ref:
                if m.get("occlusion_strength") not in (None, 1, 1.0):
                    ref["strength"] = float(m["occlusion_strength"])
                gm["occlusionTexture"] = ref
            em = m.get("emissive")
            if em and max(em[:3]) > 0:
                peak = max(float(c) for c in em[:3])
                gm["emissiveFactor"] = [float(c) / max(peak, 1.0) for c in em[:3]]
                if peak > 1.0:
                    gm.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {"emissiveStrength": peak}
                    used_ext.add("KHR_materials_emissive_strength")
                ref = tex_ref(m.get("emission"), m.get("emission_st"))
                if ref:
                    gm["emissiveTexture"] = ref
            if m.get("unlit"):
                gm.setdefault("extensions", {})["KHR_materials_unlit"] = {}
                used_ext.add("KHR_materials_unlit")
            if m.get("alpha_mode") in ("MASK", "BLEND"):
                gm["alphaMode"] = m["alpha_mode"]
                if m["alpha_mode"] == "MASK":
                    gm["alphaCutoff"] = float(m.get("alpha_cutoff", 0.5))
            if m.get("extras"):
                gm["extras"] = m["extras"]
            materials.append(gm)
            mat_ids[id(m)] = len(materials) - 1
        pos = p["positions"].copy()
        pos[:, 0] *= -1
        attrs = {"POSITION": acc(pos, "VEC3", 5126, 34962, True)}
        if p["normals"] is not None:
            n = p["normals"].copy()
            n[:, 0] *= -1
            attrs["NORMAL"] = acc(n.astype(np.float32), "VEC3", 5126, 34962)
        if p["uvs"] is not None:
            uv = p["uvs"].copy()
            uv[:, 1] = 1 - uv[:, 1]
            attrs["TEXCOORD_0"] = acc(uv.astype(np.float32), "VEC2", 5126, 34962)
            if p.get("uvs1") is not None and len(p["uvs1"]) == len(uv):
                uv1 = p["uvs1"].copy()
                uv1[:, 1] = 1 - uv1[:, 1]
                attrs["TEXCOORD_1"] = acc(uv1.astype(np.float32), "VEC2", 5126, 34962)
        col = p.get("colors")
        if col is not None and len(col) == len(pos) and m.get("vertex_colors"):
            attrs[m["vertex_colors"]] = acc(np.clip(col, 0, None).astype(np.float32), "VEC4", 5126, 34962)
        idx = p["indices"].reshape(-1, 3)[:, [0, 2, 1]].reshape(-1).astype(np.uint32)
        meshes_prims.append({"attributes": attrs, "indices": acc(idx, "SCALAR", 5125, 34963), "material": mat_ids[id(m)]})
    nodes = [{"mesh": 0, "name": "model"}]
    gltf = {"asset": {"version": "2.0", "generator": "ConvertGame"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": nodes, "meshes": [{"primitives": meshes_prims}], "materials": materials,
            "buffers": [{"byteLength": len(bin_)}], "bufferViews": views, "accessors": accessors}
    if lights:
        kl = []
        for li in lights:
            typ = {"directional": "directional", "point": "point", "spot": "spot"}.get(li.get("type"))
            if not typ:
                continue
            entry = {"type": typ, "name": li.get("name", typ), "color": [float(c) for c in li.get("color", [1, 1, 1])[:3]],
                     "intensity": float(li.get("intensity", 1.0))}
            if typ == "spot":
                a = np.radians(float(li.get("spot_angle", 30)) / 2)
                entry["spot"] = {"innerConeAngle": 0.0, "outerConeAngle": float(a)}
            if typ != "directional" and li.get("range"):
                entry["range"] = float(li["range"])
            kl.append(entry)
            x, y, z, w = (float(v) for v in (li.get("rotation") or [0, 0, 0, 1]))
            # Unity light shines along +Z, glTF along -Z; mirroring X maps quaternion (x,y,z,w) → (x,-y,-z,w),
            # then a 180° turn about Y makes -Z the forward axis.
            q = np.array([x, -y, -z, w])
            r = np.array([0.0, 1.0, 0.0, 0.0])  # 180° about Y
            qw = q[3] * r[3] - q[:3] @ r[:3]
            qv = q[3] * r[:3] + r[3] * q[:3] + np.cross(q[:3], r[:3])
            nodes.append({"name": li.get("name", typ), "rotation": [float(v) for v in (*qv, qw)],
                          "extensions": {"KHR_lights_punctual": {"light": len(kl) - 1}}})
            gltf["scenes"][0]["nodes"].append(len(nodes) - 1)
        if kl:
            gltf["extensions"] = {"KHR_lights_punctual": {"lights": kl}}
            used_ext.add("KHR_lights_punctual")
    if extras:
        gltf["asset"]["extras"] = extras
    if used_ext:
        gltf["extensionsUsed"] = sorted(used_ext)
    if images:
        gltf.update(images=images, textures=textures, samplers=[{}])
        for t in textures:
            t["sampler"] = 0
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    while len(bin_) % 4:
        bin_.append(0)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(bin_), 0x004E4942) + bytes(bin_)
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


# ------------------------------------------------------------------ thumbnail
def render(parts: list[dict], size: int = 256, yaw: float = 35, pitch: float = -22) -> "Image.Image":
    """Textured, lit 3/4 view (z-buffer rasteriser in numpy; enough for game props)."""
    from PIL import Image
    allp = np.concatenate([p["positions"] for p in parts])
    c = (allp.min(0) + allp.max(0)) / 2
    ya, pa = np.radians(yaw), np.radians(pitch)
    ry = np.array([[np.cos(ya), 0, np.sin(ya)], [0, 1, 0], [-np.sin(ya), 0, np.cos(ya)]])
    rx = np.array([[1, 0, 0], [0, np.cos(pa), -np.sin(pa)], [0, np.sin(pa), np.cos(pa)]])
    rot = rx @ ry
    proj_all = (allp - c) @ rot.T
    span = max(np.ptp(proj_all[:, 0]), np.ptp(proj_all[:, 1]), 1e-6)
    k = size * 0.86 / span
    img = np.zeros((size, size, 4), np.float32)
    zbuf = np.full((size, size), -np.inf, np.float32)
    light = np.array([0.4, 0.7, -0.6])
    light /= np.linalg.norm(light)
    texcache: dict = {}
    for p in parts:
        v = (p["positions"] - c) @ rot.T
        sx = v[:, 0] * k + size / 2
        sy = -v[:, 1] * k + size / 2
        sz = -v[:, 2]
        m = p["material"]
        tex = None
        if m.get("texture"):
            key = str(m["texture"])
            if key not in texcache:
                try:
                    with Image.open(m["texture"]) as im:
                        texcache[key] = np.asarray(im.convert("RGBA").resize((min(im.width, 512), min(im.height, 512))), np.float32) / 255
                except OSError:
                    texcache[key] = None
            tex = texcache[key]
        col = np.array(m["color"], np.float32)
        uv = p["uvs"]
        tris = p["indices"].reshape(-1, 3)
        for a, b, cc in tris:
            xs, ys = sx[[a, b, cc]], sy[[a, b, cc]]
            x0, x1 = max(int(xs.min()), 0), min(int(xs.max()) + 1, size)
            y0, y1 = max(int(ys.min()), 0), min(int(ys.max()) + 1, size)
            if x0 >= x1 or y0 >= y1:
                continue
            d = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
            if abs(d) < 1e-9:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
            w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / d
            w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / d
            w2 = 1 - w0 - w1
            inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            if not inside.any():
                continue
            z = w0 * sz[a] + w1 * sz[b] + w2 * sz[cc]
            zb = zbuf[y0:y1, x0:x1]
            vis = inside & (z > zb)
            if not vis.any():
                continue
            n = np.cross(v[b] - v[a], v[cc] - v[a])
            nn = np.linalg.norm(n)
            shade = 0.45 + 0.55 * abs(float(n @ light / nn)) if nn > 0 else 1.0
            if tex is not None and uv is not None:
                u = (w0 * uv[a, 0] + w1 * uv[b, 0] + w2 * uv[cc, 0]) % 1.0
                vv = (w0 * uv[a, 1] + w1 * uv[b, 1] + w2 * uv[cc, 1]) % 1.0
                th, tw = tex.shape[:2]
                px = tex[((1 - vv) * (th - 1)).astype(int), (u * (tw - 1)).astype(int)]
                rgb = px[..., :3] * col[:3] * shade
            else:
                rgb = np.broadcast_to(col[:3] * shade, (y1 - y0, x1 - x0, 3))
            zb[vis] = z[vis]
            img[y0:y1, x0:x1, :3][vis] = rgb[vis]
            img[y0:y1, x0:x1, 3][vis] = 1.0
    return Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8), "RGBA")


def _sphere(n: int = 12) -> dict:
    lat, lon = np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1)
    th, ph = np.meshgrid(lat, lon, indexing="ij")
    pos = np.stack([np.sin(th) * np.cos(ph), np.cos(th), np.sin(th) * np.sin(ph)], -1).reshape(-1, 3) * 0.5
    uv = np.stack([ph / (2 * np.pi), 1 - th / np.pi], -1).reshape(-1, 2)
    w = 2 * n + 1
    idx = []
    for i in range(n):
        for j in range(2 * n):
            a, b, c, d = i * w + j, i * w + j + 1, (i + 1) * w + j, (i + 1) * w + j + 1
            idx += [a, c, b, b, c, d]
    return {"positions": pos.astype(np.float32), "normals": pos.astype(np.float32) * 2, "uvs": uv.astype(np.float32),
            "indices": np.asarray(idx, np.uint32)}


def material_preview(mat: Path, idx: dict, dest: Path, size: int = 128) -> bool:
    """Material shown on a sphere (base texture + colour), like Unity's material preview."""
    m = material(mat, idx["tex"])
    part = {**_sphere(), "material": m}
    dest.parent.mkdir(parents=True, exist_ok=True)
    render([part], size=size, yaw=20, pitch=-15).save(dest)
    return True


# ------------------------------------------------------------------ 2D objects (SpriteRenderer hierarchies)
def sprite_index(project: Path) -> dict[str, Path]:
    out = {}
    for meta in (project / "Assets").rglob("*.asset.meta"):
        f = meta.with_suffix("")
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:200]
        except OSError:
            continue
        if "\nSprite:" in head:
            g = _guid(meta)
            if g:
                out[g] = f
    return out


def crop_sprite(asset: Path, tex_index: dict, cache: dict) -> dict | None:
    """Sprite asset → {img, pivot (0..1, y up), ppu} cropped from its texture (atlas aware)."""
    if asset in cache:
        return cache[asset]
    from PIL import Image
    text = asset.read_text(encoding="utf-8", errors="replace")
    num = lambda k: float(re.search(rf"\n    {k}: *([-\d.e]+)", text).group(1))  # noqa: E731
    try:
        x, y, w, h = num("x"), num("y"), num("width"), num("height")
        g = re.search(r"texture: *\{[^}]*guid: *([0-9a-f]{32})", text)
        tex = tex_index.get(g.group(1) if g else "")
        pv = re.search(r"m_Pivot: \{x: ([-\d.e]+), y: ([-\d.e]+)\}", text)
        ppu = re.search(r"m_PixelsToUnits: *([-\d.e]+)", text)
        if not tex or w <= 0 or h <= 0:
            cache[asset] = None
            return None
        key = ("tex", str(tex))
        if key not in cache:
            cache[key] = Image.open(tex).convert("RGBA")
        im = cache[key]
        H = im.height
        crop = im.crop((int(round(x)), int(round(H - y - h)), int(round(x + w)), int(round(H - y))))
        cache[asset] = {"img": crop, "pivot": (float(pv.group(1)), float(pv.group(2))) if pv else (0.5, 0.5),
                        "ppu": float(ppu.group(1)) if ppu else 100.0}
    except (AttributeError, OSError, ValueError):
        cache[asset] = None
    return cache[asset]


def _sorting_layers(project: Path) -> dict[int, int]:
    try:
        text = (project / "ProjectSettings" / "TagManager.asset").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    ids = [int(x) for x in re.findall(r"uniqueID: *(-?\d+)", text)]
    return {u: i for i, u in enumerate(ids)}


def render_2d(prefab: Path, idx: dict, sprites: dict, cache: dict, layers: dict, size: int = 320) -> tuple | None:
    """Composite every active SpriteRenderer of a prefab in sorting order. Returns (image, renderer count)."""
    from PIL import Image
    from .physics import _load
    objs = _load(prefab)
    by_id = {fid: (t, b) for t, fid, b in objs}
    active = {fid: b.get("m_IsActive", 1) for t, fid, b in objs if t == "GameObject"}
    tr_of_go = {(b.get("m_GameObject") or {}).get("fileID"): fid for t, fid, b in objs if t in ("Transform", "RectTransform")}
    items = []
    for n, (t, fid, b) in enumerate(objs):
        if t != "SpriteRenderer" or not b.get("m_Enabled", 1):
            continue
        ref = b.get("m_Sprite") or {}
        sp = sprites.get(_g(ref.get("guid")) or "")
        if not sp:
            continue
        s = crop_sprite(sp, idx["tex"], cache)
        if not s:
            continue
        go = (b.get("m_GameObject") or {}).get("fileID")
        world, tid, ok, seen = np.eye(4), tr_of_go.get(go), bool(active.get(go, 1)), set()
        while tid and tid in by_id and tid not in seen:
            seen.add(tid)
            tb = by_id[tid][1]
            ok = ok and bool(active.get((tb.get("m_GameObject") or {}).get("fileID"), 1))
            world = _trs(tb) @ world
            tid = (tb.get("m_Father") or {}).get("fileID")
        if not ok:
            continue
        iw, ih = s["img"].size
        if b.get("m_DrawMode", 0) and isinstance(b.get("m_Size"), dict):
            wu, hu = float(b["m_Size"].get("x", iw / s["ppu"])), float(b["m_Size"].get("y", ih / s["ppu"]))
        else:
            wu, hu = iw / s["ppu"], ih / s["ppu"]
        px, py = s["pivot"]
        x0, x1, y0, y1 = -px * wu, (1 - px) * wu, -py * hu, (1 - py) * hu
        if b.get("m_FlipX"):
            x0, x1 = -x0, -x1
        if b.get("m_FlipY"):
            y0, y1 = -y0, -y1
        # sprite pixel (u, v from top-left) → world (x, y)
        A = world[:2, :2] @ np.array([[(x1 - x0) / iw, 0], [0, -(y1 - y0) / ih]])
        t0 = world[:2, :2] @ np.array([x0, y1]) + world[:2, 3]
        col = b.get("m_Color") or {}
        tint = tuple(float(col.get(k, 1)) for k in "rgba")
        corners = [A @ np.array(c) + t0 for c in ((0, 0), (iw, 0), (0, ih), (iw, ih))]
        items.append({"key": (layers.get(b.get("m_SortingLayerID", 0), 0), b.get("m_SortingOrder", 0), -world[2, 3], n),
                      "img": s["img"], "A": A, "t": t0, "tint": tint, "corners": corners})
    if not items:
        return None
    pts = np.array([c for it in items for c in it["corners"]])
    mn, mx = pts.min(0), pts.max(0)
    span = np.maximum(mx - mn, 1e-6)
    k = size / span.max()
    W, H = max(int(span[0] * k), 1), max(int(span[1] * k), 1)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for it in sorted(items, key=lambda i: i["key"]):
        # canvas (cx, cy) = k * (world - [mn.x, mx.y]) with y flipped; compose with sprite → world
        M = np.array([[k, 0], [0, -k]]) @ it["A"]
        c = np.array([k, -k]) * (it["t"] - np.array([mn[0], mx[1]]))
        cs = np.array([M @ np.array(p) + c for p in ((0, 0), (it["img"].width, 0), (0, it["img"].height),
                                                     (it["img"].width, it["img"].height))])
        bx0, by0 = np.floor(cs.min(0)).astype(int)
        bx1, by1 = np.ceil(cs.max(0)).astype(int)
        bw, bh = bx1 - bx0, by1 - by0
        if bw <= 0 or bh <= 0 or bw > 4 * W + 10 or bh > 4 * H + 10 or abs(np.linalg.det(M)) < 1e-9:
            continue
        inv = np.linalg.inv(M)
        off = inv @ (np.array([bx0, by0]) - c)
        layer = it["img"].transform((bw, bh), Image.AFFINE, (inv[0, 0], inv[0, 1], off[0], inv[1, 0], inv[1, 1], off[1]),
                                    resample=Image.BILINEAR)
        if it["tint"] != (1.0, 1.0, 1.0, 1.0):
            arr = np.asarray(layer, np.float32) * np.array(it["tint"], np.float32)
            layer = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")
        canvas.alpha_composite(layer, (int(bx0), int(by0))) if bx0 >= 0 and by0 >= 0 else canvas.paste(
            Image.alpha_composite(canvas.crop((bx0, by0, bx1, by1)), layer), (int(bx0), int(by0)))
    return canvas, len(items)


# ------------------------------------------------------------------ workspace
def build_models(ws: Path, manifest=None, log=print, max_tris: int = 60000) -> dict:
    """One model per prefab that renders meshes. Adds them to the manifest (or manifest.json when not given)."""
    ws = Path(ws)
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return {"skipped": "no Unity project"}
    idx = index(project)
    out_dir = ws / "output" / "models"
    out_dir.mkdir(parents=True, exist_ok=True)
    mesh_cache, mat_cache, rows = {}, {}, []
    sprites, sprite_cache, layers = None, {}, _sorting_layers(project)
    for prefab in sorted((project / "Assets").rglob("*.prefab")):
        try:
            text = prefab.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\nMeshRenderer:" not in text and "\nSkinnedMeshRenderer:" not in text:
            if "\nSpriteRenderer:" not in text:
                continue
            if sprites is None:
                sprites = sprite_index(project)
            try:  # 2D object: the sprites of the prefab composited as the player sees them
                res = render_2d(prefab, idx, sprites, sprite_cache, layers)
            except Exception as e:  # noqa: BLE001
                log(f"      model 2D {prefab.stem}: lỗi {e}")
                continue
            if res:
                name = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefab.stem)
                res[0].save(out_dir / f"{name}.png")
                rows.append({"name": name, "prefab": prefab.relative_to(project).as_posix(), "kind": "2d",
                             "sprites": res[1], "w": res[0].width, "h": res[0].height})
            continue
        try:
            parts = assemble(prefab, idx, mesh_cache, mat_cache)
        except Exception as e:  # noqa: BLE001 - one odd prefab must not stop the export
            log(f"      model {prefab.stem}: lỗi {e}")
            continue
        tris = sum(len(p["indices"]) // 3 for p in parts)
        if not parts or tris > max_tris:
            continue
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefab.stem)
        (out_dir / f"{name}.glb").write_bytes(to_glb(parts))
        render(parts).save(out_dir / f"{name}.png")
        rows.append({"name": name, "prefab": prefab.relative_to(project).as_posix(), "tris": tris,
                     "materials": sorted({p["material"]["name"] for p in parts}),
                     "textures": sorted({Path(p["material"]["texture"]).stem for p in parts if p["material"].get("texture")})})
    (ws / "models.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    _add_to_manifest(ws, rows, manifest)
    n2 = sum(r.get("kind") == "2d" for r in rows)
    log(f"      models: {len(rows) - n2} vật thể 3D (GLB) + {n2} vật thể 2D ghép từ prefab, có ảnh xem trước")
    return {"models": len(rows) - n2, "objects_2d": n2}


def _add_to_manifest(ws: Path, rows: list[dict], manifest=None) -> None:
    from .manifest import Asset
    new = [Asset("model", f"models/{r['name']}.png", f"assetripper:{r['prefab']}", subtype="2d",
                 meta={"thumb": f"models/{r['name']}.png", "w": r["w"], "h": r["h"], "sprites": r["sprites"], "via": "prefab"})
           if r.get("kind") == "2d" else
           Asset("model", f"models/{r['name']}.glb", f"assetripper:{r['prefab']}",
                 meta={"thumb": f"models/{r['name']}.png", "tris": r["tris"], "materials": r["materials"],
                       "textures": r["textures"], "via": "prefab"}) for r in rows]
    if manifest is not None:
        manifest.assets = [a for a in manifest.assets if a.type != "model"] + new
        return
    from dataclasses import asdict
    f = ws / "manifest.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["assets"] = [a for a in data["assets"] if a.get("type") != "model"] + [asdict(a) for a in new]
    counts: dict[str, int] = {}
    for a in data["assets"]:
        key = a["type"] if not a.get("subtype") else f"{a['type']}/{a['subtype']}"
        counts[key] = counts.get(key, 0) + 1
    data.setdefault("summary", {})["by_type"] = dict(sorted(counts.items()))
    data["summary"]["total"] = len(data["assets"])
    f.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
