"""VFX layer: every Unity ParticleSystem of a ripped project as editable data + textures for reskin.

Per effect (a prefab, or one root object of a scene) the pack gets vfx/<Name>/:
  vfx.json        systems (hierarchy path, local transform, every enabled module's values as in the YAML, the
                  renderer + material), colours[] (every colour/gradient key with a JSON path, for recolouring
                  fire → ice), textures[] and flipbook layout, reskin rules (what may change, what must stay)
  gradients/*.png each colour gradient sampled left→right (life time 0 → 1), RGBA
  textures/*.png  particle textures (+ frames/ when the material uses a texture-sheet flipbook)
  swatches.png    all colours and gradients of the effect on one image

Values are copied from the YAML (MinMaxCurve / MinMaxGradient decoded to modes + keys), nothing is simulated.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np

SHAPES = {0: "sphere", 1: "sphere_shell", 2: "hemisphere", 3: "hemisphere_shell", 4: "cone", 5: "box", 6: "mesh",
          7: "cone_shell", 8: "cone_volume", 9: "cone_volume_shell", 10: "circle", 11: "circle_edge",
          12: "single_sided_edge", 13: "mesh_renderer", 14: "skinned_mesh_renderer", 15: "box_shell", 16: "box_edge",
          17: "donut", 18: "rectangle", 19: "sprite", 20: "sprite_renderer"}
RENDER_MODES = {0: "billboard", 1: "stretched_billboard", 2: "horizontal_billboard", 3: "vertical_billboard",
                4: "mesh", 5: "none"}
SIM_SPACE = {0: "local", 1: "world", 2: "custom"}
CURVE_MODES = {0: "constant", 1: "curve", 2: "random_between_curves", 3: "random_between_constants"}
GRAD_MODES = {0: "color", 1: "gradient", 2: "random_between_colors", 3: "random_between_gradients", 4: "random_color"}
# module → fields worth keeping (besides `enabled`); MinMaxCurve/Gradient dicts are decoded automatically
MODULES = {
    "InitialModule": ("startLifetime", "startSpeed", "startColor", "startSize", "startSizeY", "startSizeZ",
                      "startRotation", "startRotationX", "startRotationY", "gravityModifier", "maxNumParticles",
                      "size3D", "rotation3D", "randomizeRotationDirection"),
    "ShapeModule": ("type", "angle", "length", "radius", "radiusThickness", "arc", "donutRadius", "boxThickness",
                    "m_Position", "m_Rotation", "m_Scale", "randomDirectionAmount", "sphericalDirectionAmount",
                    "alignToDirection", "m_Mesh", "m_Sprite", "placementMode"),
    "EmissionModule": ("rateOverTime", "rateOverDistance", "m_Bursts"),
    "SizeModule": ("curve", "y", "z", "separateAxes"),
    "RotationModule": ("curve", "x", "y", "separateAxes"),
    "ColorModule": ("gradient",),
    "UVModule": ("mode", "timeMode", "tilesX", "tilesY", "animationType", "rowMode", "rowIndex", "cycles",
                 "frameOverTime", "startFrame", "fps", "uvChannelMask", "flipU", "flipV"),
    "VelocityModule": ("x", "y", "z", "orbitalX", "orbitalY", "orbitalZ", "radial", "speedModifier", "inWorldSpace"),
    "LimitVelocity": (), "ClampVelocityModule": ("magnitude", "dampen", "drag", "separateAxis", "inWorldSpace"),
    "ForceModule": ("x", "y", "z", "inWorldSpace", "randomizePerFrame"),
    "NoiseModule": ("strength", "frequency", "damping", "octaves", "scrollSpeed", "quality", "separateAxes"),
    "SizeBySpeedModule": ("curve", "range"), "RotationBySpeedModule": ("curve", "range"),
    "ColorBySpeedModule": ("gradient", "range"),
    "CollisionModule": ("type", "collisionMode", "dampen", "bounce", "lifetimeLoss", "minKillSpeed", "radiusScale",
                        "quality"),
    "SubModule": ("subEmitters",),
    "LightsModule": ("ratio", "color", "range", "intensity", "light"),
    "TrailModule": ("mode", "ratio", "lifetime", "minVertexDistance", "textureMode", "worldSpace", "dieWithParticles",
                    "sizeAffectsWidth", "inheritParticleColor", "colorOverLifetime", "widthOverTrail", "colorOverTrail"),
    "InheritVelocityModule": ("mode", "m_Curve"), "ExternalForcesModule": ("multiplier",),
}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() and abs(f) < 1e9 else round(f, 5)


def _rgba(c) -> list[float]:
    c = c or {}
    return [round(float(c.get(k, 0)), 4) for k in "rgba"]


def _hex(c) -> str:
    return "#" + "".join(f"{int(round(max(0, min(1, float(v))) * 255)):02x}" for v in c[:3])


def _keys(curve) -> list[dict]:
    out = []
    for k in (curve or {}).get("m_Curve") or []:
        if isinstance(k, dict):
            out.append({"time": _num(k.get("time", 0)), "value": _num(k.get("value", 0)),
                        "in_slope": _num(k.get("inSlope", 0)), "out_slope": _num(k.get("outSlope", 0))})
    return out


def curve(c: dict) -> dict:
    """Unity MinMaxCurve → {mode, value | min/max | multiplier + keys}."""
    st = int(c.get("minMaxState", 0) or 0)
    mode = CURVE_MODES.get(st, st)
    if st == 0:
        return {"mode": mode, "value": _num(c.get("scalar", 0))}
    if st == 3:
        return {"mode": mode, "min": _num(c.get("minScalar", 0)), "max": _num(c.get("scalar", 0))}
    out = {"mode": mode, "multiplier": _num(c.get("scalar", 1)), "keys": _keys(c.get("maxCurve"))}
    if st == 2:
        out["min_keys"] = _keys(c.get("minCurve"))
    return out


def gradient(g: dict) -> dict:
    """Unity Gradient (8 colour keys + 8 alpha keys, times in 0..65535) → {mode, color_keys, alpha_keys}."""
    g = g or {}
    nc, na = int(g.get("m_NumColorKeys", 2) or 0), int(g.get("m_NumAlphaKeys", 2) or 0)
    ck = [{"time": round(int(g.get(f"ctime{i}", 0) or 0) / 65535, 4), "rgb": _rgba(g.get(f"key{i}"))[:3]} for i in range(nc)]
    ak = [{"time": round(int(g.get(f"atime{i}", 0) or 0) / 65535, 4), "alpha": _rgba(g.get(f"key{i}"))[3]} for i in range(na)]
    for k in ck:
        k["hex"] = _hex(k["rgb"])
    return {"mode": {0: "blend", 1: "fixed", 2: "perceptual_blend"}.get(g.get("m_Mode", 0), g.get("m_Mode")),
            "color_keys": ck, "alpha_keys": ak}


def min_max_gradient(c: dict) -> dict:
    st = int(c.get("minMaxState", 0) or 0)
    out = {"mode": GRAD_MODES.get(st, st)}
    if st in (0, 2):
        out["color"] = _rgba(c.get("maxColor"))
        if st == 2:
            out["min_color"] = _rgba(c.get("minColor"))
    else:
        out["gradient"] = gradient(c.get("maxGradient"))
        if st == 3:
            out["min_gradient"] = gradient(c.get("minGradient"))
    return out


def sample_gradient(gr: dict, n: int = 256) -> np.ndarray:
    """n×4 float RGBA, blend or fixed, as Unity evaluates it (linear between keys, clamped outside)."""
    t = np.linspace(0, 1, n)
    out = np.ones((n, 4))

    def lerp(keys, val, dim):
        if not keys:
            return np.ones((n, dim))
        ts = np.array([k["time"] for k in keys])
        vs = np.array([val(k) for k in keys], float).reshape(len(keys), dim)
        order = np.argsort(ts, kind="stable")
        ts, vs = ts[order], vs[order]
        if gr.get("mode") == "fixed":
            idx = np.clip(np.searchsorted(ts, t, side="left"), 0, len(ts) - 1)
            return vs[idx]
        return np.stack([np.interp(t, ts, vs[:, d]) for d in range(dim)], 1)

    out[:, :3] = lerp(gr.get("color_keys"), lambda k: k["rgb"], 3)
    out[:, 3:] = lerp(gr.get("alpha_keys"), lambda k: [k["alpha"]], 1)
    return out


def _decode(v):
    if isinstance(v, dict):
        if "minMaxState" in v and ("maxGradient" in v or "maxColor" in v):
            return min_max_gradient(v)
        if "minMaxState" in v:
            return curve(v)
        if "m_NumColorKeys" in v:
            return gradient(v)
        if set(v) <= {"x", "y", "z", "w"}:
            return [_num(v.get(k)) for k in "xyzw" if k in v]
        if set(v) <= {"r", "g", "b", "a"}:
            return _rgba(v)
        if "fileID" in v:
            return {k: v[k] for k in ("fileID", "guid") if k in v and v[k]} or None
        return {k: _decode(x) for k, x in v.items() if k != "serializedVersion"}
    if isinstance(v, list):
        return [_decode(x) for x in v[:32]]
    return _num(v)


def _bursts(b: list) -> list[dict]:
    out = []
    for x in b or []:
        if isinstance(x, dict):
            out.append({"time": _num(x.get("time", 0)), "count": curve(x.get("countCurve") or {}),
                        "cycles": _num(x.get("cycleCount", 1)), "interval": _num(x.get("repeatInterval", 0.01)),
                        "probability": _num(x.get("probability", 1))})
    return out


def system(body: dict) -> dict:
    """One ParticleSystem component → main settings + enabled modules (decoded)."""
    init = body.get("InitialModule") or {}
    out = {"main": {"duration": _num(body.get("lengthInSec", 5)), "looping": bool(body.get("looping", 0)),
                    "prewarm": bool(body.get("prewarm", 0)), "play_on_awake": bool(body.get("playOnAwake", 1)),
                    "start_delay": curve(body.get("startDelay") or {}), "simulation_speed": _num(body.get("simulationSpeed", 1)),
                    "simulation_space": SIM_SPACE.get(body.get("moveWithTransform"), body.get("moveWithTransform")),
                    "scaling_mode": {0: "hierarchy", 1: "local", 2: "shape"}.get(body.get("scalingMode"), body.get("scalingMode")),
                    "stop_action": _num(body.get("stopAction", 0))},
           "modules": {}}
    for mod, fields in MODULES.items():
        m = body.get(mod)
        if not isinstance(m, dict) or (mod != "InitialModule" and not m.get("enabled")):
            continue
        d = {f: _decode(m[f]) for f in fields if f in m}
        if mod == "EmissionModule":
            d["m_Bursts"] = _bursts(m.get("m_Bursts"))
        if mod == "ShapeModule":
            d["type_name"] = SHAPES.get(m.get("type"), m.get("type"))
        out["modules"][mod] = d
    out["main"]["max_particles"] = _num(init.get("maxNumParticles", 1000))
    return out


def renderer(body: dict) -> dict:
    from .models import _g
    return {"enabled": bool(body.get("m_Enabled", 1)),
            "render_mode": RENDER_MODES.get(body.get("m_RenderMode"), body.get("m_RenderMode")),
            "materials": [_g(m.get("guid")) for m in body.get("m_Materials") or [] if isinstance(m, dict) and m.get("guid")],
            "trail_material": _g((body.get("m_TrailMaterial") or {}).get("guid")),
            "mesh": _decode(body.get("m_Mesh")) if (body.get("m_Mesh") or {}).get("guid") else None,
            "sorting_layer_id": body.get("m_SortingLayerID", 0), "sorting_order": body.get("m_SortingOrder", 0),
            "sort_mode": body.get("m_SortMode", 0), "min_particle_size": _num(body.get("m_MinParticleSize", 0)),
            "max_particle_size": _num(body.get("m_MaxParticleSize", 0.5)),
            "velocity_scale": _num(body.get("m_VelocityScale", 0)), "length_scale": _num(body.get("m_LengthScale", 2)),
            "render_alignment": body.get("m_RenderAlignment", 0), "pivot": _decode(body.get("m_Pivot")),
            "flip": _decode(body.get("m_Flip"))}


# ------------------------------------------------------------------ effect = group of systems
def _effects(path: Path) -> list[dict]:
    """[{root, systems:[{path, node, transform, ps, renderer}]}] grouped by top-most ancestor GameObject."""
    from .models import _trs
    from .physics import load_cached
    objs = load_cached(path)
    by_id = {fid: (t, b) for t, fid, b in objs}
    names = {fid: str(b.get("m_Name")) for t, fid, b in objs if t == "GameObject"}
    active = {fid: bool(b.get("m_IsActive", 1)) for t, fid, b in objs if t == "GameObject"}
    tr_of_go = {(b.get("m_GameObject") or {}).get("fileID"): fid for t, fid, b in objs if t in ("Transform", "RectTransform")}
    rend = {(b.get("m_GameObject") or {}).get("fileID"): b for t, fid, b in objs if t == "ParticleSystemRenderer"}
    ps_go = {fid: (b.get("m_GameObject") or {}).get("fileID") for t, fid, b in objs if t == "ParticleSystem"}
    groups: dict = {}
    for t, fid, b in objs:
        if t != "ParticleSystem":
            continue
        go = ps_go[fid]
        chain, tid, seen, world, on = [], tr_of_go.get(go), set(), np.eye(4), active.get(go, True)
        while tid and tid in by_id and tid not in seen:
            seen.add(tid)
            tb = by_id[tid][1]
            g = (tb.get("m_GameObject") or {}).get("fileID")
            chain.append(names.get(g) or str(g))
            on = on and active.get(g, True)
            world = _trs(tb) @ world
            tid = (tb.get("m_Father") or {}).get("fileID")
        chain.reverse()
        root = chain[0] if chain else str(go)
        local = by_id.get(tr_of_go.get(go), (None, {}))[1]
        subs = [ps_go.get((s.get("emitter") or {}).get("fileID")) for s in
                ((b.get("SubModule") or {}).get("subEmitters") or []) if isinstance(s, dict)]
        groups.setdefault(root, []).append({
            "path": "/".join(chain), "name": names.get(go), "file_id": fid, "active_in_hierarchy": on,
            "transform": {"local_position": _decode(local.get("m_LocalPosition")),
                          "local_rotation": _decode(local.get("m_LocalRotation")),
                          "local_scale": _decode(local.get("m_LocalScale")),
                          "position_in_root": [round(float(v), 5) for v in world[:3, 3]]},
            "sub_emitters": [names.get(g) for g in subs if g],
            "_ps": b, "_r": rend.get(go) or {}})
    return [{"root": r, "systems": s} for r, s in groups.items()]


def _colours(sysdoc: list[dict]) -> list[dict]:
    """Flat list of every colour the effect uses, each with a JSON path into vfx.json (the recolour list)."""
    out = []

    def add(path, rgba, what):
        out.append({"path": path, "what": what, "rgba": rgba, "hex": _hex(rgba)})

    def walk(v, path, what):
        if isinstance(v, dict):
            if "color_keys" in v:
                for i, k in enumerate(v["color_keys"]):
                    add(f"{path}.color_keys[{i}].rgb", k["rgb"] + [1.0], what)
                return
            for k, x in v.items():
                if k in ("color", "min_color") and isinstance(x, list):
                    add(f"{path}.{k}", x, what)
                else:
                    walk(x, f"{path}.{k}", what)

    for i, s in enumerate(sysdoc):
        for mod, d in s["modules"].items():
            walk(d, f"systems[{i}].modules.{mod}", f"{s['name']} · {mod}")
        for j, m in enumerate(s.get("materials") or []):
            for prop, c in (m.get("colors") or {}).items():
                add(f"systems[{i}].materials[{j}].colors.{prop}", c, f"{s['name']} · material {m['name']}")
    return out


def _grad_png(gr: dict, dest: Path, w: int = 256, h: int = 24) -> None:
    from PIL import Image
    s = sample_gradient(gr, w)
    arr = np.repeat((np.clip(s, 0, 1) * 255).astype(np.uint8)[None], h, 0)
    dest.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, "RGBA").save(dest)


def _swatches(colours: list[dict], grads: list[tuple[str, dict]], dest: Path) -> None:
    from PIL import Image, ImageDraw
    rows = max(len(grads), 0) + (1 if colours else 0)
    if not rows:
        return
    W, H = 512, 28
    im = Image.new("RGBA", (W, rows * H), (40, 40, 40, 255))
    dr = ImageDraw.Draw(im)
    y = 0
    if colours:
        seen = []
        for c in colours:
            if c["hex"] not in seen:
                seen.append(c["hex"])
        cw = max(W // max(len(seen), 1), 6)
        for i, hx in enumerate(seen[: W // 6]):
            dr.rectangle((i * cw, 0, i * cw + cw - 2, H - 3), fill=hx)
        y = H
    for name, gr in grads:
        s = (np.clip(sample_gradient(gr, W), 0, 1) * 255).astype(np.uint8)
        bg = np.where(((np.arange(W) // 8) % 2)[:, None] == 0, 90, 150).astype(np.float32)
        a = s[:, 3:4] / 255.0
        rgb = (s[:, :3] * a + bg * (1 - a)).astype(np.uint8)
        im.paste(Image.fromarray(np.repeat(rgb[None], H - 3, 0), "RGB"), (0, y))
        y += H
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest)


def _flipbook(tex: Path, uv: dict, dest: Path, max_frames: int = 64) -> dict | None:
    from PIL import Image
    tx, ty = int(uv.get("tilesX", 1) or 1), int(uv.get("tilesY", 1) or 1)
    if tx * ty <= 1:
        return None
    with Image.open(tex) as im:
        im = im.convert("RGBA")
        fw, fh = im.width // tx, im.height // ty
        rows = [int(uv.get("rowIndex", 0) or 0)] if uv.get("animationType") == 1 else range(ty)
        frames = []
        for r in rows:
            for c in range(tx):
                if len(frames) >= max_frames:
                    break
                f = dest / f"{tex.stem}_{len(frames):02d}.png"
                f.parent.mkdir(parents=True, exist_ok=True)
                im.crop((c * fw, r * fh, c * fw + fw, r * fh + fh)).save(f)
                frames.append(f.name)
    return {"tiles": [tx, ty], "frame_size": [fw, fh], "frames": frames,
            "animation": "single_row" if uv.get("animationType") == 1 else "whole_sheet",
            "note": "khung đọc từ trái→phải, trên→dưới (Unity texture sheet); vẽ lại phải giữ lưới tiles"}


def build_vfx(project: Path, root: Path, idx: dict, log=print, objects: set[str] | None = None) -> list[dict]:
    """Write root/vfx/<Effect>/... for every prefab / scene root with ParticleSystems. Returns index rows."""
    from . import materials
    from .layerpack import _safe
    shaders = materials.shader_index(project)
    mats: dict[str, dict] = {}
    files = sorted((project / "Assets").rglob("*.prefab")) + sorted((project / "Assets").rglob("*.unity"))
    rows = []
    for f in files:
        try:
            if "\nParticleSystem:" not in f.read_text(encoding="utf-8", errors="replace"):
                continue
            effects = _effects(f)
        except Exception as e:  # noqa: BLE001 - one odd file must not stop the pack
            log(f"      vfx {f.stem}: lỗi {e}")
            continue
        is_scene = f.suffix == ".unity"
        for eff in effects:
            name = _safe(f"{f.stem}__{eff['root']}" if is_scene else f.stem)
            out = root / "vfx" / name
            out.mkdir(parents=True, exist_ok=True)
            sysdoc, grads, texs = [], [], {}
            for s in eff["systems"]:
                d = {k: v for k, v in s.items() if not k.startswith("_")}
                d.update(system(s["_ps"]))
                r = renderer(s["_r"])
                d["renderer"] = r
                d["materials"] = []
                for g in r["materials"] + ([r["trail_material"]] if r["trail_material"] else []):
                    if g not in idx["mat"]:
                        continue
                    if g not in mats:
                        mats[g] = materials.read_material(idx["mat"][g], idx["tex"], shaders)
                    rec = mats[g]
                    md = {"name": rec["name"], "shader": rec["shader"].get("name"), "colors": rec["colors"],
                          "floats": rec["floats"], "keywords": rec["keywords"], "textures": {}}
                    for slot, t in rec["textures"].items():
                        if t.get("guid") == BUILTIN_EXTRA and slot in ("_MainTex", "_BaseMap"):
                            md["textures"][slot] = _builtin_tex(idx["mat"][g], slot, out, texs, d["name"], rec["name"])
                            continue
                        if not t.get("file") or not Path(t["file"]).exists():
                            continue
                        src = Path(t["file"])
                        if src not in texs:
                            dest = out / "textures" / f"{_safe(src.stem)}{src.suffix.lower()}"
                            dest.parent.mkdir(exist_ok=True)
                            shutil.copyfile(src, dest)
                            texs[src] = {"file": f"textures/{dest.name}", "guid": t["guid"], "name": src.name,
                                         "size": list(_size(src)), "used_by": []}
                        texs[src]["used_by"].append(f"{d['name']} · {rec['name']}.{slot}")
                        md["textures"][slot] = {"file": texs[src]["file"], "st": t["st"]}
                        uv = d["modules"].get("UVModule")
                        if uv and slot in ("_MainTex", "_BaseMap") and "flipbook" not in texs[src]:
                            fb = _flipbook(src, uv, out / "textures" / "frames")
                            if fb:
                                fb["frames"] = [f"textures/frames/{x}" for x in fb["frames"]]
                                texs[src]["flipbook"] = fb
                    d["materials"].append(md)
                for mod, field in (("InitialModule", "startColor"), ("ColorModule", "gradient"),
                                   ("ColorBySpeedModule", "gradient"), ("TrailModule", "colorOverLifetime"),
                                   ("TrailModule", "colorOverTrail")):
                    v = (d["modules"].get(mod) or {}).get(field)
                    for key in ("gradient", "min_gradient"):
                        if isinstance(v, dict) and v.get(key):
                            gname = f"{_safe(d['name'] or 'ps')}__{mod}_{field}{'_min' if key == 'min_gradient' else ''}"
                            _grad_png(v[key], out / "gradients" / f"{gname}.png")
                            v[key]["png"] = f"gradients/{gname}.png"
                            grads.append((gname, v[key]))
                sysdoc.append(d)
            colours = _colours(sysdoc)
            _swatches(colours, grads, out / "swatches.png")
            doc = {"schema": 1, "effect": name, "source": f.relative_to(project).as_posix(), "root": eff["root"],
                   "scene": f.stem if is_scene else None,
                   "object": name if objects and name in objects else None,
                   "systems": sysdoc, "colours": colours, "textures": list(texs.values()),
                   "files": {"swatches": "swatches.png", "gradients": "gradients/", "textures": "textures/"},
                   "reskin": {
                       "may_change": ["màu: mọi mục trong colours[] (startColor, gradient Color over Lifetime, màu material)",
                                      "texture hạt: vẽ lại cùng kích thước; flipbook giữ đúng lưới tiles và số khung",
                                      "kích thước hạt (startSize/SizeModule) nếu art direction cho phép, ghi rõ"],
                       "must_keep": ["duration, looping, startLifetime, emission (rate + bursts): nhịp hiệu ứng gắn gameplay",
                                     "shape, simulation space, sub-emitters, sorting order (thứ tự vẽ)",
                                     "maxParticles (ngân sách hiệu năng)"],
                       "notes": ["Không mô phỏng hạt: đây là tham số gốc, editor tự phát lại (Three.js: three.quarks / "
                                 "Unity: gán lại vào ParticleSystem).",
                                 "Gradient time = tuổi hạt chuẩn hoá 0→1; màu cuối = startColor × Color over Lifetime "
                                 "× màu/texture material."]}}
            (out / "vfx.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            rows.append({"name": name, "source": doc["source"], "systems": len(sysdoc), "colours": len(colours),
                         "textures": len(texs), "flipbooks": sum(1 for t in texs.values() if t.get("flipbook")),
                         "object": doc["object"], "file": f"vfx/{name}/vfx.json"})
    log(f"      vfx: {len(rows)} hiệu ứng, {sum(r['systems'] for r in rows)} particle system")
    return rows


BUILTIN_EXTRA = "0000000000000000f000000000000000"  # Unity "Resources/unity_builtin_extra"
BUILTIN_TEX = {10300: "Default-Particle"}


def _builtin_tex(mat: Path, slot: str, out: Path, texs: dict, sys_name, mat_name) -> dict:
    """Unity built-in texture (not in the ripped project): note it and write a stand-in to repaint."""
    from PIL import Image
    m = re.search(rf"{slot}:\n +m_Texture: \{{fileID: (\d+)", mat.read_text(encoding="utf-8", errors="replace"))
    fid = int(m.group(1)) if m else 0
    name = BUILTIN_TEX.get(fid, f"builtin_{fid}")
    key = ("builtin", fid)
    if key not in texs:
        dest = out / "textures" / f"builtin__{name}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        n = 64
        y, x = np.mgrid[0:n, 0:n]
        r = np.hypot(x - (n - 1) / 2, y - (n - 1) / 2) / (n / 2)
        a = np.clip(1 - r, 0, 1) ** 1.5
        arr = np.dstack([np.full((n, n), 255), np.full((n, n), 255), np.full((n, n), 255), a * 255]).astype(np.uint8)
        Image.fromarray(arr, "RGBA").save(dest)
        texs[key] = {"file": f"textures/{dest.name}", "guid": BUILTIN_EXTRA, "name": name, "size": [n, n],
                     "builtin": {"file_id": fid, "source": "unity_builtin_extra (không nằm trong project rip)",
                                 "stand_in": "ảnh thay thế xấp xỉ: đĩa trắng mờ dần; khi reskin hãy vẽ texture riêng"},
                     "used_by": []}
    texs[key]["used_by"].append(f"{sys_name} · {mat_name}.{slot}")
    return {"file": texs[key]["file"], "builtin": name}


def _size(p: Path) -> tuple[int, int]:
    from PIL import Image
    try:
        with Image.open(p) as im:
            return im.size
    except OSError:
        return (0, 0)


def recolor_check(orig: dict, cand: dict) -> list[dict]:
    """Compare two vfx.json docs: timing/emission/shape must match, colours may differ (used by the validator)."""
    out = []
    for i, (a, b) in enumerate(zip(orig.get("systems") or [], cand.get("systems") or [])):
        for key in ("duration", "looping", "simulation_space", "max_particles"):
            if a["main"].get(key) != b["main"].get(key):
                out.append({"system": a.get("path"), "check": f"main.{key}", "status": "fail",
                            "message": f"{a['main'].get(key)} → {b['main'].get(key)}"})
        for mod in ("EmissionModule", "ShapeModule", "SubModule"):
            if json.dumps(a["modules"].get(mod), sort_keys=True) != json.dumps(b["modules"].get(mod), sort_keys=True):
                out.append({"system": a.get("path"), "check": mod, "status": "fail", "message": "khác bản gốc"})
        if (a["modules"].get("InitialModule") or {}).get("startLifetime") != (b["modules"].get("InitialModule") or {}).get("startLifetime"):
            out.append({"system": a.get("path"), "check": "startLifetime", "status": "fail", "message": "khác bản gốc"})
    if len(orig.get("systems") or []) != len(cand.get("systems") or []):
        out.append({"system": None, "check": "systems", "status": "fail",
                    "message": f"{len(orig.get('systems') or [])} → {len(cand.get('systems') or [])} particle system"})
    return out


