"""Reskin inputs for one 3D object, computed exactly from the ripped geometry (no AI, no guessing).

objects/<Name>/reskin/
  uv/<tex>__wire.png       UV wireframe of this object over the texture's pixel grid (transparent; overlay on the texture)
  uv/<tex>__islands.png    every UV island filled with its own colour (transparent elsewhere)
  uv/<tex>__mask.png       texels this object actually uses (white) - the region a repaint may change
  uv/<tex>__parts.png      UV-space ID map: one colour per sub-mesh / material slot
  uv/<tex>__vcolor.png     mesh vertex colour baked into UV space (only when the mesh has varying vertex colour)
  uv/<tex>__preview.png    small texture + wireframe composite for humans
  views/<view>_albedo.png  unlit base colour (texture x colour, tiling applied), transparent background
  views/<view>_normal.png  view-space normal (R right, G up, B towards camera) - ControlNet/normal-bae convention
  views/<view>_depth.png   depth, near = white (ControlNet depth convention), object-normalised
  views/<view>_matid.png   ID map by material (legend in reskin.json)
  palette.png              swatches of the visible colours
  reskin.json              cameras, palette, UV stats (islands, coverage, texel density), what may change / must stay

Views are orthographic from the object's bounding-box centre; reskin.json stores yaw/pitch/scale/centre so an image made
from a view can be projected back onto the mesh.
"""

from __future__ import annotations

import colorsys
import json
from pathlib import Path

import numpy as np

VIEWS = {"front": (0, 0), "right": (90, 0), "back": (180, 0), "three_quarter": (35, -22)}
VIEW_SIZE = 512
MAX_UV = 2048


def _ids_colors(n: int) -> np.ndarray:
    """n well-separated colours (golden-ratio hues), stable across runs."""
    out = []
    for i in range(n):
        h = (i * 0.618033988749895) % 1.0
        out.append(colorsys.hsv_to_rgb(h, 0.65 if i % 2 else 0.85, 0.95 if i % 3 else 0.8))
    return np.array(out, np.float32).reshape(-1, 3)


def _hex(c) -> str:
    return "#" + "".join(f"{int(round(max(0, min(1, float(v))) * 255)):02x}" for v in c[:3])


# ------------------------------------------------------------------ rasteriser (visibility buffer)
def raster(xy: np.ndarray, z: np.ndarray | None, tris: np.ndarray, h: int, w: int):
    """Triangle id + barycentrics per pixel. xy in pixels (V,2); z larger = nearer (None: later triangles win)."""
    tid = np.full((h, w), -1, np.int64)
    bary = np.zeros((h, w, 3), np.float32)
    zb = np.full((h, w), -np.inf, np.float32)
    xs_all, ys_all = xy[:, 0], xy[:, 1]
    for i, (a, b, c) in enumerate(tris):
        xs, ys = xs_all[[a, b, c]], ys_all[[a, b, c]]
        x0, x1 = max(int(np.floor(xs.min())), 0), min(int(np.ceil(xs.max())) + 1, w)
        y0, y1 = max(int(np.floor(ys.min())), 0), min(int(np.ceil(ys.max())) + 1, h)
        if x0 >= x1 or y0 >= y1:
            continue
        d = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(d) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / d
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / d
        w2 = 1 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any():
            continue
        if z is not None:
            zz = w0 * z[a] + w1 * z[b] + w2 * z[c]
            sub = zb[y0:y1, x0:x1]
            vis = inside & (zz > sub)
            sub[vis] = zz[vis]
        else:
            vis = inside
        if not vis.any():
            continue
        tid[y0:y1, x0:x1][vis] = i
        bb = bary[y0:y1, x0:x1]
        bb[..., 0][vis], bb[..., 1][vis], bb[..., 2][vis] = w0[vis], w1[vis], w2[vis]
    return tid, bary


def _interp(attr: np.ndarray, tris: np.ndarray, tid: np.ndarray, bary: np.ndarray) -> np.ndarray:
    """Per-pixel attribute for covered pixels (returns (H,W,C), zeros where tid < 0)."""
    out = np.zeros(tid.shape + (attr.shape[1],), np.float32)
    m = tid >= 0
    t = tris[tid[m]]
    b = bary[m]
    out[m] = attr[t[:, 0]] * b[:, :1] + attr[t[:, 1]] * b[:, 1:2] + attr[t[:, 2]] * b[:, 2:3]
    return out


