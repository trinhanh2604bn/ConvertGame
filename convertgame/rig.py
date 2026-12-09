"""Rigged objects: SkinnedMeshRenderer + bone hierarchy + Animator clips → skinned, animated GLB (+ FBX via Blender).

layerpack/rigs/<Name>/
  model.glb     mesh in bind pose with JOINTS_0/WEIGHTS_0, skin (inverse bind matrices from the mesh's bind poses),
                every transform under the object as a node, one glTF animation per AnimationClip the Animator uses
  model.fbx     same through Blender (armature + baked actions)
  rig.json      bones (path, parent, local TRS as in Unity), skin per mesh, Animator controller states (speed,
                default), clips (length, sample rate, loop, curves per bone, float curves, events), reskin rules

Unity → glTF: mirror X (positions, translations; quaternion (x,y,z,w) → (x,-y,-z,w); matrices S·M·S). Curves are
sampled at the clip's sample rate with Unity's Hermite tangents and written as LINEAR keys.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

S = np.diag([-1.0, 1.0, 1.0, 1.0])
EULER_ORDERS = {0: "XYZ", 1: "XZY", 2: "YZX", 3: "YXZ", 4: "ZXY", 5: "ZYX"}  # letters = order the axes are applied


def _f(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _vec(d, keys) -> list[float]:
    d = d or {}
    return [_f(d.get(k), 1.0 if k == "w" else 0.0) for k in keys]


def _mirror_q(q) -> list[float]:
    x, y, z, w = q
    return [x, -y, -z, w]


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz])


def euler_to_quat(e, order: int = 4) -> np.ndarray:
    """Unity euler degrees → quaternion (x,y,z,w). Default order 4 (ZXY): Z applied first, then X, then Y."""
    rx, ry, rz = (np.radians(v) / 2 for v in e)
    q = {"X": np.array([np.sin(rx), 0, 0, np.cos(rx)]), "Y": np.array([0, np.sin(ry), 0, np.cos(ry)]),
         "Z": np.array([0, 0, np.sin(rz), np.cos(rz)])}
    seq = EULER_ORDERS.get(order, "ZXY")
    out = np.array([0, 0, 0, 1.0])
    for ax in seq:  # first applied ends up right-most
        out = _qmul(q[ax], out)
    return out / np.linalg.norm(out)


# ------------------------------------------------------------------ curves
def hermite(keys: list[dict], t: float, dim: int) -> np.ndarray:
    """Evaluate a Unity AnimationCurve (vector keys, Hermite tangents, clamp outside)."""
    if not keys:
        return np.zeros(dim)
    if t <= keys[0]["time"]:
        return keys[0]["value"].copy()
    if t >= keys[-1]["time"]:
        return keys[-1]["value"].copy()
    for a, b in zip(keys, keys[1:]):
        if a["time"] <= t <= b["time"]:
            dt = b["time"] - a["time"]
            if dt <= 0:
                return b["value"].copy()
            s = (t - a["time"]) / dt
            h00, h10, h01, h11 = 2 * s**3 - 3 * s**2 + 1, s**3 - 2 * s**2 + s, -2 * s**3 + 3 * s**2, s**3 - s**2
            m0, m1 = a["out"] * dt, b["in"] * dt
            out = h00 * a["value"] + h10 * m0 + h01 * b["value"] + h11 * m1
            step = ~np.isfinite(a["out"]) | ~np.isfinite(b["in"])  # infinite tangent = constant (stepped) key
            out[step] = a["value"][step]
            return out
    return keys[-1]["value"].copy()


def _keys(curve: dict, comps: str) -> list[dict]:
    out = []
    for k in (curve or {}).get("m_Curve") or []:
        if not isinstance(k, dict):
            continue
        out.append({"time": _f(k.get("time")), "value": np.array(_vec(k.get("value"), comps)),
                    "in": np.array(_vec(k.get("inSlope"), comps)), "out": np.array(_vec(k.get("outSlope"), comps))})
    return sorted(out, key=lambda k: k["time"])


def read_clip(path: Path) -> dict:
    from .physics import _load
    body = next((b for t, _, b in _load(path) if t == "AnimationClip"), {})
    st = body.get("m_AnimationClipSettings") or {}
    clip = {"name": body.get("m_Name") or path.stem, "file": path.name, "sample_rate": _f(body.get("m_SampleRate"), 60),
            "start": _f(st.get("m_StartTime")), "stop": _f(st.get("m_StopTime")), "loop": bool(st.get("m_LoopTime", 0)),
            "legacy": bool(body.get("m_Legacy", 0)), "curves": [], "float_curves": [], "events": []}
    for field, kind, comps in (("m_PositionCurves", "translation", "xyz"), ("m_RotationCurves", "rotation", "xyzw"),
                               ("m_EulerCurves", "euler", "xyz"), ("m_ScaleCurves", "scale", "xyz")):
        for c in body.get(field) or []:
            if isinstance(c, dict):
                cv = c.get("curve") or {}
                clip["curves"].append({"path": str(c.get("path") or ""), "kind": kind, "keys": _keys(cv, comps),
                                       "order": int(cv.get("m_RotationOrder", 4) or 4)})
    for c in body.get("m_FloatCurves") or []:
        if isinstance(c, dict):
            ks = [{"time": _f(k.get("time")), "value": _f(k.get("value"))} for k in (c.get("curve") or {}).get("m_Curve") or []
                  if isinstance(k, dict)]
            clip["float_curves"].append({"path": str(c.get("path") or ""), "attribute": c.get("attribute"),
                                         "class_id": c.get("classID"), "keys": ks})
    for e in body.get("m_Events") or []:
        if isinstance(e, dict):
            clip["events"].append({"time": _f(e.get("time")), "function": e.get("functionName"), "data": e.get("data")})
    if clip["stop"] <= clip["start"]:
        clip["stop"] = max([k["time"] for c in clip["curves"] for k in c["keys"]] or [0])
    return clip


def sample_clip(clip: dict) -> list[dict]:
    """[{path, kind: translation|rotation|scale, times, values (Unity space)}] sampled at the clip's rate."""
    rate = clip["sample_rate"] or 60
    n = max(int(round((clip["stop"] - clip["start"]) * rate)) + 1, 1)
    times = clip["start"] + np.arange(n) / rate
    if n > 1:
        times[-1] = clip["stop"]
    out = []
    for c in clip["curves"]:
        if not c["keys"]:
            continue
        dim = 4 if c["kind"] == "rotation" else 3
        vals = np.array([hermite(c["keys"], t, dim) for t in times])
        kind = c["kind"]
        if kind == "euler":
            vals = np.array([euler_to_quat(v, c["order"]) for v in vals])
            kind = "rotation"
        elif kind == "rotation":
            vals = vals / np.maximum(np.linalg.norm(vals, axis=1, keepdims=True), 1e-9)
        out.append({"path": c["path"], "kind": kind, "times": times - clip["start"], "values": vals})
    return out


