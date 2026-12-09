"""Layer pack: shader/material capture, layer classification, lighting, GLB extensions, pack layout (synthetic data)."""

from __future__ import annotations

import json
import struct

from convertgame import blender, layerpack, lighting, materials, models
from tests.test_models import PREFAB
from tests.test_ripper_audio import _project

SHADER = """Shader "Toony Colors Pro 2/Test Toon"
{
	Properties
	{
		_BaseMap ("Albedo", 2D) = "white" {}
		_BaseColor ("Color", Color) = (1,1,1,1)
		_HColor ("Highlight Color", Color) = (1,1,1,1)
		_SColor ("Shadow Color", Color) = (0.2,0.2,0.2,1)
		_RampThreshold ("Threshold", Range(0.01,1)) = 0.5
		_RampSmoothing ("Smoothing", Range(0.001,1)) = 0.1
		[TCP2HeaderToggle(TCP2_RIM_LIGHTING)] _UseRim ("Rim Lighting", Float) = 0
		_RimColor ("Rim Color", Color) = (1,1,1,0.5)
		[Toggle(TCP2_MATCAP)] _UseMatCap ("MatCap", Float) = 0
		_MatCapTex ("MatCap (RGB)", 2D) = "black" {}
		[Toggle(_EMISSION)] _UseEmission ("Emission", Float) = 0
		[HDR] _EmissionColor ("Emission Color", Color) = (0,0,0,1)
		[ToggleOff(_RECEIVE_SHADOWS_OFF)] _ReceiveShadowsOff ("Receive Shadows", Float) = 1
		[Enum(UnityEngine.Rendering.CullMode)] _Cull ("Cull", Float) = 2
	}
	//DummyShaderTextExporter
	SubShader { Pass { } }
}
"""

MAT = """%YAML 1.1
--- !u!21 &2100000
Material:
  m_Name: CanMat
  m_Shader: {fileID: 4800000, guid: 44444444444444444444444444444444, type: 3}
  m_ValidKeywords:
  - TCP2_RIM_LIGHTING
  m_InvalidKeywords: []
  m_SavedProperties:
    m_TexEnvs:
    - _BaseMap:
        m_Texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
        m_Scale: {x: 2, y: 2}
        m_Offset: {x: 0, y: 0}
    - _MatCapTex:
        m_Texture: {fileID: 0}
    m_Floats:
    - _UseRim: 1
    - _UseMatCap: 0
    - _UseEmission: 0
    - _RampThreshold: 0.6
    - _Cull: 0
    - _MysteryValue: 3
    m_Colors:
    - _BaseColor: {r: 1, g: 0.5, b: 0.5, a: 1}
    - _HColor: {r: 1, g: 1, b: 0.9, a: 1}
    - _SColor: {r: 0.3, g: 0.2, b: 0.4, a: 1}
"""

SCENE = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!104 &2
RenderSettings:
  m_AmbientMode: 1
  m_AmbientSkyColor: {r: 0.5, g: 0.6, b: 0.7, a: 1}
  m_AmbientEquatorColor: {r: 0.4, g: 0.4, b: 0.4, a: 1}
  m_AmbientGroundColor: {r: 0.2, g: 0.2, b: 0.2, a: 1}
  m_Fog: 0
  m_FogMode: 3
--- !u!1 &10
GameObject:
  m_Name: Sun
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_LocalRotation: {x: 0.40821788, y: -0.23456968, z: 0.10938163, w: 0.8754261}
  m_Father: {fileID: 0}
--- !u!108 &12
Light:
  m_GameObject: {fileID: 10}
  m_Enabled: 1
  m_Type: 1
  m_Color: {r: 1, g: 0.95, b: 0.8, a: 1}
  m_Intensity: 1.2
  m_Shadows:
    m_Type: 2
    m_Strength: 0.6