# ------------------------------------------------------------------ mesh helpers
def _merge(parts: list[dict]) -> dict:
    """All parts in one vertex/triangle set; per-triangle part index; flat normals where the mesh has none."""
    pos, nrm, uv, col, tris, tpart = [], [], [], [], [], []
    off = 0
    for i, p in enumerate(parts):
        v = p["positions"].astype(np.float64)
        t = p["indices"].reshape(-1, 3).astype(np.int64)
        n = p.get("normals")
        if n is None:
            fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
            n = np.zeros_like(v)
            for k in range(3):
                np.add.at(n, t[:, k], fn)
            n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        u = p.get("uvs")
        c = p.get("colors")
        pos.append(v)
        nrm.append(np.asarray(n, np.float64))
        uv.append(np.asarray(u, np.float64)[:, :2] if u is not None else np.zeros((len(v), 2)))
        col.append(np.asarray(c, np.float64)[:, :4] if c is not None else np.ones((len(v), 4)))
        tris.append(t + off)
        tpart.append(np.full(len(t), i))
        off += len(v)
    return {"pos": np.concatenate(pos), "nrm": np.concatenate(nrm), "uv": np.concatenate(uv), "col": np.concatenate(col),
            "tris": np.concatenate(tris), "tpart": np.concatenate(tpart)}


def islands(tris: np.ndarray, n_vertices: int) -> np.ndarray:
    """UV island id per triangle: triangles sharing a vertex index (Unity splits vertices at UV seams) are one island."""
    parent = np.arange(n_vertices)

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    for a, b, c in tris:
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[rc] = ra
    roots = np.array([find(a) for a in tris[:, 0]]) if len(tris) else np.zeros(0, int)
    _, ids = np.unique(roots, return_inverse=True)
    return ids


def _tex(path, cache: dict, cap: int = 1024):
    from PIL import Image
    key = str(path)
    if key not in cache:
        try:
            with Image.open(path) as im:
                full = im.size
                im = im.convert("RGBA")
                if max(im.size) > cap:
                    im.thumbnail((cap, cap))
                cache[key] = (np.asarray(im, np.float32) / 255, full)
        except OSError:
            cache[key] = (None, None)
    return cache[key]


def _sample(tex: np.ndarray, uv: np.ndarray, st) -> np.ndarray:
    sx, sy, ox, oy = (float(v) for v in (st or (1, 1, 0, 0)))
    u = (uv[:, 0] * sx + ox) % 1.0
    v = (uv[:, 1] * sy + oy) % 1.0
    th, tw = tex.shape[:2]
    return tex[((1 - v) * (th - 1)).round().astype(int), (u * (tw - 1)).round().astype(int)]


# ------------------------------------------------------------------ views
def _rot(yaw: float, pitch: float) -> np.ndarray:
    ya, pa = np.radians(yaw), np.radians(pitch)
    ry = np.array([[np.cos(ya), 0, np.sin(ya)], [0, 1, 0], [-np.sin(ya), 0, np.cos(ya)]])
    rx = np.array([[1, 0, 0], [0, np.cos(pa), -np.sin(pa)], [0, np.sin(pa), np.cos(pa)]])
    return rx @ ry