# ------------------------------------------------------------------ GLB patching
def _glb_read(b: bytes) -> tuple[dict, bytearray]:
    jl = struct.unpack_from("<I", b, 12)[0]
    js = json.loads(b[20:20 + jl])
    off = 20 + jl
    bl = struct.unpack_from("<I", b, off)[0] if off < len(b) else 0
    return js, bytearray(b[off + 8: off + 8 + bl])


def _glb_write(js: dict, bin_: bytearray) -> bytes:
    while len(bin_) % 4:
        bin_.append(0)
    js["buffers"] = [{"byteLength": len(bin_)}]
    data = json.dumps(js, separators=(",", ":")).encode()
    data += b" " * (-len(data) % 4)
    body = struct.pack("<II", len(data), 0x4E4F534A) + data + struct.pack("<II", len(bin_), 0x004E4942) + bytes(bin_)
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


class _Acc:
    def __init__(self, js: dict, bin_: bytearray):
        self.js, self.bin = js, bin_

    def add(self, arr: np.ndarray, typ: str, ctype: int, minmax=False, target=None) -> int:
        while len(self.bin) % 4:
            self.bin.append(0)
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": arr.nbytes}
        if target:
            v["target"] = target
        self.js["bufferViews"].append(v)
        self.bin.extend(arr.tobytes())
        a = {"bufferView": len(self.js["bufferViews"]) - 1, "componentType": ctype, "count": len(arr), "type": typ}
        if minmax:
            a["min"] = np.atleast_1d(arr.min(axis=0)).tolist()
            a["max"] = np.atleast_1d(arr.max(axis=0)).tolist()
        self.js["accessors"].append(a)
        return len(self.js["accessors"]) - 1


