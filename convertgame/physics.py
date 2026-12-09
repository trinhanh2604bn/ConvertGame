"""Physics feel from the game's own serialized data: the part of game feel that is simulation, not tweening.

What the designers tuned and AssetRipper gives back exactly:
  - ProjectSettings: Physics2DSettings (gravity, solver iterations, thresholds, sleep, contacts), DynamicsManager
    (3D), TimeManager (fixed timestep, time scale), i.e. how the world moves.
  - PhysicsMaterial2D / PhysicMaterial assets: friction, bounciness.
  - per prefab/scene object: Rigidbody2D/3D (body type, mass, drag, gravity scale, interpolation, collision
    detection, constraints, sleep), colliders (shape, size, offset, trigger, material, density), joints (distance,
    spring, hinge… with frequency/damping), effectors (area, point, surface, buoyancy, platform).
  - MonoBehaviour fields and recovered code fields named like physics (force, velocity, impulse, gravity, drag,
    spring, damping, torque, speed…): values set from code at runtime are listed so they get measured from video.
Identical configurations are grouped (a level prefab with 40 cats = one profile x40).
Writes physics.json + physics.md; compare(original, build) lists every changed physics value.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from .levels import DOC, _Loader

BODY = {"Rigidbody2D", "Rigidbody"}
COLLIDER = re.compile(r"^(Circle|Box|Polygon|Edge|Capsule|Composite|Custom)Collider2D$|^(Box|Sphere|Capsule|Mesh|Wheel|Terrain)Collider$")
JOINT = re.compile(r"Joint2D$|^(Hinge|Fixed|Spring|Character|Configurable)Joint$")
EFFECTOR = re.compile(r"Effector2D$|^ConstantForce2?D?$")
PHYS_KEY = re.compile(r"(force|velocity|impulse|torque|gravity|drag|mass|spring|damp|friction|bounc|accel|speed|launch|"
                      r"throw|jump|fall|magnet|attract|repel|push|pull|knock|recoil|inertia|elastic|stiff|drop)", re.I)
# fields that only describe identity/wiring, not feel
SKIP = re.compile(r"^(m_ObjectHideFlags|m_CorrespondingSourceObject|m_PrefabInstance|m_PrefabAsset|m_GameObject|"
                  r"m_Enabled|serializedVersion|m_IncludeLayers|m_ExcludeLayers|m_LayerOverridePriority|m_Points|"
                  r"m_SpriteTilingProperty|m_AutoTiling|m_CallbackLayers|m_ContactCaptureLayers|m_ForceSendLayers|"
                  r"m_ForceReceiveLayers|m_ConnectedBody|m_Script|m_Name|m_EditorClassIdentifier|m_Mesh)$")
UI_TYPES = {"Text", "TextMeshProUGUI", "TMP_Text", "Slider", "Button", "Image", "Toggle", "GameObject", "Transform",
            "RectTransform", "Sprite", "AudioClip", "string", "String"}
SETTINGS_FILES = {"physics2d": "Physics2DSettings.asset", "physics3d": "DynamicsManager.asset", "time": "TimeManager.asset"}


def _load(path: Path) -> list[tuple[str, int, dict]]:
    """[(TypeName, fileID, body)] keeping the YAML type name (load_unity_yaml drops it)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    parts = DOC.split(text)
    out = []
    for i in range(1, len(parts) - 2, 3):
        try:
            data = yaml.load(parts[i + 2], Loader=_Loader) or {}
        except yaml.YAMLError:
            continue
        if isinstance(data, dict) and len(data) == 1:
            name, body = next(iter(data.items()))
            out.append((str(name), int(parts[i + 1]), body if isinstance(body, dict) else {}))
    return out



_CACHE: dict = {}


def load_cached(path: Path) -> list[tuple[str, int, dict]]:
    """_load with a small cache (scenes take seconds to parse and several layer-pack steps read them). Read-only use."""
    path = Path(path)
    try:
        key = (str(path.resolve()), path.stat().st_mtime_ns)
    except OSError:
        return []
    if key not in _CACHE:
        if len(_CACHE) >= 6:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = _load(path)
    return _CACHE[key]


def _plain(v):
    """Round floats, keep small dicts (vectors, refs) compact."""
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items() if k != "type"}
    if isinstance(v, list):
        return [_plain(x) for x in v[:8]]
    return v


def _fields(body: dict) -> dict:
    return {k: _plain(v) for k, v in body.items() if not SKIP.match(str(k)) and not isinstance(v, (list,)) or k == "m_Offset"}