def render_views(parts: list[dict], out: Path, size: int = VIEW_SIZE, texcache: dict | None = None) -> dict:
    """albedo / normal / depth / matid for each view. Camera looks along +Z (Unity default) after yaw/pitch."""
    from PIL import Image
    texcache = {} if texcache is None else texcache
    m = _merge(parts)
    out.mkdir(parents=True, exist_ok=True)
    centre = (m["pos"].min(0) + m["pos"].max(0)) / 2
    mats = []
    for p in parts:
        if p["material"].get("name") not in mats:
            mats.append(p["material"].get("name"))
    mat_of_part = np.array([mats.index(p["material"].get("name")) for p in parts])
    idcol = _ids_colors(len(mats))
    cams, visible = {}, []
    for view, (yaw, pitch) in VIEWS.items():
        rot = _rot(yaw, pitch)
        v = (m["pos"] - centre) @ rot.T
        span = max(np.ptp(v[:, 0]), np.ptp(v[:, 1]), 1e-6)
        k = size * 0.86 / span
        xy = np.c_[v[:, 0] * k + size / 2, -v[:, 1] * k + size / 2]
        tid, bary = raster(xy, -v[:, 2], m["tris"], size, size)
        cov = tid >= 0
        # albedo per part (texture x colour, tiling applied)
        alb = np.zeros((size, size, 4), np.float32)
        uvp = _interp(m["uv"], m["tris"], tid, bary)
        tpart = np.where(cov, m["tpart"][np.maximum(tid, 0)], -1)
        for i, p in enumerate(parts):
            sel = tpart == i
            if not sel.any():
                continue
            mt = p["material"]
            col = np.array(mt.get("color") or [1, 1, 1, 1], np.float32)
            rgb = np.broadcast_to(col[:3], (int(sel.sum()), 3)).copy()
            if mt.get("texture"):
                tex, _ = _tex(mt["texture"], texcache)
                if tex is not None:
                    rgb = _sample(tex, uvp[sel], mt.get("st"))[:, :3] * col[:3]
            alb[sel, :3] = rgb
            alb[sel, 3] = 1
        visible.append(alb[cov][:, :3])
        nv = _interp(m["nrm"] @ rot.T, m["tris"], tid, bary)
        nv /= np.maximum(np.linalg.norm(nv, axis=2, keepdims=True), 1e-9)
        nv[..., 2] *= -1  # towards camera = -Z in view space
        back = nv[..., 2] < 0  # back face seen (double-sided): show the side facing us
        nv[back] *= -1
        nrm = np.zeros((size, size, 4), np.float32)
        nrm[..., :3] = nv * 0.5 + 0.5
        nrm[..., 3] = cov
        zv = _interp((-v[:, 2:3]), m["tris"], tid, bary)[..., 0]
        dep = np.zeros((size, size), np.float32)
        if cov.any():
            lo, hi = zv[cov].min(), zv[cov].max()
            dep[cov] = 0.15 + 0.85 * (zv[cov] - lo) / max(hi - lo, 1e-9)  # near = white
        mid = np.zeros((size, size, 4), np.float32)
        mid[cov, :3] = idcol[mat_of_part[tpart[cov]]]
        mid[cov, 3] = 1
        for name, arr, mode in (("albedo", alb, "RGBA"), ("normal", nrm, "RGBA"), ("matid", mid, "RGBA")):
            Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), mode).save(out / f"{view}_{name}.png")
        Image.fromarray((dep * 255).astype(np.uint8), "L").save(out / f"{view}_depth.png")
        cams[view] = {"yaw": yaw, "pitch": pitch, "projection": "orthographic", "size_px": size,
                      "pixels_per_unit": round(float(k), 6), "centre_unity": [round(float(c), 6) for c in centre],
                      "look": "+Z after rotating the object by -yaw (Y) and -pitch (X); screen x = +X, y = +Y up",
                      "coverage": round(float(cov.mean()), 4)}
    legend = {name: _hex(idcol[i]) for i, name in enumerate(mats)}
    return {"cameras": cams, "matid_legend": legend, "visible_pixels": np.concatenate(visible) if visible else np.zeros((0, 3))}


