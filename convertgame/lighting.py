"""Scene lighting and render setup of a ripped Unity project (what the materials are lit by).

Per scene (.unity): RenderSettings (ambient mode + sky/equator/ground colours, fog, skybox, reflections), lightmap
settings + how many renderers are lightmapped, every Light (type, colour, intensity, range, spot angle, shadows, world
rotation) and every Camera (clear flags, background, projection). Project-wide: the render pipeline asset (URP) from
GraphicsSettings / QualitySettings with its scalar settings. Values are copied from the YAML, not interpreted.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

LIGHT_TYPES = {0: "spot", 1: "directional", 2: "point", 3: "area", 4: "disc"}
AMBIENT_MODES = {0: "skybox", 1: "trilight (sky/equator/ground gradient)", 3: "flat colour", 4: "custom"}
FOG_MODES = {1: "linear", 2: "exponential", 3: "exponential squared"}
CLEAR_FLAGS = {1: "skybox", 2: "solid colour", 3: "depth only", 4: "nothing"}


def _rgba(c) -> list[float]:
    c = c or {}
    return [round(float(c.get(k, 0)), 5) for k in "rgba"]


def _q(t: dict) -> np.ndarray:
    r = t.get("m_LocalRotation") or {}
    return np.array([float(r.get(k, d)) for k, d in (("x", 0), ("y", 0), ("z", 0), ("w", 1))])


def _qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    av, aw, bv, bw = a[:3], a[3], b[:3], b[3]
    return np.r_[aw * bv + bw * av + np.cross(av, bv), aw * bw - av @ bv]


def _euler(q: np.ndarray) -> list[float]:
    """Quaternion → Unity-style euler (degrees, ZXY order) for humans reading the JSON."""
    x, y, z, w = q
    sinx = 2 * (w * x - y * z)
    ex = np.degrees(np.arcsin(np.clip(sinx, -1, 1)))
    ey = np.degrees(np.arctan2(2 * (w * y + x * z), 1 - 2 * (x * x + y * y)))
    ez = np.degrees(np.arctan2(2 * (w * z + x * y), 1 - 2 * (x * x + z * z)))
    return [round(float(v) % 360, 2) for v in (ex, ey, ez)]


def _scalars(body: dict, skip=("m_GameObject", "m_Script", "m_ObjectHideFlags", "m_CorrespondingSourceObject",
                                "m_PrefabInstance", "m_PrefabAsset", "m_EditorHideFlags", "m_EditorClassIdentifier")) -> dict:
    from .physics import _plain
    out = {}
    for k, v in body.items():
        if k in skip:
            continue
        if isinstance(v, (int, float, str, bool)) or (isinstance(v, dict) and len(v) <= 4):
            out[k] = _plain(v)
    return out


def scene_lighting(scene: Path, mats: dict | None = None) -> dict:
    from .models import _g
    from .physics import load_cached
    objs = load_cached(scene)
    by_id = {fid: (t, b) for t, fid, b in objs}
    names = {fid: b.get("m_Name") for t, fid, b in objs if t == "GameObject"}
    tr_of_go = {(b.get("m_GameObject") or {}).get("fileID"): fid for t, fid, b in objs if t in ("Transform", "RectTransform")}

    def world_rot(go) -> np.ndarray:
        q, tid, seen = np.array([0, 0, 0, 1.0]), tr_of_go.get(go), set()
        while tid and tid in by_id and tid not in seen:
            seen.add(tid)
            t = by_id[tid][1]
            q = _qmul(_q(t), q)
            tid = (t.get("m_Father") or {}).get("fileID")
        return q / max(np.linalg.norm(q), 1e-9)

    out = {"scene": scene.stem, "file": scene.name, "render_settings": {}, "lightmaps": {}, "lights": [], "cameras": []}
    lightmapped = 0
    for t, fid, b in objs:
        if t == "RenderSettings":
            rs = _scalars(b)
            rs["ambient_mode_name"] = AMBIENT_MODES.get(b.get("m_AmbientMode"), b.get("m_AmbientMode"))
            rs["fog_mode_name"] = FOG_MODES.get(b.get("m_FogMode"), b.get("m_FogMode"))
            for k in ("m_AmbientSkyColor", "m_AmbientEquatorColor", "m_AmbientGroundColor", "m_FogColor", "m_SubtractiveShadowColor"):
                if k in b:
                    rs[k] = _rgba(b[k])
            sky = b.get("m_SkyboxMaterial") or {}
            g = _g(sky.get("guid"))
            rs["skybox"] = (mats[g].stem if mats and g in mats else
                            f"builtin:{sky.get('fileID')}" if g and g.startswith("0000000000000000") else g)
            out["render_settings"] = rs
        elif t == "LightmapSettings":
            ls = _scalars(b)
            ld = b.get("m_LightingDataAsset") or {}
            ls["has_lighting_data"] = bool(_g(ld.get("guid")))
            out["lightmaps"] = ls
        elif t in ("MeshRenderer", "SkinnedMeshRenderer") and int(b.get("m_LightmapIndex", 65535) or 65535) < 65534:
            lightmapped += 1
        elif t == "Light":
            go = (b.get("m_GameObject") or {}).get("fileID")
            q = world_rot(go)
            sh = b.get("m_Shadows") or {}
            out["lights"].append({
                "name": names.get(go), "type": LIGHT_TYPES.get(b.get("m_Type"), b.get("m_Type")),
                "enabled": bool(b.get("m_Enabled", 1)), "color": _rgba(b.get("m_Color"))[:3],
                "intensity": float(b.get("m_Intensity", 1)), "range": float(b.get("m_Range", 10)),
                "spot_angle": float(b.get("m_SpotAngle", 30)), "bounce_intensity": float(b.get("m_BounceIntensity", 1)),
                "shadows": {"type": {0: "none", 1: "hard", 2: "soft"}.get(sh.get("m_Type"), sh.get("m_Type")),
                            "strength": float(sh.get("m_Strength", 1))},
                "mode": {4: "realtime", 2: "baked", 1: "mixed"}.get(b.get("m_Lightmapping"), b.get("m_Lightmapping")),
                "rotation": [round(float(v), 6) for v in q], "euler": _euler(q),
                "use_color_temperature": bool(b.get("m_UseColorTemperature", 0)),
                "color_temperature": float(b.get("m_ColorTemperature", 6570))})
        elif t == "Camera":
            go = (b.get("m_GameObject") or {}).get("fileID")
            out["cameras"].append({
                "name": names.get(go), "enabled": bool(b.get("m_Enabled", 1)),
                "clear": CLEAR_FLAGS.get(b.get("m_ClearFlags"), b.get("m_ClearFlags")),
                "background": _rgba(b.get("m_BackGroundColor")), "orthographic": bool(b.get("orthographic", 0)),
                "orthographic_size": float(b.get("orthographic size", 5)), "fov": float(b.get("field of view", 60)),
                "near": float(b.get("near clip plane", 0.3)), "far": float(b.get("far clip plane", 1000)),
                "euler": _euler(world_rot(go))})
    out["lightmaps"]["lightmapped_renderers"] = lightmapped
    return out


def _asset_by_guid(project: Path, guid: str) -> Path | None:
    from .models import _guid
    for meta in (project / "Assets").rglob("*.asset.meta"):
        if _guid(meta) == guid:
            return meta.with_suffix("")
    return None


def pipeline_settings(project: Path) -> dict:
    """Render pipeline asset used by the game (GraphicsSettings, else the current quality level) and its scalars."""
    from .models import _g
    from .physics import _load
    ps = project / "ProjectSettings"
    out: dict = {"pipeline": "built-in", "asset": None, "settings": {}, "quality_levels": []}
    guid = None
    gs = next((b for t, _, b in _load(ps / "GraphicsSettings.asset") if t == "GraphicsSettings"), {})
    guid = _g((gs.get("m_CustomRenderPipeline") or {}).get("guid"))
    qs = next((b for t, _, b in _load(ps / "QualitySettings.asset") if t == "QualitySettings"), {})
    levels = qs.get("m_QualitySettings") or []
    cur = int(qs.get("m_CurrentQuality", 0) or 0)
    for i, q in enumerate(levels if isinstance(levels, list) else []):
        if isinstance(q, dict):
            out["quality_levels"].append({"name": q.get("name"), "current": i == cur,
                                          "pixel_light_count": q.get("pixelLightCount"), "shadows": q.get("shadows"),
                                          "anti_aliasing": q.get("antiAliasing")})
            if i == cur and not guid:
                guid = _g((q.get("customRenderPipeline") or {}).get("guid"))
    if guid:
        f = _asset_by_guid(project, guid)
        out["pipeline"] = "URP (scriptable)"
        if f:
            body = next((b for t, _, b in _load(f) if t == "MonoBehaviour"), {})
            out["asset"] = f.name
            out["settings"] = {k: v for k, v in _scalars(body).items() if not k.startswith("m_Editor")}
    return out


def cubemaps(project: Path) -> list[dict]:
    """Cubemap textures (reflection probes / custom skies) exported by AssetRipper as PNG (textureShape: 2)."""
    from PIL import Image
    out = []
    for meta in sorted((project / "Assets").rglob("*.png.meta")):
        try:
            text = meta.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "textureShape: 2" not in text:
            continue
        f = meta.with_suffix("")
        try:
            with Image.open(f) as im:
                size = list(im.size)
        except OSError:
            continue
        w, h = size
        layout = ("dải dọc 6 mặt" if h == 6 * w else "dải ngang 6 mặt" if w == 6 * h else
                  "cross 4x3" if 3 * w == 4 * h else "equirect 2:1" if w == 2 * h else "không rõ, kiểm tra bằng mắt")
        out.append({"file": str(f), "name": f.stem, "size": size, "layout": layout,
                    "face_order": "+X, -X, +Y, -Y, +Z, -Z (thứ tự mặt cubemap Unity)" if "6 mặt" in layout else None,
                    "face_size": min(w, h) if "6 mặt" in layout else None})
    return out


def capture_lighting(project: Path, mats: dict | None = None) -> dict:
    scenes = sorted((project / "Assets").rglob("*.unity"))
    return {"pipeline": pipeline_settings(project), "scenes": [scene_lighting(s, mats) for s in scenes],
            "not_captured": ["post-processing Volume profiles (chỉ có tên asset nếu cần, chưa phân tích)",
                             "light probes / reflection probes data (binary LightingData.asset)"]}


def main_lights(lighting: dict) -> list[dict]:
    """Enabled lights of the scene with the most lights (the gameplay scene, usually) for the model GLB."""
    scenes = [s for s in lighting.get("scenes") or [] if s["lights"]]
    if not scenes:
        return []
    best = max(scenes, key=lambda s: (len([li for li in s["lights"] if li["enabled"]]), s["scene"].lower() == "gameplay"))
    return [{**li, "name": f"{best['scene']}:{li['name']}"} for li in best["lights"] if li["enabled"]]