"""


def _game(tmp_path):
    proj = _project(tmp_path)
    a = proj / "Assets"
    (a / "Mesh" / "Tri.asset.meta").write_text("guid: 22222222222222222222222222222222\n", encoding="utf-8")
    (a / "Shader").mkdir()
    (a / "Shader" / "TestToon.shader").write_text(SHADER, encoding="utf-8")
    (a / "Shader" / "TestToon.shader.meta").write_text("guid: 44444444444444444444444444444444\n", encoding="utf-8")
    (a / "Material").mkdir()
    (a / "Material" / "CanMat.mat").write_text(MAT, encoding="utf-8")
    (a / "Material" / "CanMat.mat.meta").write_text("guid: 33333333333333333333333333333333\n", encoding="utf-8")
    (a / "GameObject").mkdir()
    (a / "GameObject" / "Can.prefab").write_text(PREFAB, encoding="utf-8")
    (a / "Scenes").mkdir()
    (a / "Scenes" / "Gameplay.unity").write_text(SCENE, encoding="utf-8")
    return proj


def _gltf(glb: bytes) -> dict:
    n = struct.unpack_from("<I", glb, 12)[0]
    return json.loads(glb[20:20 + n])


def test_parse_shader_keywords_and_stub(tmp_path):
    f = tmp_path / "s.shader"
    f.write_text(SHADER, encoding="utf-8")
    info = materials.parse_shader(f)
    assert info["name"] == "Toony Colors Pro 2/Test Toon" and info["stub"]
    p = {x["name"]: x for x in info["properties"]}
    assert p["_UseRim"]["keyword"] == "TCP2_RIM_LIGHTING"
    assert p["_UseMatCap"]["keyword"] == "TCP2_MATCAP"
    assert p["_ReceiveShadowsOff"].get("inverted")
    assert p["_EmissionColor"].get("hdr")


def test_material_record_and_layers(tmp_path):
    proj = _game(tmp_path)
    idx = models.index(proj)
    rec = materials.read_material(proj / "Assets" / "Material" / "CanMat.mat", idx["tex"], materials.shader_index(proj))
    assert rec["shader"]["name"] == "Toony Colors Pro 2/Test Toon"
    assert rec["textures"]["_BaseMap"]["file"].endswith("Atlas.png") and rec["textures"]["_BaseMap"]["st"][:2] == [2, 2]
    shader = materials.parse_shader(proj / "Assets" / "Shader" / "TestToon.shader")
    res = materials.classify(rec, shader)
    on = {la["id"]: la["enabled"] for la in res["layers"]}
    assert on["base"] and on["shading"] and on["rim"]           # rim: keyword set
    assert on["matcap"] is False and on["emission"] is False   # toggles 0
    assert any(u["name"] == "_MysteryValue" for u in res["unknown"])
    gm = materials.gltf_material(rec, res)
    assert gm["double_sided"] and not gm.get("emissive") and gm["st"]


def test_st_transform_flips_v():
    t = models._st_transform([2, 3, 0.25, 0.1])
    assert t["scale"] == [2, 3] and abs(t["offset"][0] - 0.25) < 1e-9 and abs(t["offset"][1] - (1 - 3 - 0.1)) < 1e-9
    assert models._st_transform([1, 1, 0, 0]) is None


def test_lighting_capture(tmp_path):
    proj = _game(tmp_path)
    light = lighting.capture_lighting(proj)
    sc = light["scenes"][0]
    assert sc["render_settings"]["ambient_mode_name"].startswith("trilight")
    li = sc["lights"][0]
    assert li["type"] == "directional" and li["intensity"] == 1.2 and li["shadows"] == {"type": "soft", "strength": 0.6}
    assert lighting.main_lights(light)[0]["name"] == "Gameplay:Sun"


def test_glb_extensions_and_lights(tmp_path):
    proj = _game(tmp_path)
    idx = models.index(proj)
    parts = models.assemble(proj / "Assets" / "GameObject" / "Can.prefab", idx, {}, {})
    m = parts[0]["material"]
    m.update(st=[2, 2, 0, 0], emissive=[2.0, 1.0, 0.0], unlit=True, extras={"k": 1})
    lights = lighting.main_lights(lighting.capture_lighting(proj))
    g = _gltf(models.to_glb(parts, extras={"x": 1}, lights=lights))
    used = set(g["extensionsUsed"])
    assert {"KHR_texture_transform", "KHR_materials_emissive_strength", "KHR_materials_unlit", "KHR_lights_punctual"} <= used
    assert g["extensions"]["KHR_lights_punctual"]["lights"][0]["type"] == "directional"
    assert g["asset"]["extras"] == {"x": 1} and g["materials"][0]["extras"] == {"k": 1}


def test_build_layerpack_without_blender(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _game(tmp_path)
    res = layerpack.build_layerpack(tmp_path, log=lambda *_: None)
    assert res["objects"] == 1 and res["fbx_ok"] == 0 and res["shaders"] == 1
    root = tmp_path / "layerpack"
    idx = json.loads((root / "index.json").read_text(encoding="utf-8"))
    row = idx["objects"][0]
    assert row["name"] == "Can" and "rim" in row["layers_on"] and "không tìm thấy Blender" in row["fbx"]["skipped"]
    doc = json.loads((root / "objects" / "Can" / "layers.json").read_text(encoding="utf-8"))
    mat = doc["materials"][0]
    tex = mat["record"]["textures"]["_BaseMap"]
    assert "file" not in tex and (root / tex["pack_file"]).exists()          # copied, no machine paths
    assert str(tmp_path) not in json.dumps(doc)
    assert "rim" in mat["not_in_fbx"] and mat["shader_family_note"]
    assert (root / "shaders" / "TestToon.json").exists() and (root / "lighting.json").exists()
    assert (root / "objects" / "Can" / "model.glb").exists() and (tmp_path / "output" / "LayerPack.zip").exists()


def test_glb_to_fbx_skips_without_blender(monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    rows = blender.glb_to_fbx([{"glb": "a.glb", "fbx": "a.fbx"}], log=lambda *_: None)
    assert rows[0]["ok"] is False and rows[0]["skipped"]


# ------------------------------------------------------------------ reskin inputs (reskin.py)
def _quad_part(tex=None, colors=None):
    import numpy as np
    pos = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0], [3, 0, 0], [3, 1, 0]], np.float32)
    uv = np.array([[0, 0], [.4, 0], [.4, .4], [0, .4], [.6, .6], [1, .6], [1, 1]], np.float32)
    idx = np.array([0, 1, 2, 0, 2, 3, 4, 5, 6], np.uint32)  # quad (island 1) + separate triangle (island 2)
    return {"positions": pos, "normals": np.tile([[0, 0, -1]], (7, 1)).astype(np.float32), "uvs": uv, "indices": idx,
            "colors": colors, "material": {"name": "M", "texture": tex, "color": [1, 0, 0, 1]}}


def test_islands_and_raster():
    import numpy as np

    from convertgame import reskin
    p = _quad_part()
    ids = reskin.islands(p["indices"].reshape(-1, 3).astype(np.int64), 7)
    assert ids[0] == ids[1] != ids[2]
    tid, _ = reskin.raster(np.array([[0, 0], [10, 0], [0, 10]], float), None, np.array([[0, 1, 2]]), 10, 10)
    assert tid[1, 1] == 0 and tid[9, 9] == -1


def test_views_uv_and_palette(tmp_path):
    import numpy as np
    from PIL import Image

    from convertgame import reskin
    tex = tmp_path / "t.png"
    Image.new("RGBA", (64, 64), (0, 255, 0, 255)).save(tex)
    cols = np.tile([[1, 1, 1, 1]], (7, 1)).astype(np.float32)
    cols[4:] = [0, 0, 1, 1]
    part = _quad_part(tex, cols)
    v = reskin.render_views([part], tmp_path / "views", size=64)
    assert set(v["cameras"]) == set(reskin.VIEWS) and v["matid_legend"] == {"M": v["matid_legend"]["M"]}
    alb = np.asarray(Image.open(tmp_path / "views" / "front_albedo.png"))
    covered = alb[..., 3] > 0
    assert covered.any() and (alb[covered][:, 0] < 10).all() and (alb[covered][:, 1] < 10).all()  # green x red = black
    assert np.asarray(Image.open(tmp_path / "views" / "front_normal.png"))[covered][:, 2].mean() > 200  # faces camera
    rows = reskin.uv_maps([part], tmp_path / "uv")
    r = rows[0]
    assert r["texture"] == "t.png" and r["size"] == [64, 64] and r["islands"] == 2 and r["vertex_color"]
    assert 0.1 < r["coverage"] < 0.4 and r["texel_density_px_per_unit"] > 0
    for k in ("wire", "islands", "mask", "parts", "preview"):
        assert (tmp_path / r["files"][k]).exists()
    pal = reskin.palette(np.array([[1, 0, 0]] * 70 + [[0, 0, 1]] * 30, float))
    assert pal[0]["hex"] == "#ff0000" and abs(pal[0]["share"] - 0.7) < 1e-6


def test_layerpack_writes_reskin_and_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _game(tmp_path)
    res = layerpack.build_layerpack(tmp_path, log=lambda *_: None, zip_pack=False)
    assert res["reskin_inputs"] == 1
    root = tmp_path / "layerpack"
    dep = json.loads((root / "dependencies.json").read_text(encoding="utf-8"))
    assert dep["textures"]["11111111111111111111111111111111"]["objects"] == ["Can"]
    r = json.loads((root / "objects" / "Can" / "reskin" / "reskin.json").read_text(encoding="utf-8"))
    assert [lv["id"] for lv in r["levels"]] == ["recolor", "retexture", "material", "style", "geometry"]
    assert any(c["property"] == "_HColor" and c["layer"] == "shading" for c in r["material_colours"])
    assert r["bounds_unity"]["size"] and (root / "objects" / "Can" / "reskin" / "views" / "front_albedo.png").exists()
    assert str(tmp_path) not in json.dumps(r)


# ------------------------------------------------------------------ constraints + validator (constraints.py)
TEX_META = """fileFormatVersion: 2
guid: 11111111111111111111111111111111
TextureImporter:
  mipmaps:
    enableMipMap: 1
    sRGBTexture: 1
  isReadable: 0
  textureFormat: 50
  maxTextureSize: 1024
  textureSettings:
    filterMode: 1
    aniso: 2
    wrapU: 1
    wrapV: 1
  textureType: 0