# ------------------------------------------------------------------ build
def _subtree(tree: dict, root_go) -> list[int]:
    """Transform fileIDs under root (root first, children in m_Children order)."""
    out, stack = [], [tree["tr_of_go"].get(root_go)]
    while stack:
        tid = stack.pop(0)
        if not tid or tid not in tree["by_id"] or tid in out:
            continue
        out.append(tid)
        stack[:0] = [(c or {}).get("fileID") for c in tree["by_id"][tid][1].get("m_Children") or []]
    return out


def _resolve(tree: dict, base_tid, path: str):
    tid = base_tid
    for name in [p for p in path.split("/") if p]:
        nxt = None
        for c in tree["by_id"][tid][1].get("m_Children") or []:
            cid = (c or {}).get("fileID")
            if tree["names"].get(tree["go_of_tr"].get(cid)) == name:
                nxt = cid
                break
        if nxt is None:
            return None
        tid = nxt
    return tid


def _controller(project: Path, guid: str | None, clip_files: dict) -> dict | None:
    from .models import _g, _guid
    from .physics import _load
    if not guid:
        return None
    f = next((m.with_suffix("") for m in (project / "Assets").rglob("*.controller.meta") if _guid(m) == guid), None)
    if not f:
        return None
    objs = _load(f)
    states, default = [], None
    for t, fid, b in objs:
        if t == "AnimatorStateMachine":
            default = (b.get("m_DefaultState") or {}).get("fileID")
    for t, fid, b in objs:
        if t == "AnimatorState":
            g = _g((b.get("m_Motion") or {}).get("guid"))
            states.append({"name": b.get("m_Name"), "speed": _f(b.get("m_Speed"), 1), "default": fid == default,
                           "clip": clip_files[g].stem if g in clip_files else None, "clip_guid": g,
                           "transitions": len(b.get("m_Transitions") or [])})
    params = [{"name": p.get("m_Name"), "type": p.get("m_Type")} for t, _, b in objs if t == "AnimatorController"
              for p in b.get("m_AnimatorParameters") or [] if isinstance(p, dict)]
    return {"name": f.stem, "file": f.relative_to(project).as_posix(), "states": states, "parameters": params}