# ------------------------------------------------------------------ UV space
def uv_maps(parts: list[dict], out: Path, texcache: dict | None = None) -> list[dict]:
    """Per base texture (or per material without texture): wireframe, islands, used-texel mask, part IDs, vertex colour."""
    from PIL import Image, ImageDraw
    texcache = {} if texcache is None else texcache
    out.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[int]] = {}
    for i, p in enumerate(parts):
        mt = p["material"]
        key = str(mt["texture"]) if mt.get("texture") else f"material:{mt.get('name')}"
        groups.setdefault(key, []).append(i)
    rows = []
    for key, idxs in groups.items():
        sub = [parts[i] for i in idxs]
        m = _merge(sub)
        if key.startswith("material:"):
            w = h = 512
            stem = "mat_" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in key[9:])
            tex = None
        else:
            tex, full = _tex(key, texcache, cap=MAX_UV)
            w, h = (full if full and max(full) <= MAX_UV else (tex.shape[1], tex.shape[0])) if tex is not None else (512, 512)
            stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in Path(key).stem)
        st = sub[0]["material"].get("st")
        sx, sy, ox, oy = (float(v) for v in (st or (1, 1, 0, 0)))
        uvt = np.c_[m["uv"][:, 0] * sx + ox, m["uv"][:, 1] * sy + oy]
        tiled = bool((uvt.min() < -1e-3) or (uvt.max() > 1 + 1e-3))
        xy = np.c_[(uvt[:, 0] % 1.0 if tiled else uvt[:, 0]) * w, (1 - (uvt[:, 1] % 1.0 if tiled else uvt[:, 1])) * h]
        tid, bary = raster(xy, None, m["tris"], h, w)
        cov = tid >= 0
        isl = islands(m["tris"], len(m["pos"]))
        n_isl = int(isl.max()) + 1 if len(isl) else 0
        icol = _ids_colors(max(n_isl, 1))
        img = np.zeros((h, w, 4), np.uint8)
        img[cov, :3] = (icol[isl[tid[cov]]] * 255).astype(np.uint8)
        img[cov, 3] = 200
        Image.fromarray(img, "RGBA").save(out / f"{stem}__islands.png")
        Image.fromarray((cov * 255).astype(np.uint8), "L").save(out / f"{stem}__mask.png")
        pcol = _ids_colors(len(sub))
        pimg = np.zeros((h, w, 4), np.uint8)
        pimg[cov, :3] = (pcol[m["tpart"][tid[cov]]] * 255).astype(np.uint8)
        pimg[cov, 3] = 255
        Image.fromarray(pimg, "RGBA").save(out / f"{stem}__parts.png")
        wire = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(wire)
        lw = max(1, round(max(w, h) / 1024))
        for a, b, c in m["tris"]:
            dr.line([tuple(xy[a]), tuple(xy[b]), tuple(xy[c]), tuple(xy[a])], fill=(255, 255, 0, 255), width=lw)
        wire.save(out / f"{stem}__wire.png")
        has_vc = any(p.get("colors") is not None for p in sub) and np.ptp(m["col"], axis=0).max() > 1e-3
        if has_vc:
            vc = _interp(m["col"], m["tris"], tid, bary)
            vimg = np.zeros((h, w, 4), np.uint8)
            vimg[..., :3] = (np.clip(vc[..., :3], 0, 1) * 255).astype(np.uint8)
            vimg[..., 3] = cov * 255
            Image.fromarray(vimg, "RGBA").save(out / f"{stem}__vcolor.png")
            if np.ptp(m["col"][:, 3]) > 1e-3:
                Image.fromarray((np.clip(vc[..., 3], 0, 1) * 255 * cov).astype(np.uint8), "L").save(out / f"{stem}__vcolor_a.png")
        base = Image.fromarray((tex * 255).astype(np.uint8), "RGBA").resize((w, h)) if tex is not None \
            else Image.new("RGBA", (w, h), (40, 40, 40, 255))
        prev = Image.alpha_composite(base, wire)
        prev.thumbnail((512, 512))
        prev.save(out / f"{stem}__preview.png")
        # texel density: texels per world unit = sqrt(uv area in texels / surface area)
        t = m["tris"]
        p3 = m["pos"]
        area3 = np.linalg.norm(np.cross(p3[t[:, 1]] - p3[t[:, 0]], p3[t[:, 2]] - p3[t[:, 0]]), axis=1) / 2
        q = xy[t]
        area2 = np.abs((q[:, 1, 0] - q[:, 0, 0]) * (q[:, 2, 1] - q[:, 0, 1]) - (q[:, 2, 0] - q[:, 0, 0]) * (q[:, 1, 1] - q[:, 0, 1])) / 2
        dens = float(np.sqrt(area2.sum() / max(area3.sum(), 1e-12))) if area3.sum() > 0 else None
        rows.append({"texture": None if key.startswith("material:") else Path(key).name, "stem": stem,
                     "size": [w, h], "materials": sorted({p["material"].get("name") for p in sub}),
                     "tiling_offset": [sx, sy, ox, oy], "tiled_or_outside_0_1": tiled,
                     "islands": n_isl, "triangles": int(len(t)), "coverage": round(float(cov.mean()), 4),
                     "texel_density_px_per_unit": round(dens, 2) if dens else None, "vertex_color": bool(has_vc),
                     "files": {k: f"uv/{stem}__{k}.png" for k in ("wire", "islands", "mask", "parts", "preview")}
                     | ({"vcolor": f"uv/{stem}__vcolor.png"} if has_vc else {})})
    return rows