"""

PHYS = """--- !u!65 &5
BoxCollider:
  m_GameObject: {fileID: 1}
  m_IsTrigger: 0
  m_Enabled: 1
  m_Size: {x: 1, y: 2, z: 1}
  m_Center: {x: 0, y: 0.5, z: 0}
--- !u!54 &6
Rigidbody:
  m_GameObject: {fileID: 1}
  m_Mass: 0.05
  m_UseGravity: 1
  m_IsKinematic: 0
"""


def _game_phys(tmp_path):
    proj = _game(tmp_path)
    a = proj / "Assets"
    (a / "Texture2D" / "Atlas.png.meta").write_text(TEX_META, encoding="utf-8")
    pf = a / "GameObject" / "Can.prefab"
    pf.write_text(pf.read_text(encoding="utf-8") + PHYS, encoding="utf-8")
    return proj


def test_constraints_json(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _game_phys(tmp_path)
    res = layerpack.build_layerpack(tmp_path, log=lambda *_: None, zip_pack=False)
    assert res["constraints"] == 1
    c = json.loads((tmp_path / "layerpack" / "objects" / "Can" / "constraints.json").read_text(encoding="utf-8"))
    t = c["textures"][0]
    assert t["import"]["build_format"] == "ASTC_6x6" and t["import"]["mipmaps"] and t["import"]["wrap_u"] == "Clamp"
    assert t["gpu_bytes"] == int(20 * 20 * 3.56 / 8 * 4 / 3)
    box = c["physics"]["colliders"][0]
    assert box["type"] == "BoxCollider" and box["size"] == [1, 2, 1] and box["scale_in_prefab"] == [2, 2, 2]
    assert box["centre_prefab"] == [0, 3, 0]  # (0, .5, 0) scaled by 2 then moved up 2
    assert c["physics"]["rigidbodies"][0]["mass"] == 0.05
    assert c["budget"]["tris"] == 1 and c["budget"]["textures"] == 1


def test_validate_reskin(tmp_path, monkeypatch):
    import shutil

    from PIL import Image

    from convertgame import constraints
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _game_phys(tmp_path)
    layerpack.build_layerpack(tmp_path, log=lambda *_: None, zip_pack=False)
    root = tmp_path / "layerpack"
    cand = tmp_path / "cand" / "objects" / "Can"
    (cand / "textures").mkdir(parents=True)
    tex = next((root / "objects" / "Can" / "textures").glob("BaseMap__*"))
    im = Image.open(tex).convert("RGBA")
    im.putpixel((0, 0), (0, 255, 0, 255))
    im.save(cand / "textures" / tex.name)
    rep = constraints.validate(tmp_path, tmp_path / "cand")
    assert rep["ok"] and rep["objects_checked"] == 1
    assert any(r["check"].startswith("texture_changed") and r["status"] == "pass" for r in rep["checks"])

    Image.new("RGBA", (40, 40)).save(cand / "textures" / tex.name)  # wrong size
    lay = json.loads((root / "objects" / "Can" / "layers.json").read_text(encoding="utf-8"))
    lay["materials"][0]["record"]["colors"].pop("_HColor")
    (cand / "layers.json").write_text(json.dumps(lay), encoding="utf-8")
    shutil.copy(root / "objects" / "Can" / "constraints.json", cand / "constraints.json")
    con = json.loads((cand / "constraints.json").read_text(encoding="utf-8"))
    con["physics"]["rigidbodies"][0]["mass"] = 9
    (cand / "constraints.json").write_text(json.dumps(con), encoding="utf-8")
    rep = constraints.validate(root, tmp_path / "cand")
    fails = {r["check"].split(":")[0] for r in rep["checks"] if r["status"] == "fail"}
    assert not rep["ok"] and {"texture_size", "properties", "gameplay"} <= fails
    md = constraints.to_markdown(rep)
    assert "CHƯA ĐẠT" in md and "❌" in md


def test_glb_stats_roundtrip(tmp_path):
    from convertgame import constraints
    proj = _game(tmp_path)
    idx = models.index(proj)
    parts = models.assemble(proj / "Assets" / "GameObject" / "Can.prefab", idx, {}, {})
    (tmp_path / "m.glb").write_bytes(models.to_glb(parts))
    s = constraints.glb_stats(tmp_path / "m.glb")
    assert s["tris"] == 1 and s["verts"] == 3 and s["materials"] == 1 and s["uv_sets"] == []  # fixture mesh has no UV
    assert s["bounds_min"] is not None and s["uv_signature"] == []