def build_rigs(project: Path, root: Path, idx: dict, log=print, mat_loader=None) -> list[dict]:
    """Write layerpack/rigs/<Name>/ for every SkinnedMeshRenderer (prefabs and scenes). Returns jobs/rows."""
    from . import models
    from .extractors.ripper_media import mesh_arrays
    from .layerpack import _safe
    from .models import _g
    from .physics import load_cached
    from .ui2d import _path, _root_of, _tree
    clip_files = {}
    for meta in (project / "Assets").rglob("*.anim.meta"):
        g = models._guid(meta)
        if g:
            clip_files[g] = meta.with_suffix("")
    clip_cache: dict = {}
    mat_cache: dict = {}
    load_mat = mat_loader or models.material
    rows = []
    files = sorted((project / "Assets").rglob("*.prefab")) + sorted((project / "Assets").rglob("*.unity"))
    for f in files:
        try:
            if "\nSkinnedMeshRenderer:" not in f.read_text(encoding="utf-8", errors="replace"):
                continue
            tree = _tree(load_cached(f))
        except Exception as e:  # noqa: BLE001
            log(f"      rig {f.stem}: lỗi {e}")
            continue
        smrs = [(go, b) for go, cs in tree["comps"].items() for t, _, b in cs if t == "SkinnedMeshRenderer" and b.get("m_Bones")]
        by_root: dict = {}
        for go, b in smrs:
            by_root.setdefault(_root_of(tree, go), []).append((go, b))
        for rg, items in by_root.items():
            rname = tree["names"].get(rg) or str(rg)
            name = _safe(f"{f.stem}__{rname}" if f.suffix == ".unity" else f.stem)
            try:
                rows.append(_build_one(project, root, idx, tree, rg, name, f, items, clip_files, clip_cache, mat_cache,
                                       load_mat, mesh_arrays, _path, _g))
            except Exception as e:  # noqa: BLE001 - one odd rig must not stop the pack
                log(f"      rig {name}: lỗi {e}")
    log(f"      rig: {len(rows)} đối tượng có xương, {sum(len(r['clips']) for r in rows)} clip")
    return rows