# ------------------------------------------------------------------ palette
def palette(pixels: np.ndarray, n: int = 8) -> list[dict]:
    """Dominant colours of the given RGB pixels (0..1) with their share."""
    from PIL import Image
    if not len(pixels):
        return []
    px = (np.clip(pixels, 0, 1) * 255).astype(np.uint8)
    if len(px) > 200_000:
        px = px[np.linspace(0, len(px) - 1, 200_000).astype(int)]
    im = Image.fromarray(px.reshape(1, -1, 3), "RGB").quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = np.array(im.getpalette()[: 3 * n]).reshape(-1, 3)
    counts = np.bincount(np.asarray(im).ravel(), minlength=n)
    order = np.argsort(-counts)
    total = counts.sum()
    return [{"hex": "#%02x%02x%02x" % tuple(pal[i]), "share": round(float(counts[i] / total), 4)}
            for i in order if counts[i] / total >= 0.01]


def palette_png(pal: list[dict], dest: Path, w: int = 512, h: int = 64) -> None:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    x = 0
    for c in pal:
        cw = max(1, round(w * c["share"] / max(sum(p["share"] for p in pal), 1e-9)))
        dr.rectangle([x, 0, x + cw, h], fill=c["hex"])
        x += cw
    im.save(dest)


def material_colours(materials: list[dict]) -> list[dict]:
    """Every colour property of every material (base, shading ramp, rim, emission…) with the layer it belongs to."""
    out = []
    for m in materials:
        layer_of = {p["name"]: la["id"] for la in m["layers"] for p in la["params"]}
        for name, c in (m["record"].get("colors") or {}).items():
            out.append({"material": m["name"], "property": name, "layer": layer_of.get(name, "unknown"),
                        "rgba": [round(float(v), 4) for v in c], "hex": _hex(c)})
    return out


# ------------------------------------------------------------------ reskin plan for the object
LEVELS = [
    (1, "recolor", "Đổi màu: palette, màu material (base/ramp/rim/emission), hue shift texture trong mask"),
    (2, "retexture", "Vẽ lại texture theo đúng UV layout (giữ kích thước texture, vị trí island)"),
    (3, "material", "Đổi chất liệu: bật/tắt lớp, chỉnh tham số shader cùng họ"),
    (4, "style", "Đổi phong cách: sinh ảnh từ views (albedo/normal/depth) rồi chiếu ngược lên UV"),
    (5, "geometry", "Thay hình khối/mesh: phải giữ pivot, bounds, kích thước tương đối, collider"),
]


def object_plan(doc: dict, uv_rows: list[dict], shared: dict[str, list[str]], bounds: dict) -> dict:
    mats = doc["materials"]
    has_tex = any(r["texture"] for r in uv_rows)
    toon = any((m["record"]["shader"].get("name") or "").startswith("Toony") for m in mats)
    levels = []
    for lv, key, desc in LEVELS:
        ok, notes = True, []
        if key == "retexture" and not has_tex:
            ok, notes = False, ["không có base texture: chỉ đổi màu material"]
        if key in ("retexture", "style"):
            notes += [f"texture {t} dùng chung với {len(o)} vật thể khác: vẽ lại sẽ đổi cả chúng"
                      for t, o in shared.items() if o]
            if any(r["tiled_or_outside_0_1"] for r in uv_rows):
                notes.append("UV lặp (tiling) hoặc ra ngoài 0..1: texture là pattern lặp, không phải bản trải riêng")
        if key == "material" and toon:
            notes.append("shader Toony Colors Pro 2: chỉ có Properties, cần uber-shader viết lại (xem HANDOFF)")
        if key == "geometry":
            notes.append("collider/rigidbody sẽ được ghi ở giai đoạn 2; hiện giữ pivot + bounds bên dưới")
        levels.append({"level": lv, "id": key, "feasible": ok, "what": desc, "notes": notes})
    return {
        "levels": levels,
        "may_change": ["màu material và ramp", "nội dung texture trong vùng mask", "tham số lớp material",
                       "lớp bật/tắt (trong cùng họ shader)"],
        "must_keep": ["UV layout và kích thước texture (nếu chỉ retexture)", "tên property shader",
                      "pivot / gốc toạ độ, bounds, hướng", "GUID / tên file khi thay vào project (hoặc remap chính xác)",
                      "số material slot và thứ tự submesh"],
        "bounds_unity": bounds,
    }
