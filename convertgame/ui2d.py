"""2D + UI layer: sprites (rect, pivot, PPU, 9-slice), layered SpriteRenderer objects and uGUI screens for reskin.

layerpack/2d/
  sprites.json               every Sprite: texture, rect, pivot, pixels-per-unit, 9-slice border, import settings,
                             who uses it; sprites/<name>.png is the sprite cut out of its texture/atlas
  layered/<Name>/layers.json SpriteRenderer objects (prefab or scene root): one entry per renderer in draw order
                             (sorting layer, order), 2D transform, tint, flip, draw mode; composite.png
layerpack/ui/<Name>/
  ui.json                    uGUI tree: RectTransform (anchors, pivot, size, position), Image (sprite, simple/sliced/
                             tiled/filled, colour), Text/TextMeshPro (text, font, size, colour), Button colour states,
                             Canvas/CanvasScaler; layout.png = approximate preview from the anchors (not a game render)

Values are copied from the YAML; the preview rectangles are labelled as computed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

IMAGE_TYPES = {0: "simple", 1: "sliced", 2: "tiled", 3: "filled"}
FILL_METHODS = {0: "horizontal", 1: "vertical", 2: "radial90", 3: "radial180", 4: "radial360"}
TRANSITIONS = {0: "none", 1: "color_tint", 2: "sprite_swap", 3: "animation"}
SCALE_MODES = {0: "constant_pixel_size", 1: "scale_with_screen_size", 2: "constant_physical_size"}
RENDER_MODES = {0: "screen_space_overlay", 1: "screen_space_camera", 2: "world_space"}
SKIP_PREFIX = ("DebugUI",)  # Unity's render-pipeline debug UI shipped with URP, not game art


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() and abs(f) < 1e9 else round(f, 5)


def _v(d, keys="xy"):
    d = d or {}
    return [_num(d.get(k, 0)) for k in keys]


def _rgba(c):
    c = c or {}
    return [round(float(c.get(k, 1 if k == "a" else 0)), 4) for k in "rgba"]


def _hex(c) -> str:
    return "#" + "".join(f"{int(round(max(0, min(1, float(v))) * 255)):02x}" for v in c[:3])


# ------------------------------------------------------------------ sprites
def _guid_stems(project: Path, exts: tuple[str, ...]) -> dict[str, str]:
    from .models import _guid
    out = {}
    for ext in exts:
        for meta in (project / "Assets").rglob(f"*{ext}.meta"):
            g = _guid(meta)
            if g:
                out[g] = meta.with_suffix("").stem
    return out


def sprite_record(asset: Path) -> dict:
    text = asset.read_text(encoding="utf-8", errors="replace")
    rect = re.search(r"m_Rect:\n(?: +serializedVersion: \d+\n)? +x: ([-\d.e]+)\n +y: ([-\d.e]+)\n +width: ([-\d.e]+)\n"
                     r" +height: ([-\d.e]+)", text)
    border = re.search(r"m_Border: \{x: ([-\d.e]+), y: ([-\d.e]+), z: ([-\d.e]+), w: ([-\d.e]+)\}", text)
    pivot = re.search(r"m_Pivot: \{x: ([-\d.e]+), y: ([-\d.e]+)\}", text)
    ppu = re.search(r"m_PixelsToUnits: *([-\d.e]+)", text)
    tex = re.search(r"texture: *\{[^}]*guid: *([0-9a-f]{32})", text)
    atlas = re.search(r"m_SpriteAtlas: *\{[^}]*guid: *([0-9a-f]{32})", text)
    b = [_num(x) for x in border.groups()] if border else [0, 0, 0, 0]
    return {"rect": [_num(x) for x in rect.groups()] if rect else None,
            "pivot": [_num(x) for x in pivot.groups()] if pivot else [0.5, 0.5],
            "pixels_per_unit": _num(ppu.group(1)) if ppu else 100,
            # Unity Vector4 border = (left, bottom, right, top) in sprite pixels
            "border_lbrt": b, "nine_slice": any(float(x) > 0 for x in b),
            "texture_guid": tex.group(1) if tex else None, "atlas_guid": atlas.group(1) if atlas else None,
            "polygon": "m_IsPolygon: 1" in text}


def build_sprites(project: Path, idx: dict, root: Path, cache: dict) -> dict[str, dict]:
    """2d/sprites/*.png + the sprite records, keyed by sprite GUID."""
    from . import constraints, models
    from .layerpack import _safe
    out_dir = root / "2d" / "sprites"
    sprites = models.sprite_index(project)
    recs, used_names, imports = {}, set(), {}
    for g, asset in sorted(sprites.items(), key=lambda kv: str(kv[1])):
        rec = sprite_record(asset)
        name = _safe(asset.stem)
        if name in used_names:
            name = f"{name}_{g[:6]}"
        used_names.add(name)
        tex = idx["tex"].get(rec["texture_guid"] or "")
        rec.update(name=asset.stem, guid=g, source=asset.relative_to(project).as_posix(), file=None,
                   texture=tex.name if tex else None, used_by=[])
        if tex:
            if tex not in imports:
                try:
                    imports[tex] = constraints.texture_import(tex)
                except Exception:  # noqa: BLE001 - import settings are extra
                    imports[tex] = None
            ti = imports[tex] or {}
            rec["texture_import"] = {k: ti.get(k) for k in ("size", "build_format", "max_size", "filter", "wrap_u",
                                                             "mipmaps", "srgb", "alpha_is_transparency") if k in ti}
            cut = models.crop_sprite(asset, idx["tex"], cache)
            if cut:
                out_dir.mkdir(parents=True, exist_ok=True)
                cut["img"].save(out_dir / f"{name}.png")
                rec["file"] = f"2d/sprites/{name}.png"
                rec["size_px"] = list(cut["img"].size)
                if tex not in cache.setdefault("_shared", {}):
                    cache["_shared"][tex] = []
                cache["_shared"][tex].append(asset.stem)
        recs[g] = rec
    for rec in recs.values():  # sprites cut from the same texture (atlas) change together when the texture is repainted
        tex = idx["tex"].get(rec["texture_guid"] or "")
        rec["same_texture"] = [n for n in cache.get("_shared", {}).get(tex, []) if n != rec["name"]] if tex else []
    return recs


# ------------------------------------------------------------------ scene/prefab trees
def _tree(objs: list) -> dict:
    by_id = {fid: (t, b) for t, fid, b in objs}
    names = {fid: str(b.get("m_Name")) for t, fid, b in objs if t == "GameObject"}
    active = {fid: bool(b.get("m_IsActive", 1)) for t, fid, b in objs if t == "GameObject"}
    tr_of_go, go_of_tr, comps = {}, {}, {}
    for t, fid, b in objs:
        go = (b.get("m_GameObject") or {}).get("fileID")
        if t in ("Transform", "RectTransform"):
            tr_of_go[go], go_of_tr[fid] = fid, go
        elif go:
            comps.setdefault(go, []).append((t, fid, b))
    return {"by_id": by_id, "names": names, "active": active, "tr_of_go": tr_of_go, "go_of_tr": go_of_tr, "comps": comps}


def _root_of(tree: dict, go) -> int:
    tid, seen, last = tree["tr_of_go"].get(go), set(), go
    while tid and tid in tree["by_id"] and tid not in seen:
        seen.add(tid)
        last = tree["go_of_tr"].get(tid, last)
        tid = (tree["by_id"][tid][1].get("m_Father") or {}).get("fileID")
    return last


def _path(tree: dict, go) -> str:
    out, tid, seen = [], tree["tr_of_go"].get(go), set()
    while tid and tid in tree["by_id"] and tid not in seen:
        seen.add(tid)
        out.append(tree["names"].get(tree["go_of_tr"].get(tid)) or "?")
        tid = (tree["by_id"][tid][1].get("m_Father") or {}).get("fileID")
    return "/".join(reversed(out))


def _active_in_hierarchy(tree: dict, go) -> bool:
    tid, seen = tree["tr_of_go"].get(go), set()
    while tid and tid in tree["by_id"] and tid not in seen:
        seen.add(tid)
        if not tree["active"].get(tree["go_of_tr"].get(tid), True):
            return False
        tid = (tree["by_id"][tid][1].get("m_Father") or {}).get("fileID")
    return True


# ------------------------------------------------------------------ layered SpriteRenderer objects
def sprite_layers(tree: dict, root_go, sprites: dict, layer_order: dict) -> list[dict]:
    from .models import _g, _trs
    out = []
    for go, cs in tree["comps"].items():
        if _root_of(tree, go) != root_go:
            continue
        for t, fid, b in cs:
            if t != "SpriteRenderer":
                continue
            g = _g((b.get("m_Sprite") or {}).get("guid"))
            sp = sprites.get(g or "")
            world, tid, seen = np.eye(4), tree["tr_of_go"].get(go), set()
            while tid and tid in tree["by_id"] and tid not in seen:
                seen.add(tid)
                tb = tree["by_id"][tid][1]
                world = _trs(tb) @ world
                tid = (tb.get("m_Father") or {}).get("fileID")
            ang = float(np.degrees(np.arctan2(world[1, 0], world[0, 0])))
            sx, sy = float(np.hypot(world[0, 0], world[1, 0])), float(np.hypot(world[0, 1], world[1, 1]))
            tint = _rgba(b.get("m_Color"))
            sl = b.get("m_SortingLayerID", 0)
            out.append({"name": tree["names"].get(go), "path": _path(tree, go),
                        "enabled": bool(b.get("m_Enabled", 1)), "active_in_hierarchy": _active_in_hierarchy(tree, go),
                        "sprite": sp["name"] if sp else None, "sprite_file": sp.get("file") if sp else None,
                        "sprite_guid": g, "sorting_layer_id": sl, "sorting_layer_index": layer_order.get(sl, 0),
                        "sorting_order": b.get("m_SortingOrder", 0),
                        "position": [round(float(v), 5) for v in world[:3, 3]], "rotation_z": round(ang, 3),
                        "scale": [round(sx, 5), round(sy, 5)], "tint": tint, "tint_hex": _hex(tint),
                        "flip": [bool(b.get("m_FlipX", 0)), bool(b.get("m_FlipY", 0))],
                        "draw_mode": {0: "simple", 1: "sliced", 2: "tiled"}.get(b.get("m_DrawMode", 0), b.get("m_DrawMode")),
                        "size": _v(b.get("m_Size")) if b.get("m_DrawMode") else None,
                        "mask_interaction": b.get("m_MaskInteraction", 0)})
            if sp:
                sp["used_by"].append(out[-1]["path"])
    out.sort(key=lambda r: (r["sorting_layer_index"], r["sorting_order"], -r["position"][2]))
    for i, r in enumerate(out):
        r["draw_index"] = i
    return out


def composite(layers: list[dict], root: Path, size: int = 512):
    """Approximate composite of the layers (same rules as models.render_2d) for a quick visual check."""
    from PIL import Image
    items = []
    for r in layers:
        if not (r["enabled"] and r["active_in_hierarchy"] and r["sprite_file"]):
            continue
        img = Image.open(root / r["sprite_file"]).convert("RGBA")
        items.append((r, img))
    if not items:
        return None
    rects = []
    for r, img in items:
        sp = r["_sprite"]
        ppu = float(sp["pixels_per_unit"] or 100)
        w = (r["size"][0] if r["size"] else img.width / ppu) * r["scale"][0]
        h = (r["size"][1] if r["size"] else img.height / ppu) * r["scale"][1]
        cx, cy = r["position"][0], r["position"][1]
        px, py = sp["pivot"]
        rects.append((cx - px * w, cy - py * h, w, h))
    xs = [x for x, _, w, _ in rects] + [x + w for x, _, w, _ in rects]
    ys = [y for _, y, _, h in rects] + [y + h for _, y, _, h in rects]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
    k = size / span
    W, H = max(int((max(xs) - min(xs)) * k), 1), max(int((max(ys) - min(ys)) * k), 1)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for (r, img), (x, y, w, h) in zip(items, rects):
        pw, ph = max(int(w * k), 1), max(int(h * k), 1)
        layer = img.resize((pw, ph), Image.BILINEAR)
        if r["flip"][0]:
            layer = layer.transpose(Image.FLIP_LEFT_RIGHT)
        if r["flip"][1]:
            layer = layer.transpose(Image.FLIP_TOP_BOTTOM)
        if r["tint"] != [1.0, 1.0, 1.0, 1.0]:
            a = np.asarray(layer, np.float32) * np.array(r["tint"], np.float32)
            layer = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA")
        if abs(r["rotation_z"]) > 0.01:
            layer = layer.rotate(r["rotation_z"], expand=True, resample=Image.BILINEAR)
        ox = int((x + w / 2 - min(xs)) * k - layer.width / 2)
        oy = int((max(ys) - (y + h / 2)) * k - layer.height / 2)
        tmp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        tmp.paste(layer, (ox, oy))
        canvas = Image.alpha_composite(canvas, tmp)
    return canvas


# ------------------------------------------------------------------ uGUI
def _ui_component(t: str, b: dict, sprites: dict, fonts: dict, scripts: dict) -> dict | None:
    from .models import _g
    if t == "Canvas":
        return {"kind": "Canvas", "render_mode": RENDER_MODES.get(b.get("m_RenderMode"), b.get("m_RenderMode")),
                "sorting_order": b.get("m_SortingOrder", 0), "override_sorting": bool(b.get("m_OverrideSorting", 0)),
                "pixel_perfect": bool(b.get("m_PixelPerfect", 0))}
    if t != "MonoBehaviour":
        return None
    if "m_ReferenceResolution" in b:
        return {"kind": "CanvasScaler", "scale_mode": SCALE_MODES.get(b.get("m_UiScaleMode"), b.get("m_UiScaleMode")),
                "reference_resolution": _v(b.get("m_ReferenceResolution")),
                "match_width_or_height": _num(b.get("m_MatchWidthOrHeight", 0)),
                "reference_ppu": _num(b.get("m_ReferencePixelsPerUnit", 100))}
    if "m_Sprite" in b and "m_Type" in b:
        g = _g((b.get("m_Sprite") or {}).get("guid"))
        sp = sprites.get(g or "")
        c = _rgba(b.get("m_Color"))
        return {"kind": "Image", "sprite": sp["name"] if sp else (f"builtin:{(b.get('m_Sprite') or {}).get('fileID')}"
                                                                if g and g.startswith("0000000000000000") else None),
                "sprite_file": sp.get("file") if sp else None, "sprite_guid": g,
                "type": IMAGE_TYPES.get(b.get("m_Type"), b.get("m_Type")), "color": c, "hex": _hex(c),
                "fill_method": FILL_METHODS.get(b.get("m_FillMethod"), b.get("m_FillMethod")),
                "fill_amount": _num(b.get("m_FillAmount", 1)), "fill_origin": b.get("m_FillOrigin", 0),
                "fill_center": bool(b.get("m_FillCenter", 1)), "preserve_aspect": bool(b.get("m_PreserveAspect", 0)),
                "ppu_multiplier": _num(b.get("m_PixelsPerUnitMultiplier", 1)),
                "raycast_target": bool(b.get("m_RaycastTarget", 1)), "material": _g((b.get("m_Material") or {}).get("guid"))}
    if "m_UVRect" in b:
        c = _rgba(b.get("m_Color"))
        return {"kind": "RawImage", "texture_guid": _g((b.get("m_Texture") or {}).get("guid")),
                "uv_rect": _v(b.get("m_UVRect"), ("x", "y", "width", "height")), "color": c, "hex": _hex(c)}
    if "m_FontData" in b:
        fd = b.get("m_FontData") or {}
        c = _rgba(b.get("m_Color"))
        return {"kind": "Text", "text": str(b.get("m_Text", "")), "font": fonts.get(_g((fd.get("m_Font") or {}).get("guid")) or ""),
                "font_size": fd.get("m_FontSize"), "style": fd.get("m_FontStyle"), "alignment": fd.get("m_Alignment"),
                "best_fit": bool(fd.get("m_BestFit", 0)), "color": c, "hex": _hex(c)}
    if "m_text" in b and "m_fontAsset" in b:
        c = _rgba(b.get("m_fontColor"))
        return {"kind": "TextMeshPro", "text": str(b.get("m_text", "")),
                "font": fonts.get(_g((b.get("m_fontAsset") or {}).get("guid")) or ""),
                "font_material": _g((b.get("m_sharedMaterial") or {}).get("guid")),
                "font_size": _num(b.get("m_fontSize")), "auto_size": bool(b.get("m_enableAutoSizing", 0)),
                "font_size_min_max": [_num(b.get("m_fontSizeMin")), _num(b.get("m_fontSizeMax"))],
                "style": b.get("m_fontStyle"), "h_align": b.get("m_HorizontalAlignment"),
                "v_align": b.get("m_VerticalAlignment"), "color": c, "hex": _hex(c),
                "gradient": bool(b.get("m_enableVertexGradient", 0)),
                "outline_width": _num(b.get("m_outlineWidth", 0)), "outline_color": _rgba(b.get("m_outlineColor"))}
    if "m_Transition" in b:
        cols = b.get("m_Colors") or {}
        st = b.get("m_SpriteState") or {}
        return {"kind": "Selectable", "script": scripts.get(_g((b.get("m_Script") or {}).get("guid")) or ""),
                "transition": TRANSITIONS.get(b.get("m_Transition"), b.get("m_Transition")),
                "colors": {k[2:].replace("Color", "").lower(): _rgba(cols.get(k)) for k in
                           ("m_NormalColor", "m_HighlightedColor", "m_PressedColor", "m_SelectedColor", "m_DisabledColor")
                           if k in cols},
                "sprite_state": {k[2:].replace("Sprite", "").lower(): sprites.get(_g((v or {}).get("guid")) or "", {}).get("name")
                                 for k, v in st.items() if isinstance(v, dict) and v.get("guid")},
                "interactable": bool(b.get("m_Interactable", 1))}
    sname = scripts.get(_g((b.get("m_Script") or {}).get("guid")) or "")
    return {"kind": "Script", "script": sname} if sname else None


def ui_tree(tree: dict, root_go, sprites: dict, fonts: dict, scripts: dict) -> list[dict]:
    """Flattened uGUI hierarchy in draw order (parents before children, children in m_Children order)."""
    els = []

    def visit(tid, parent, depth):
        t, b = tree["by_id"].get(tid, (None, None))
        if t != "RectTransform":
            return
        go = tree["go_of_tr"].get(tid)
        comps = []
        for ct, cfid, cb in tree["comps"].get(go, []):
            c = _ui_component(ct, cb, sprites, fonts, scripts)
            if c:
                comps.append(c)
                if c.get("kind") == "Image" and c.get("sprite_guid") in sprites:
                    sprites[c["sprite_guid"]]["used_by"].append(_path(tree, go))
        e = {"id": len(els), "parent": parent, "depth": depth, "name": tree["names"].get(go), "path": _path(tree, go),
             "active": tree["active"].get(go, True),
             "rect": {"anchor_min": _v(b.get("m_AnchorMin")), "anchor_max": _v(b.get("m_AnchorMax")),
                      "anchored_position": _v(b.get("m_AnchoredPosition")), "size_delta": _v(b.get("m_SizeDelta")),
                      "pivot": _v(b.get("m_Pivot")), "scale": _v(b.get("m_LocalScale"), "xyz"),
                      "rotation": _v(b.get("m_LocalRotation"), "xyzw")},
             "components": comps}
        els.append(e)
        me = e["id"]
        for ch in b.get("m_Children") or []:
            visit((ch or {}).get("fileID"), me, depth + 1)

    visit(tree["tr_of_go"].get(root_go), None, 0)
    return els


def layout(els: list[dict], size: list[float] | None) -> list[float]:
    """Computed rect [x, y, w, h] (y down, canvas px) per element from anchors; ignores rotation and layout groups."""
    root_size = size or (els[0]["rect"]["size_delta"] if els else [1080, 1920])
    if not root_size or min(root_size) <= 0:
        root_size = [1080, 1920]
    rects: dict[int, tuple] = {}
    for e in els:
        r = e["rect"]
        if e["parent"] is None:
            rects[e["id"]] = (0.0, 0.0, float(root_size[0]), float(root_size[1]))
        else:
            px, py, pw, ph = rects[e["parent"]]
            amin, amax = r["anchor_min"], r["anchor_max"]
            ax0, ax1 = px + amin[0] * pw, px + amax[0] * pw
            ay0, ay1 = py + amin[1] * ph, py + amax[1] * ph  # y up inside parent
            w, h = (ax1 - ax0) + r["size_delta"][0], (ay1 - ay0) + r["size_delta"][1]
            cx = ax0 + (ax1 - ax0) * r["pivot"][0] + r["anchored_position"][0]
            cy = ay0 + (ay1 - ay0) * r["pivot"][1] + r["anchored_position"][1]
            sx, sy = (r["scale"][0] or 1), (r["scale"][1] or 1)
            w, h = w * sx, h * sy
            rects[e["id"]] = (cx - r["pivot"][0] * w, cy - r["pivot"][1] * h, w, h)
        x, y, w, h = rects[e["id"]]
        e["computed_rect"] = [round(x, 2), round(root_size[1] - y - h, 2), round(w, 2), round(h, 2)]
    return [float(root_size[0]), float(root_size[1])]


def _nine(img, w: int, h: int, border, scale: float = 1.0):
    """9-slice draw of a sprite into w×h: corners keep border×scale px, edges/centre stretch."""
    from PIL import Image
    L, B, R, T = (int(round(float(v))) for v in border)
    iw, ih = img.size
    L, R = min(L, iw // 2), min(R, iw // 2)
    T, B = min(T, ih // 2), min(B, ih // 2)
    L2, R2 = min(int(L * scale), w // 2), min(int(R * scale), w // 2)
    T2, B2 = min(int(T * scale), h // 2), min(int(B * scale), h // 2)
    out = Image.new("RGBA", (max(w, 1), max(h, 1)), (0, 0, 0, 0))
    xs = [(0, L, 0, L2), (L, iw - R, L2, w - R2), (iw - R, iw, w - R2, w)]
    ys = [(0, T, 0, T2), (T, ih - B, T2, h - B2), (ih - B, ih, h - B2, h)]
    for sx0, sx1, dx0, dx1 in xs:
        for sy0, sy1, dy0, dy1 in ys:
            if sx1 > sx0 and sy1 > sy0 and dx1 > dx0 and dy1 > dy0:
                out.paste(img.crop((sx0, sy0, sx1, sy1)).resize((dx1 - dx0, dy1 - dy0), Image.BILINEAR), (dx0, dy0))
    return out


def render_layout(els: list[dict], canvas_size: list[float], root: Path, sprites_by_file: dict, max_side: int = 768):
    from PIL import Image, ImageDraw, ImageFont
    k = max_side / max(canvas_size)
    W, H = max(int(canvas_size[0] * k), 1), max(int(canvas_size[1] * k), 1)
    canvas = Image.new("RGBA", (W, H), (32, 32, 36, 255))
    hidden = set()
    for e in els:
        if not e["active"] or (e["parent"] in hidden):
            hidden.add(e["id"])
            continue
        x, y, w, h = (v * k for v in e["computed_rect"])
        if w < 1 or h < 1 or w > 4 * W or h > 4 * H:
            continue
        for c in e["components"]:
            if c["kind"] == "Image" and c.get("sprite_file"):
                img = Image.open(root / c["sprite_file"]).convert("RGBA")
                sp = sprites_by_file.get(c["sprite_file"]) or {}
                if c["type"] in ("sliced", "tiled") and sp.get("nine_slice"):
                    layer = _nine(img, int(w), int(h), sp["border_lbrt"], k / float(c.get("ppu_multiplier") or 1))
                elif c.get("preserve_aspect"):
                    s = min(w / img.width, h / img.height)
                    layer = img.resize((max(int(img.width * s), 1), max(int(img.height * s), 1)), Image.BILINEAR)
                else:
                    layer = img.resize((int(w), int(h)), Image.BILINEAR)
                if c["type"] == "filled" and c.get("fill_amount", 1) < 1 and c.get("fill_method") in ("horizontal", "vertical"):
                    a = np.asarray(layer).copy()
                    if c["fill_method"] == "horizontal":
                        a[:, int(a.shape[1] * c["fill_amount"]):, 3] = 0
                    else:
                        a[: int(a.shape[0] * (1 - c["fill_amount"])), :, 3] = 0
                    layer = Image.fromarray(a, "RGBA")
                if c["color"] != [1.0, 1.0, 1.0, 1.0]:
                    a = np.asarray(layer, np.float32) * np.array(c["color"], np.float32)
                    layer = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA")
                ox, oy = int(x + (w - layer.width) / 2), int(y + (h - layer.height) / 2)
                tmp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
                tmp.paste(layer, (ox, oy))
                canvas = Image.alpha_composite(canvas, tmp)
            elif c["kind"] in ("Text", "TextMeshPro") and c.get("text"):
                dr = ImageDraw.Draw(canvas)
                fs = max(int(float(c.get("font_size") or 24) * k), 6)
                try:
                    font = ImageFont.load_default(size=fs)
                except TypeError:
                    font = ImageFont.load_default()
                txt = re.sub(r"<[^>]+>", "", c["text"]).replace("\u0003", "")[:60]
                col = tuple(int(max(0, min(1, v)) * 255) for v in c["color"])
                dr.text((x + w / 2, y + h / 2), txt, fill=col, font=font, anchor="mm")
    return canvas


# ------------------------------------------------------------------ build
def build_2d_ui(project: Path, root: Path, idx: dict, scripts: dict, log=print) -> dict:
    """Write layerpack/2d/ and layerpack/ui/. Returns counts + index rows."""
    from . import models
    from .layerpack import _safe
    from .physics import load_cached
    cache: dict = {}
    sprites = build_sprites(project, idx, root, cache)
    fonts = _guid_stems(project, (".asset", ".ttf", ".otf"))
    layer_order = models._sorting_layers(project)
    by_file = {s["file"]: s for s in sprites.values() if s.get("file")}
    layered, uis = [], []
    files = sorted((project / "Assets").rglob("*.prefab")) + sorted((project / "Assets").rglob("*.unity"))
    for f in files:
        if f.stem.startswith(SKIP_PREFIX):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        has_sr, has_ui = "\nSpriteRenderer:" in text, "\nRectTransform:" in text
        if not (has_sr or has_ui):
            continue
        try:
            tree = _tree(load_cached(f))
        except Exception as e:  # noqa: BLE001
            log(f"      2d/ui {f.stem}: lỗi {e}")
            continue
        is_scene = f.suffix == ".unity"
        roots = {_root_of(tree, go) for go in tree["names"]}
        for rg in sorted(roots, key=lambda g: str(tree["names"].get(g))):
            rname = tree["names"].get(rg) or str(rg)
            name = _safe(f"{f.stem}__{rname}" if is_scene else f.stem)
            if has_sr:
                lay = sprite_layers(tree, rg, sprites, layer_order)
                if lay:
                    out = root / "2d" / "layered" / name
                    out.mkdir(parents=True, exist_ok=True)
                    for r in lay:
                        r["_sprite"] = sprites.get(r["sprite_guid"] or "") or {"pixels_per_unit": 100, "pivot": [0.5, 0.5]}
                    try:
                        img = composite(lay, root)
                        if img:
                            img.save(out / "composite.png")
                    except Exception as e:  # noqa: BLE001
                        log(f"      2d {name}: composite lỗi {e}")
                    for r in lay:
                        r.pop("_sprite", None)
                    doc = {"schema": 1, "name": name, "source": f.relative_to(project).as_posix(), "root": rname,
                           "layers": lay, "files": {"composite": "composite.png", "sprites": "../../sprites/"},
                           "notes": ["position/scale/rotation_z là toạ độ thế giới tính từ gốc đối tượng (đơn vị Unity).",
                                     "Thứ tự vẽ: sorting layer → order in layer → z (xa vẽ trước); draw_index là thứ tự đó.",
                                     "Vẽ lại sprite phải giữ kích thước px + pivot (xem 2d/sprites.json), nếu không vị trí lệch."]}
                    (out / "layers.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
                    layered.append({"name": name, "source": doc["source"], "layers": len(lay),
                                    "file": f"2d/layered/{name}/layers.json"})
            if has_ui and tree["by_id"].get(tree["tr_of_go"].get(rg), (None,))[0] == "RectTransform":
                els = ui_tree(tree, rg, sprites, fonts, scripts)
                if not any(c["kind"] in ("Image", "Text", "TextMeshPro", "RawImage") for e in els for c in e["components"]):
                    continue
                scaler = next((c for e in els for c in e["components"] if c["kind"] == "CanvasScaler"), None)
                size = layout(els, scaler["reference_resolution"] if scaler and min(scaler["reference_resolution"]) > 0 else None)
                out = root / "ui" / name
                out.mkdir(parents=True, exist_ok=True)
                try:
                    render_layout(els, size, root, by_file).save(out / "layout.png")
                except Exception as e:  # noqa: BLE001
                    log(f"      ui {name}: layout lỗi {e}")
                colours = [{"element": e["path"], "kind": c["kind"], "rgba": c["color"], "hex": c["hex"]}
                           for e in els for c in e["components"] if c.get("hex")]
                texts = [{"element": e["path"], "text": c["text"], "font": c.get("font"), "size": c.get("font_size")}
                         for e in els for c in e["components"] if c["kind"] in ("Text", "TextMeshPro")]
                doc = {"schema": 1, "name": name, "source": f.relative_to(project).as_posix(), "root": rname,
                       "canvas_size": size, "elements": els, "colours": colours, "texts": texts,
                       "sprites_used": sorted({c["sprite"] for e in els for c in e["components"]
                                               if c["kind"] == "Image" and c.get("sprite")}),
                       "files": {"layout": "layout.png", "sprites": "../../2d/sprites/"},
                       "reskin": {"may_change": ["sprite của Image (giữ kích thước px; sliced giữ border 9-slice)",
                                                 "màu Image/Text, trạng thái màu Button, font (giữ cỡ chữ vừa khung)"],
                                  "must_keep": ["cây phần tử, anchor/pivot/size (bố cục và vùng bấm)",
                                                "text có ký tự thay thế (số, giá) do code điền: chỉ đổi style"]},
                       "notes": ["computed_rect = [x, y, w, h] px trên canvas (y xuống), tính từ anchor để xem trước; "
                                 "giá trị gốc là rect.*. Không tính Layout Group/Content Size Fitter và xoay.",
                                 "layout.png là ảnh xem trước gần đúng, không phải ảnh chụp game."]}
                (out / "ui.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
                uis.append({"name": name, "source": doc["source"], "elements": len(els),
                            "images": sum(1 for e in els for c in e["components"] if c["kind"] == "Image"),
                            "texts": len(texts), "file": f"ui/{name}/ui.json"})
    sd = root / "2d"
    sd.mkdir(exist_ok=True)
    (sd / "sprites.json").write_text(json.dumps(
        {"schema": 1, "sprites": sorted(sprites.values(), key=lambda s: s["name"]),
         "notes": ["border_lbrt = (trái, dưới, phải, trên) px của 9-slice; rect = (x, y, w, h) trong texture, y tính từ dưới.",
                   "same_texture: các sprite cắt từ cùng texture/atlas: vẽ lại texture đổi tất cả cùng lúc."]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"      2d/ui: {len(sprites)} sprite, {len(layered)} đối tượng 2D nhiều lớp, {len(uis)} màn hình/khối UI")
    return {"sprites": len(sprites), "layered": layered, "ui": uis}

