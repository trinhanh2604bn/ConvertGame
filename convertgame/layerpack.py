"""Layer pack: every 3D object of a ripped Unity game as GLB + FBX + per-layer material data, for a layer editor.

workspace/<job>/layerpack/
  index.json                 objects, materials, shaders, counts, schema version, FBX status
  lighting.json              render pipeline + per-scene ambient/fog/skybox/lightmaps/lights/cameras (lighting.py)
  shaders/<name>.json        parsed ShaderLab Properties (+ .shader file as exported)
  HANDOFF.md                 brief for the project that builds the layer viewer/editor
  objects/<Name>/
    model.glb                geometry + glTF-native channels (base, normal, occlusion, emission, alpha, unlit,
                             texture transform), second UV set, vertex colours, main scene lights, full layer data in extras
    model.fbx                same through Blender (only the standard texture slots survive; layers as JSON custom props)
    layers.json              per material: captured record (all slots, values, keywords) + layers (on/off, why, params)
    textures/<slot>__<texture>.png   every texture any layer uses, ready to load one by one
    preview.png              reference render (base layer only)
    constraints.json / reskin/   budgets, physics, rules; views, UV maps, palette (reskin inputs)
  vfx/<Effect>/              particle systems: modules, colours (recolour list), gradients, textures/flipbooks (vfx.py)
  2d/sprites.json + sprites/ every sprite cut out (rect, pivot, PPU, 9-slice); 2d/layered/<Name>/ SpriteRenderer layers
  ui/<Screen>/               uGUI tree (anchors, Image/Text/Button), layout preview (ui2d.py)
  rigs/<Name>/               skinned + animated GLB/FBX, bones, Animator states, clips (rig.py)

Nothing here needs the APK: it reads the AssetRipper project already in the workspace.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

SCHEMA_VERSION = 1


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "x"


def _rel(p: Path, root: Path) -> str:
    return p.relative_to(root).as_posix()


class _Capture:
    """Per-project caches: material record + layers + glTF material, shader parses."""

    def __init__(self, project: Path, idx: dict):
        from . import materials
        self.m = materials
        self.idx = idx
        self.shaders = materials.shader_index(project)
        self.parsed: dict[str, dict] = {}
        self.records: dict[str, dict] = {}

    def shader(self, rec: dict) -> dict | None:
        f = rec["shader"].get("file")
        if not f:
            return None
        if f not in self.parsed:
            self.parsed[f] = self.m.parse_shader(Path(f))
        return self.parsed[f]

    def loader(self, path: Path, tex_index: dict) -> dict:
        key = str(path)
        if key not in self.records:
            rec = self.m.read_material(path, tex_index, self.shaders)
            sh = self.shader(rec)
            layers = self.m.classify(rec, sh)
            gm = self.m.gltf_material(rec, layers)
            self.records[key] = {"record": rec, "layers": layers, "gltf": gm}
        r = self.records[key]
        gm = dict(r["gltf"])
        gm["extras"] = {"convertgame": {"material": r["record"]["name"], "shader": r["record"]["shader"].get("name"),
                                        "layers": [{"id": la["id"], "enabled": la["enabled"]} for la in r["layers"]["layers"]]}}
        gm["_key"] = key
        return gm


def _export_textures(entry: dict, obj_dir: Path, root: Path) -> None:
    """Copy each texture a material references into the object folder and point the record at the copy."""
    tdir = obj_dir / "textures"
    for slot, t in entry["record"]["textures"].items():
        src = t.get("file")
        if not src or not Path(src).exists():
            continue
        tdir.mkdir(parents=True, exist_ok=True)
        dest = tdir / f"{_safe(slot.lstrip('_'))}__{_safe(Path(src).stem)}{Path(src).suffix.lower()}"
        if not dest.exists():
            shutil.copyfile(src, dest)
        t["pack_file"] = _rel(dest, root)
        t["name"] = Path(src).name


def _object_layers(parts: list[dict], cap: _Capture, obj_dir: Path, root: Path, project: Path) -> dict:
    mats, seen = [], set()
    for p in parts:
        key = p["material"].get("_key")
        if not key or key in seen:
            continue
        seen.add(key)
        e = json.loads(json.dumps(cap.records[key], default=str))  # deep copy, Paths → str
        _export_textures(e, obj_dir, root)
        rec = e["record"]
        for t in rec["textures"].values():
            t.pop("file", None)  # absolute machine paths stay out of the pack
        rec["file"] = Path(rec["file"]).relative_to(project).as_posix() if Path(rec["file"]).is_relative_to(project) else rec["file"]
        sh = rec["shader"]
        if sh.get("file"):
            sh["pack_file"] = f"shaders/{_safe(Path(sh['file']).stem)}.json"
            sh.pop("file")
        note = cap.m.family_note(sh.get("name"))
        # keep param texture refs pointing at the pack copy
        for la in e["layers"]["layers"]:
            for prm in la["params"]:
                prm.pop("file", None)
                if prm["name"] in rec["textures"] and rec["textures"][prm["name"]].get("pack_file"):
                    prm["pack_file"] = rec["textures"][prm["name"]]["pack_file"]
        gm = e["gltf"]
        baked = {k: bool(gm.get(k)) for k in ("texture", "normal", "occlusion", "emissive")}
        mats.append({"name": rec["name"], "record": rec, "layers": e["layers"]["layers"], "unknown": e["layers"]["unknown"],
                     "shader_family_note": note,
                     "in_gltf": {"base_texture": baked["texture"], "normal": baked["normal"], "occlusion": baked["occlusion"],
                                 "emission": baked["emissive"], "alpha_mode": gm.get("alpha_mode", "OPAQUE"),
                                 "unlit": bool(gm.get("unlit")), "vertex_colors_attribute": gm.get("vertex_colors")},
                     "not_in_fbx": [la["id"] for la in e["layers"]["layers"]
                                    if la["enabled"] and la["id"] not in ("base", "normal", "emission", "occlusion", "surface")]})
    return {"materials": mats}


def _bounds(parts: list[dict]) -> dict:
    import numpy as np
    allp = np.concatenate([p["positions"] for p in parts])
    lo, hi = allp.min(0), allp.max(0)
    return {"min": [round(float(v), 5) for v in lo], "max": [round(float(v), 5) for v in hi],
            "size": [round(float(v), 5) for v in hi - lo], "centre": [round(float(v), 5) for v in (lo + hi) / 2],
            "pivot": [0.0, 0.0, 0.0], "note": "toạ độ Unity của prefab; pivot = gốc prefab"}


def _reskin_inputs(parts: list[dict], doc: dict, out: Path, texcache: dict) -> dict:
    """Exact reskin inputs (reskin.py); reskin.json is finished once every object is known (shared textures)."""
    import numpy as np

    from . import reskin
    views = reskin.render_views(parts, out / "views", texcache=texcache)
    uv_rows = reskin.uv_maps(parts, out / "uv", texcache=texcache)
    pal = reskin.palette(views.pop("visible_pixels"))
    reskin.palette_png(pal, out / "palette.png")
    return {"out": out, "doc": doc, "uv": uv_rows, "views": views, "palette": pal, "bounds": _bounds(parts),
            "material_colours": reskin.material_colours(doc["materials"])}


def _write_dependencies(root: Path, deps: dict, pending: dict) -> None:
    from . import reskin
    tex = {g: {"name": d["name"], "objects": sorted(d["objects"]), "materials": sorted(d["materials"]),
               "slots": sorted(d["slots"])} for g, d in deps["textures"].items()}
    out = {"schema": SCHEMA_VERSION, "textures": tex,
           "materials": {k: sorted(v) for k, v in deps["materials"].items()},
           "meshes": {k: sorted(v) for k, v in deps["meshes"].items()},
           "note": "Đổi một texture/material/mesh ảnh hưởng mọi vật thể trong danh sách của nó."}
    (root / "dependencies.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    by_name: dict[str, set] = {}
    for d in tex.values():
        by_name.setdefault(d["name"], set()).update(d["objects"])
    for name, r in pending.items():
        shared = {u["texture"]: sorted(by_name.get(u["texture"], set()) - {name}) for u in r["uv"] if u["texture"]}
        plan = reskin.object_plan(r["doc"], r["uv"], shared, r["bounds"])
        data = {"schema": SCHEMA_VERSION, "object": name, **plan,
                "palette_visible": r["palette"], "material_colours": r["material_colours"],
                "uv": r["uv"], "shared_textures": shared, "views": r["views"],
                "files": {"palette": "palette.png", "views": "views/", "uv": "uv/"},
                "notes": ["Ảnh views là albedo không chiếu sáng (texture x màu), không phải ảnh render có bóng: "
                          "dùng làm đầu vào cho AI để không nướng bóng vào base colour.",
                          "normal: R=phải, G=lên, B=hướng camera; depth: gần = trắng (quy ước ControlNet)."]}
        (r["out"] / "reskin.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def build_layerpack(ws: Path, log=print, fbx: bool = True, only: set[str] | None = None, max_tris: int = 60000,
                    zip_pack: bool = True, with_reskin: bool = True, dynamic: bool | None = None) -> dict:
    from . import blender, lighting, models
    ws = Path(ws)
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return {"skipped": "no Unity project"}
    t0 = time.time()
    root = ws / "layerpack"
    if root.exists():
        shutil.rmtree(root)
    (root / "objects").mkdir(parents=True)
    idx = models.index(project)
    cap = _Capture(project, idx)
    light = lighting.capture_lighting(project, idx["mat"])
    (root / "lighting.json").write_text(json.dumps(light, ensure_ascii=False, indent=1), encoding="utf-8")
    lights = lighting.main_lights(light)
    scene_extras = {"convertgame": {"schema": SCHEMA_VERSION, "lighting": "../../lighting.json",
                                    "pipeline": light["pipeline"].get("pipeline"),
                                    "lights_from_scene": lights[0]["name"].split(":")[0] if lights else None}}
    mesh_cache, mat_cache, rows, jobs = {}, {}, [], []
    pending, texcache = {}, {}
    from . import constraints
    from .physics import _guid_names
    phys_mats = _guid_names(project, (".physicMaterial", ".physicsMaterial2D"))
    scripts = constraints.script_names(project)
    n_cons = 0
    deps: dict = {"textures": {}, "materials": {}, "meshes": {}}
    env = root / "environment"
    for cube in lighting.cubemaps(project):
        env.mkdir(exist_ok=True)
        shutil.copyfile(cube["file"], env / Path(cube["file"]).name)
        light.setdefault("reflection_probes", []).append({**cube, "file": f"environment/{Path(cube['file']).name}"})
    if light.get("reflection_probes"):
        light["not_captured"] = [n for n in light["not_captured"] if not n.startswith("light probes")] + [
            "light probes (SH trong LightingData.asset nhị phân); reflection probe cubemap: có trong environment/"]
        (root / "lighting.json").write_text(json.dumps(light, ensure_ascii=False, indent=1), encoding="utf-8")
    for prefab in sorted((project / "Assets").rglob("*.prefab")):
        try:
            text = prefab.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\nMeshRenderer:" not in text and "\nSkinnedMeshRenderer:" not in text:
            continue
        name = _safe(prefab.stem)
        if only and name not in only and prefab.stem not in only:
            continue
        try:
            parts = models.assemble(prefab, idx, mesh_cache, mat_cache, mat_loader=cap.loader)
        except Exception as e:  # noqa: BLE001 - one odd prefab must not stop the pack
            log(f"      layerpack {prefab.stem}: lỗi {e}")
            continue
        tris = sum(len(p["indices"]) // 3 for p in parts)
        if not parts or tris > max_tris:
            continue
        obj_dir = root / "objects" / name
        obj_dir.mkdir(parents=True, exist_ok=True)
        info = _object_layers(parts, cap, obj_dir, root, project)
        (obj_dir / "model.glb").write_bytes(models.to_glb(parts, extras=scene_extras, lights=lights))
        models.render(parts).save(obj_dir / "preview.png")
        verts = sum(len(p["positions"]) for p in parts)
        has_vc = any(p.get("colors") is not None for p in parts)
        has_uv1 = any(p.get("uvs1") is not None for p in parts)
        doc = {"schema": SCHEMA_VERSION, "object": name, "prefab": prefab.relative_to(project).as_posix(),
               "tris": tris, "verts": verts, "submeshes": len(parts), "vertex_colors": has_vc, "uv_sets": 2 if has_uv1 else 1,
               "files": {"glb": f"objects/{name}/model.glb", "fbx": f"objects/{name}/model.fbx",
                         "preview": f"objects/{name}/preview.png"},
               "lighting": "lighting.json", **info}
        (obj_dir / "layers.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            cons = constraints.object_constraints(prefab, parts, doc, idx, phys_mats, scripts, idx["tex"], _bounds(parts))
            (obj_dir / "constraints.json").write_text(json.dumps(cons, ensure_ascii=False, indent=1, default=str),
                                                     encoding="utf-8")
            n_cons += 1
            rows_extra = {"budget": cons["budget"], "colliders": len(cons["physics"]["colliders"]),
                          "rigidbodies": len(cons["physics"]["rigidbodies"])}
        except Exception as e:  # noqa: BLE001
            log(f"      constraints {name}: lỗi {e}")
            rows_extra = {}
        if with_reskin:
            try:
                pending[name] = _reskin_inputs(parts, doc, obj_dir / "reskin", texcache)
            except Exception as e:  # noqa: BLE001 - reskin inputs are extra; keep the object
                log(f"      reskin {name}: lỗi {e}")
        for m in info["materials"]:
            for slot, t in m["record"]["textures"].items():
                if t.get("guid"):
                    d = deps["textures"].setdefault(t["guid"], {"name": t.get("name"), "objects": set(), "materials": set(),
                                                               "slots": set()})
                    d["objects"].add(name)
                    d["materials"].add(m["name"])
                    d["slots"].add(slot)
            deps["materials"].setdefault(m["name"], set()).add(name)
        for p in parts:
            if p.get("mesh"):
                deps["meshes"].setdefault(p["mesh"], set()).add(name)
        rows.append({"name": name, "prefab": doc["prefab"], "tris": tris, "verts": verts,
                     "materials": [m["name"] for m in info["materials"]],
                     "shaders": sorted({m["record"]["shader"].get("name") or "?" for m in info["materials"]}),
                     "layers_on": sorted({la["id"] for m in info["materials"] for la in m["layers"] if la["enabled"]}),
                     **rows_extra})
        jobs.append({"glb": obj_dir / "model.glb", "fbx": obj_dir / "model.fbx", "name": name})
    _write_dependencies(root, deps, pending)
    # dynamic layers: particle VFX, sprites / layered 2D / UI, rigged + animated objects
    vfx_rows, ui_res, rig_rows = [], {"sprites": 0, "layered": [], "ui": []}, []
    if dynamic is None:
        dynamic = not only
    if dynamic:
        from . import rig, ui2d, vfx
        for label, fn in (("vfx", lambda: vfx.build_vfx(project, root, idx, log, objects={r["name"] for r in rows})),
                          ("2d/ui", lambda: ui2d.build_2d_ui(project, root, idx, scripts, log)),
                          ("rig", lambda: rig.build_rigs(project, root, idx, log, mat_loader=cap.loader))):
            try:
                res = fn()
            except Exception as e:  # noqa: BLE001 - a dynamic layer must not cost the 3D pack
                log(f"      {label}: lỗi {e}")
                continue
            if label == "vfx":
                vfx_rows = res
            elif label == "2d/ui":
                ui_res = res
            else:
                rig_rows = res
        for r in rig_rows:
            rdir = root / "rigs" / r["name"]
            try:
                info = _object_layers(r.pop("parts"), cap, rdir, root, project)
                (rdir / "layers.json").write_text(json.dumps({"schema": SCHEMA_VERSION, "rig": r["name"], **info},
                                                             ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                log(f"      rig {r['name']}: layers lỗi {e}")
            jobs.append({"glb": r.pop("glb"), "fbx": r.pop("fbx"), "name": f"rig:{r['name']}"})
    # shaders used by the pack
    sdir = root / "shaders"
    sdir.mkdir(exist_ok=True)
    for f, info in cap.parsed.items():
        stem = _safe(Path(f).stem)
        (sdir / f"{stem}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        shutil.copyfile(f, sdir / f"{stem}.shader")
    fbx_res = {}
    if fbx and jobs:
        for r in blender.glb_to_fbx(jobs, log=log):
            fbx_res[Path(r["fbx"]).parent.name] = {k: r.get(k) for k in ("ok", "lost", "error", "skipped", "after", "sec")}
    for r in rows:
        r["fbx"] = fbx_res.get(r["name"], {"ok": False, "skipped": "không chạy FBX"})
    for r in rig_rows:
        r["fbx"] = fbx_res.get(r["name"], {"ok": False, "skipped": "không chạy FBX"})
    index = {"schema": SCHEMA_VERSION, "game": ws.name, "created": time.strftime("%Y-%m-%d %H:%M"),
             "blender": blender.version() if fbx else None, "objects": rows,
             "vfx": vfx_rows, "layered_2d": ui_res["layered"], "ui": ui_res["ui"], "rigs": rig_rows,
             "counts": {"objects": len(rows), "fbx_ok": sum(1 for r in rows if r["fbx"].get("ok")),
                        "materials": len(cap.records), "shaders": len(cap.parsed),
                        "reskin_inputs": len(pending), "constraints": n_cons, "reflection_probes": len(light.get("reflection_probes") or []),
                        "vfx_effects": len(vfx_rows), "particle_systems": sum(r["systems"] for r in vfx_rows),
                        "sprites": ui_res["sprites"], "layered_2d": len(ui_res["layered"]), "ui": len(ui_res["ui"]),
                        "rigs": len(rig_rows), "rig_fbx_ok": sum(1 for r in rig_rows if r["fbx"].get("ok")),
                        "animation_clips": sum(len(r["clips"]) for r in rig_rows)},
             "files": {"lighting": "lighting.json", "handoff": "HANDOFF.md", "shaders": "shaders/",
                       "dependencies": "dependencies.json", "environment": "environment/", "vfx": "vfx/",
                       "sprites": "2d/sprites.json", "layered_2d": "2d/layered/", "ui": "ui/", "rigs": "rigs/"}}
    (root / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    handoff = Path(__file__).with_name("layerpack_handoff.md")
    if handoff.exists():
        shutil.copyfile(handoff, root / "HANDOFF.md")
    if zip_pack:
        out = ws / "output"
        out.mkdir(exist_ok=True)
        shutil.make_archive(str(out / "LayerPack"), "zip", root)
    log(f"      layerpack: {len(rows)} vật thể, {len(cap.records)} material, {len(cap.parsed)} shader, "
        f"FBX {index['counts']['fbx_ok']}/{len(rows)} ({time.time() - t0:.0f}s)")
    return index["counts"]