def _build_one(project, root, idx, tree, rg, name, f, items, clip_files, clip_cache, mat_cache, load_mat,
               mesh_arrays, _path, _g) -> dict:
    from . import models
    tids = _subtree(tree, rg)
    node_of = {tid: i for i, tid in enumerate(tids)}
    nodes, bones_doc = [], []
    for tid in tids:
        t = tree["by_id"][tid][1]
        go = tree["go_of_tr"].get(tid)
        p, q, s = _vec(t.get("m_LocalPosition"), "xyz"), _vec(t.get("m_LocalRotation"), "xyzw"), _vec(t.get("m_LocalScale"), "xyz")
        n = {"name": tree["names"].get(go) or str(go), "translation": [-p[0], p[1], p[2]], "rotation": _mirror_q(q), "scale": s}
        kids = [node_of[(c or {}).get("fileID")] for c in t.get("m_Children") or [] if (c or {}).get("fileID") in node_of]
        if kids:
            n["children"] = kids
        nodes.append(n)
        bones_doc.append({"node": node_of[tid], "name": n["name"], "path": _path(tree, go),
                          "parent": node_of.get((t.get("m_Father") or {}).get("fileID")),
                          "local_position": p, "local_rotation": q, "local_scale": s,
                          "active": tree["active"].get(go, True)})
    parts_all, skins_doc, prims_skin = [], [], []
    for go, b in items:
        mg = models._mesh_ref(b.get("m_Mesh"))
        arr = mesh_arrays(idx["mesh"][mg]) if mg in idx["mesh"] else None
        if not arr or "skin" not in arr:
            continue
        mats = [_g(m.get("guid")) for m in b.get("m_Materials") or [] if isinstance(m, dict)]
        bones = [(x or {}).get("fileID") for x in b.get("m_Bones") or []]
        joints = [node_of.get(x) for x in bones]
        sk = arr["skin"]
        for k, tri in enumerate(arr["submeshes"]):
            if not len(tri):
                continue
            mgid = mats[min(k, len(mats) - 1)] if mats else None
            if mgid not in mat_cache:
                mat_cache[mgid] = (load_mat(idx["mat"][mgid], idx["tex"]) if mgid in idx["mat"]
                                   else {"name": "default", "texture": None, "color": [.8, .8, .8, 1]})
            parts_all.append({"positions": arr["positions"], "normals": arr["normals"], "uvs": arr["uvs"],
                              "indices": np.asarray(tri, np.uint32), "material": mat_cache[mgid],
                              "colors": arr.get("colors"), "uvs1": arr.get("uvs1"), "node": go, "mesh": arr.get("name")})
            prims_skin.append((len(skins_doc), sk))
        skins_doc.append({"renderer": _path(tree, go), "mesh": arr.get("name"), "node": node_of.get(tree["tr_of_go"].get(go)),
                          "joints": joints, "bones": [tree["names"].get(tree["go_of_tr"].get(x)) for x in bones],
                          "root_bone": tree["names"].get(tree["go_of_tr"].get((b.get("m_RootBone") or {}).get("fileID"))),
                          "bind_poses": sk["bind_poses"].round(6).tolist(),
                          "max_influences": int((sk["weights"] > 0).sum(1).max()) if len(sk["weights"]) else 0,
                          "vertices": len(arr["positions"]), "_sk": sk, "_root": (b.get("m_RootBone") or {}).get("fileID")})
    if not parts_all:
        raise ValueError("không đọc được mesh có skin")
    glb = models.to_glb(parts_all, extras={"convertgame": {"schema": 1, "rig": name}})
    js, bin_ = _glb_read(glb)
    acc = _Acc(js, bin_)
    js["skins"] = []
    for si, sd in enumerate(skins_doc):
        sk = sd["_sk"]
        if None in sd["joints"]:
            raise ValueError("xương nằm ngoài cây đối tượng")
        ibm = np.array([(S @ m @ S).T.reshape(-1) for m in sk["bind_poses"]], np.float32)
        js["skins"].append({"name": sd["mesh"], "joints": sd["joints"], "inverseBindMatrices": acc.add(ibm, "MAT4", 5126),
                            **({"skeleton": node_of[sd["_root"]]} if sd["_root"] in node_of else {})})
    prims = js["meshes"][0]["primitives"]
    for prim, (si, sk) in zip(prims, prims_skin):
        w = sk["weights"].astype(np.float32)
        tot = w.sum(1, keepdims=True)
        w = np.where(tot > 0, w / np.maximum(tot, 1e-9), np.array([1, 0, 0, 0], np.float32))
        j = np.clip(sk["joints"], 0, 65535).astype(np.uint16)
        prim["attributes"]["JOINTS_0"] = acc.add(j, "VEC4", 5123, target=34962)
        prim["attributes"]["WEIGHTS_0"] = acc.add(w.astype(np.float32), "VEC4", 5126, target=34962)
    # one mesh per skin would be cleaner; the pack has one skinned renderer per object in practice
    mesh_node = skins_doc[0]["node"]
    if mesh_node is None:
        nodes.append({"name": "mesh"})
        mesh_node = len(nodes) - 1
        nodes[0].setdefault("children", []).append(mesh_node)
    nodes[mesh_node]["mesh"] = 0
    nodes[mesh_node]["skin"] = 0
    js["nodes"], js["scenes"] = nodes, [{"nodes": [0]}]
    # Animator → clips
    anim_go = None
    for go in [tree["go_of_tr"].get(t) for t in tids]:
        if any(t == "Animator" for t, _, _ in tree["comps"].get(go, [])):
            anim_go = go
            break
    animator = None
    clips_doc, js["animations"] = [], []
    if anim_go is not None:
        ab = next(b for t, _, b in tree["comps"][anim_go] if t == "Animator")
        animator = {"node": _path(tree, anim_go), "controller": None, "apply_root_motion": bool(ab.get("m_ApplyRootMotion", 0)),
                    "culling_mode": ab.get("m_CullingMode"), "update_mode": ab.get("m_UpdateMode")}
        animator["controller"] = _controller(project, _g((ab.get("m_Controller") or {}).get("guid")), clip_files)
        guids = []
        for st in (animator["controller"] or {}).get("states") or []:
            if st["clip_guid"] in clip_files and st["clip_guid"] not in guids:
                guids.append(st["clip_guid"])
        base = tree["tr_of_go"].get(anim_go)
        for g in guids:
            if g not in clip_cache:
                clip_cache[g] = read_clip(clip_files[g])
            clip = clip_cache[g]
            samplers, channels, unbound = [], [], []
            for c in sample_clip(clip):
                tid = _resolve(tree, base, c["path"])
                if tid not in node_of:
                    unbound.append(c["path"])
                    continue
                v = c["values"].astype(np.float32).copy()
                if c["kind"] == "translation":
                    v[:, 0] *= -1
                elif c["kind"] == "rotation":
                    v[:, 1] *= -1
                    v[:, 2] *= -1
                ti = acc.add(c["times"].astype(np.float32).reshape(-1, 1), "SCALAR", 5126, minmax=True)
                vi = acc.add(v, "VEC4" if c["kind"] == "rotation" else "VEC3", 5126)
                samplers.append({"input": ti, "output": vi, "interpolation": "LINEAR"})
                channels.append({"sampler": len(samplers) - 1, "target": {"node": node_of[tid], "path": c["kind"]}})
            if channels:
                js["animations"].append({"name": clip["name"], "samplers": samplers, "channels": channels})
            clips_doc.append({"name": clip["name"], "file": clip["file"], "length": round(clip["stop"] - clip["start"], 5),
                              "sample_rate": clip["sample_rate"], "loop": clip["loop"],
                              "states": [s["name"] for s in animator["controller"]["states"] if s["clip_guid"] == g],
                              "curves": [{"path": c["path"], "kind": c["kind"], "keys": len(c["keys"]),
                                          "values": [k["value"].round(5).tolist() for k in c["keys"]][:16],
                                          "times": [round(k["time"], 5) for k in c["keys"]][:16]} for c in clip["curves"]],
                              "float_curves": clip["float_curves"], "events": clip["events"],
                              "unbound_paths": unbound, "in_glb": bool(channels)})
    if not js["animations"]:
        js.pop("animations")
    out = root / "rigs" / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "model.glb").write_bytes(_glb_write(js, acc.bin))
    try:  # reference render in bind pose (mesh space)
        models.render(parts_all).save(out / "preview.png")
    except Exception:  # noqa: BLE001
        pass
    for sd in skins_doc:
        sd.pop("_sk", None)
        sd.pop("_root", None)
    doc = {"schema": 1, "rig": name, "source": f.relative_to(project).as_posix(), "root": tree["names"].get(rg),
           "bones": bones_doc, "skins": skins_doc, "animator": animator, "clips": clips_doc,
           "materials": sorted({p["material"].get("name") for p in parts_all if p["material"].get("name")}),
           "files": {"glb": f"rigs/{name}/model.glb", "fbx": f"rigs/{name}/model.fbx", "preview": f"rigs/{name}/preview.png"},
           "reskin": {"may_change": ["texture/material (giữ UV)", "hình mesh nếu skin weights được làm lại theo đúng xương"],
                      "must_keep": ["tên + cây xương + bind pose (animation và code bám theo đường dẫn tên xương)",
                                    "tên clip, độ dài, state + speed của Animator (nhịp bắn gắn gameplay)",
                                    "pivot và kích thước tổng thể"],
                      "notes": ["Clip được lấy mẫu theo sample_rate với tiếp tuyến Hermite của Unity, ghi LINEAR vào glTF.",
                                "Mesh ở bind pose (không gian mesh): node của SkinnedMeshRenderer bị glTF bỏ qua transform.",
                                "State speed (ví dụ 10000 = nhảy tức thì) nằm ở animator.controller.states, không nằm trong GLB."]}}
    (out / "rig.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return {"name": name, "source": doc["source"], "bones": len(bones_doc), "skins": len(skins_doc),
            "clips": [c["name"] for c in clips_doc], "animations_in_glb": len(js.get("animations") or []),
            "file": f"rigs/{name}/rig.json", "glb": out / "model.glb", "fbx": out / "model.fbx", "parts": parts_all}