def _guid_names(project: Path, ext: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for f in (project / "Assets").rglob("*"):
        if f.suffix in ext and Path(str(f) + ".meta").exists():
            m = re.search(r"guid:\s*([0-9a-f]{32})", Path(str(f) + ".meta").read_text(encoding="utf-8", errors="replace"))
            if m:
                out[m.group(1)] = f.stem
    return out


def settings(project: Path) -> dict:
    out = {}
    for key, fname in SETTINGS_FILES.items():
        f = project / "ProjectSettings" / fname
        objs = _load(f)
        if objs:
            out[key] = {k: v for k, v in _fields(objs[0][2]).items()
                        if not re.search(r"(Cloth|Layer|Query|Queries|JobOptions|ClothGravity|Tags|Bounds|m_WorldSubdivisions"
                                         r"|m_SimulationMode|m_AutoSync|m_ReuseCollisionCallbacks|GizmoOptions|Color$|Visualization)", k)}
    return out


def materials(project: Path) -> list[dict]:
    out = []
    for f in sorted((project / "Assets").rglob("*.physicsMaterial2D")) + sorted((project / "Assets").rglob("*.physicMaterial")):
        for name, _, body in _load(f):
            row = {"name": body.get("m_Name") or f.stem, "type": name, "file": str(f.relative_to(project)).replace("\\", "/")}
            row.update({k: _plain(v) for k, v in body.items() if not str(k).startswith("m_")})
            out.append(row)
    return out


def scan(project: Path, script_names: dict[str, str] | None = None) -> dict:
    """Group identical physics component configurations per (prefab/scene, object name, component type)."""
    mats = _guid_names(project, (".physicsMaterial2D", ".physicMaterial"))
    script_names = script_names or {}
    groups: dict[tuple, dict] = {}
    counts: Counter = Counter()
    script_params: dict[str, set] = defaultdict(set)
    where_params: dict[str, set] = defaultdict(set)
    level_like = re.compile(r"^(Level|Challenge|Stage|Lv)\s*\d+", re.I)
    files = sorted((project / "Assets").rglob("*.prefab")) + sorted((project / "Assets").rglob("*.unity"))
    for f in files:
        objs = _load(f)
        names = {fid: b.get("m_Name", "") for t, fid, b in objs if t == "GameObject"}
        source = "levels/*" if level_like.match(f.stem) else f.stem
        for t, fid, b in objs:
            kind = ("body" if t in BODY else "collider" if COLLIDER.match(t) else "joint" if JOINT.search(t)
                    else "effector" if EFFECTOR.search(t) else None)
            if kind:
                counts[t] += 1
                fields = _fields(b)
                mref = (b.get("m_Material") or {}).get("guid") if isinstance(b.get("m_Material"), dict) else None
                if mref:
                    fields["m_Material"] = mats.get(mref, mref[:8])
                obj = names.get((b.get("m_GameObject") or {}).get("fileID"), "?")
                obj = re.sub(r"\s*\(\d+\)$", "", obj)  # "Cat (12)" → "Cat"
                # group by identical configuration, whatever the object is called (Box01, Box02… fragments)
                key = (t, json.dumps(fields, sort_keys=True))
                g = groups.setdefault(key, {"component": t, "kind": kind, "fields": fields, "count": 0,
                                            "sources": Counter(), "objects": Counter()})
                g["count"] += 1
                g["sources"][source] += 1
                g["objects"][re.sub(r"[\s_-]*\d+$", "", obj) or obj] += 1
            elif t == "MonoBehaviour":
                script = script_names.get((b.get("m_Script") or {}).get("guid"), "")
                if not script:
                    continue
                for k, v in b.items():
                    if str(k).startswith("m_") or not PHYS_KEY.search(str(k)):
                        continue
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        script_params[f"{script}.{k}"].add(round(float(v), 5))
                        where_params[f"{script}.{k}"].add(source)
                    elif isinstance(v, dict) and {"x", "y"} <= set(v):
                        script_params[f"{script}.{k}"].add(json.dumps(_plain(v)))
                        where_params[f"{script}.{k}"].add(source)
    profiles = []
    for g in sorted(groups.values(), key=lambda g: (g["kind"], -g["count"])):
        src, objs = g.pop("sources"), g.pop("objects")
        g["source"] = ", ".join(s for s, _ in src.most_common(3)) + (f" +{len(src) - 3}" if len(src) > 3 else "")
        g["object"] = ", ".join(o for o, _ in objs.most_common(3)) + (f" +{len(objs) - 3}" if len(objs) > 3 else "")
        g["files"] = [s for s, _ in src.most_common(5)]
        profiles.append(g)
    params = [{"param": k, "values": sorted(map(str, v))[:8], "where": sorted(where_params[k])[:5]}
              for k, v in sorted(script_params.items())]
    return {"counts": dict(counts), "profiles": profiles, "script_params": params}


def code_fields(ws: Path) -> list[dict]:
    """Physics-named fields of the game's recovered classes: values assigned in code are lost in IL2CPP, so these
    are the ones to measure from video (motion.json) or ask about."""
    cm = ws / "code" / "code_map.json"
    if not cm.exists():
        return []
    try:
        classes = json.loads(cm.read_text(encoding="utf-8")).get("game_classes", [])
    except ValueError:
        return []
    out = []
    for c in classes:
        if (c.get("assembly") != "Assembly-CSharp.dll" or re.match(r"(I2|Tabtale|MirzaBeig|TTPlugins)", c.get("namespace") or "")
                or re.search(r"(Demo|Example|Sample|Test|Editor)", c["name"])):  # bundled plugin demos, not the game
            continue
        for fld in c.get("fields", []):
            if fld.get("type") in UI_TYPES:
                continue
            if PHYS_KEY.search(fld.get("name", "")) or fld.get("type") in ("Rigidbody2D", "Rigidbody", "PhysicsMaterial2D"):
                out.append({"class": c["name"], "field": fld["name"], "type": fld.get("type"),
                            "static": fld.get("static"), "const": fld.get("const")})
    return out[:200]


def derived(prof: dict) -> list[str]:
    """Plain consequences of the settings, to check a rebuild against video (not values to put in code)."""
    out = []
    g = ((prof.get("settings") or {}).get("physics2d") or {}).get("m_Gravity") or {}
    dt = ((prof.get("settings") or {}).get("time") or {}).get("Fixed Timestep")
    if dt:
        out.append(f"Physics bước cố định {dt} s → {round(1 / float(dt))} lần/giây")
    gy = g.get("y") if isinstance(g, dict) else None
    g3 = ((prof.get("settings") or {}).get("physics3d") or {}).get("m_Gravity") or {}
    if isinstance(g3, dict) and g3.get("y") not in (None, -9.81):
        out.append(f"Gravity 3D đã chỉnh: {g3.get('y')} (mặc định Unity -9.81) → vật rơi nhanh gấp {round(abs(float(g3['y'])) / 9.81, 2)} lần")
    for k3, label in (("m_DefaultSolverIterations", "solver iterations"), ("m_DefaultSolverVelocityIterations", "velocity iterations"),
                      ("m_DefaultMaxAngularSpeed", "max angular speed")):
        v3 = ((prof.get("settings") or {}).get("physics3d") or {}).get(k3)
        if v3 is not None and v3 not in (6, 1, 7):
            out.append(f"Physics 3D {label} = {v3} (khác mặc định Unity): va chạm/xếp chồng ổn định hơn, phải giữ nguyên")
    for p in prof.get("profiles", []):
        if p["component"] == "Rigidbody2D" and gy is not None:
            gs = p["fields"].get("m_GravityScale", 1)
            drag = p["fields"].get("m_LinearDrag", 0) or 0
            line = f"{p['source']}/{p['object']} (x{p['count']}): gia tốc rơi {round(float(gy) * float(gs), 3)} unit/s²"
            if drag:
                line += f", vận tốc rơi tối đa ≈ {round(abs(float(gy) * float(gs)) / float(drag), 2)} unit/s (drag {drag})"
            out.append(line)
    return out[:20]


def build_physics_profile(ws: Path, log=print) -> dict:
    ws = Path(ws)
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return {"skipped": "no Unity project"}
    from .digest import script_guid_map
    prof = {"settings": settings(project), "materials": materials(project)}
    prof.update(scan(project, script_guid_map(project)))
    used = {re.sub(r"\(Clone\)$", "", g["object"]) for g in prof["profiles"]} | {x["param"].split(".")[0] for x in prof["script_params"]}
    # classes that sit on the game's own physics objects first (ItemContainer, Item…), plugin helpers last
    prof["code_fields"] = sorted(code_fields(ws), key=lambda c: (c["class"] not in used, c["type"] not in ("Rigidbody2D", "float", "Vector2")))
    prof["derived"] = derived(prof)
    (ws / "physics.json").write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    (ws / "physics.md").write_text(to_markdown(prof), encoding="utf-8")
    log(f"      physics: {sum(prof['counts'].values())} thành phần, {len(prof['profiles'])} cấu hình, "
        f"{len(prof['materials'])} vật liệu")
    return {"components": sum(prof["counts"].values()), "profiles": len(prof["profiles"])}


def _fmt(fields: dict) -> str:
    return ", ".join(f"{k.removeprefix('m_')}={json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v}"
                     for k, v in fields.items())


def to_markdown(p: dict) -> str:
    L = ["# Physics gốc (bóc từ dữ liệu serialized, copy y nguyên)", "",
         "Đây là phần game feel do mô phỏng vật lý quyết định: rơi, trượt, va chạm, nảy, lực hút/đẩy. Giữ đúng từng giá trị;",
         "không chỉnh gravity/drag/mass/timestep cho 'mượt hơn'. Prefab/scene gốc phải giữ nguyên các component này.", ""]
    for key, title in (("physics2d", "Physics 2D (Project Settings)"), ("time", "Thời gian (TimeManager)"),
                       ("physics3d", "Physics 3D (Project Settings)")):
        s = (p.get("settings") or {}).get(key)
        if s:
            L += [f"## {title}", _fmt(s), ""]
    if p.get("materials"):
        L += ["## Vật liệu physics"] + [f"- `{m['name']}` ({m['type']}): " + _fmt({k: v for k, v in m.items()
                                        if k not in ("name", "type", "file")}) for m in p["materials"]] + [""]
    if p.get("counts"):
        L += ["## Số component", ", ".join(f"{k} {v}" for k, v in sorted(p["counts"].items(), key=lambda kv: -kv[1])), ""]
    for kind, title in (("body", "Rigidbody"), ("collider", "Collider"), ("joint", "Joint"), ("effector", "Effector / lực")):
        rows = [x for x in p.get("profiles", []) if x["kind"] == kind]
        if rows:
            L += [f"## {title} (cấu hình giống nhau gộp lại)"]
            L += [f"- {r['source']}/`{r['object']}` {r['component']} x{r['count']}: {_fmt(r['fields'])}" for r in rows[:40]]
            if len(rows) > 40:
                L.append(f"- … còn {len(rows) - 40} cấu hình (physics.json)")
            L.append("")
    if p.get("script_params"):
        L += ["## Thông số physics trên script (serialized)"]
        L += [f"- `{s['param']}` = {', '.join(s['values'])} ({', '.join(s['where'][:3])})" for s in p["script_params"][:60]] + [""]
    if p.get("code_fields"):
        L += ["## Field physics trong code (giá trị gán bằng code đã mất khi IL2CPP: đo từ video, xem motion.md)"]
        L += [f"- `{c['class']}.{c['field']}`: {c['type']}{' (const)' if c.get('const') else ''}" for c in p["code_fields"][:60]] + [""]
    if p.get("derived"):
        L += ["## Hệ quả để đối chiếu với video (không phải số để code)"] + [f"- {d}" for d in p["derived"]] + [""]
    return "\n".join(L)


def compare(ws: Path, build_project: Path) -> dict:
    """Every physics value of the original vs the build: settings, materials, grouped component configs."""
    orig = json.loads((Path(ws) / "physics.json").read_text(encoding="utf-8")) if (Path(ws) / "physics.json").exists() else None
    if not orig or not build_project.is_dir():
        return {"known": 0, "preserved": 0, "rows": []}
    from .digest import script_guid_map
    now = {"settings": settings(build_project), "materials": materials(build_project)}
    now.update(scan(build_project, script_guid_map(build_project)))
    rows = []
    for sec, vals in (orig.get("settings") or {}).items():
        for k, v in vals.items():
            b = ((now["settings"].get(sec) or {}).get(k))
            rows.append({"param": f"{sec}.{k}", "original": v, "now": b, "ok": b == v})
    nm = {m["name"]: m for m in now["materials"]}
    for m in orig.get("materials", []):
        for k, v in m.items():
            if k in ("name", "type", "file"):
                continue
            b = (nm.get(m["name"]) or {}).get(k)
            rows.append({"param": f"material {m['name']}.{k}", "original": v, "now": b, "ok": b == v})
    have = {(g["component"], json.dumps(g["fields"], sort_keys=True)): g["count"] for g in now["profiles"]}
    for g in orig.get("profiles", []):
        k = (g["component"], json.dumps(g["fields"], sort_keys=True))
        n = have.get(k, 0)
        rows.append({"param": f"{g['source']}/{g['object']} {g['component']}", "original": f"x{g['count']}: {_fmt(g['fields'])[:160]}",
                     "now": f"x{n}" if n else "khác hoặc mất", "ok": n >= g["count"]})
    return {"known": len(rows), "preserved": sum(r["ok"] for r in rows), "rows": rows}
