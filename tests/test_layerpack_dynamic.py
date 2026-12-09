"""Layer pack GĐ3: particle VFX, sprites / 2D layers / uGUI, skinned rigs + animation clips (synthetic data)."""

from __future__ import annotations

import json
import shutil
import struct

import numpy as np
from PIL import Image

from convertgame import blender, constraints, layerpack, models, rig, ui2d, vfx
from tests.test_layerpack import _game, _gltf

HDR = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"


def _grad(c0, c1, a0=1, a1=0):
    return f"""        serializedVersion: 2
        key0: {{r: {c0[0]}, g: {c0[1]}, b: {c0[2]}, a: {a0}}}
        key1: {{r: {c1[0]}, g: {c1[1]}, b: {c1[2]}, a: {a1}}}
        ctime0: 0
        ctime1: 65535
        atime0: 0
        atime1: 65535
        m_Mode: 0
        m_NumColorKeys: 2
        m_NumAlphaKeys: 2
"""


PARTICLE = HDR + f"""--- !u!1 &1
GameObject:
  m_Name: Spark
--- !u!4 &2
Transform:
  m_GameObject: {{fileID: 1}}
  m_LocalPosition: {{x: 0, y: 1, z: 0}}
  m_Father: {{fileID: 0}}
--- !u!198 &3
ParticleSystem:
  m_GameObject: {{fileID: 1}}
  lengthInSec: 0.6
  looping: 0
  playOnAwake: 1
  moveWithTransform: 1
  startDelay:
    minMaxState: 0
    scalar: 0
  InitialModule:
    enabled: 1
    startLifetime:
      minMaxState: 3
      scalar: 0.6
      minScalar: 0.4
    startColor:
      minMaxState: 1
      maxColor: {{r: 1, g: 1, b: 1, a: 1}}
      maxGradient:
{_grad((1, 0.5, 0), (1, 0, 0), 1, 1)}    startSize:
      minMaxState: 0
      scalar: 0.3
    maxNumParticles: 50
  ShapeModule:
    enabled: 1
    type: 4
    angle: 25
  EmissionModule:
    enabled: 1
    rateOverTime:
      minMaxState: 0
      scalar: 0
    m_Bursts:
    - time: 0
      countCurve:
        minMaxState: 0
        scalar: 12
      cycleCount: 1
      repeatInterval: 0.01
  ColorModule:
    enabled: 1
    gradient:
      minMaxState: 1
      maxGradient:
{_grad((1, 1, 1), (0.2, 0.2, 0.2), 1, 0)}  UVModule:
    enabled: 1
    tilesX: 2
    tilesY: 2
    animationType: 0
  NoiseModule:
    enabled: 0
    strength:
      minMaxState: 0
      scalar: 5
--- !u!199 &4
ParticleSystemRenderer:
  m_GameObject: {{fileID: 1}}
  m_Enabled: 1
  m_Materials:
  - {{fileID: 2100000, guid: 55555555555555555555555555555555, type: 2}}
  m_RenderMode: 0
  m_SortingOrder: 3
"""

FX_MAT = HDR + """--- !u!21 &2100000
Material:
  m_Name: FxMat
  m_SavedProperties:
    m_TexEnvs:
    - _BaseMap:
        m_Texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
    m_Colors:
    - _BaseColor: {r: 1, g: 0.8, b: 0.2, a: 1}
"""

SLICED = HDR + """--- !u!213 &21300000
Sprite:
  m_Name: Btn
  m_Rect:
    serializedVersion: 2
    x: 0
    y: 0
    width: 20
    height: 20
  m_Pivot: {x: 0.5, y: 0}
  m_Border: {x: 4, y: 3, z: 4, w: 5}
  m_PixelsToUnits: 10
  m_RD:
    texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
"""

UI = HDR + """--- !u!1 &1
GameObject:
  m_Name: Panel
--- !u!224 &2
RectTransform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
  m_Children:
  - {fileID: 12}
  m_AnchorMin: {x: 0.5, y: 0.5}
  m_AnchorMax: {x: 0.5, y: 0.5}
  m_AnchoredPosition: {x: 0, y: 0}
  m_SizeDelta: {x: 200, y: 100}
  m_Pivot: {x: 0.5, y: 0.5}
--- !u!1 &11
GameObject:
  m_Name: Button
--- !u!224 &12
RectTransform:
  m_GameObject: {fileID: 11}
  m_Father: {fileID: 2}
  m_Children: []
  m_AnchorMin: {x: 0, y: 0}
  m_AnchorMax: {x: 1, y: 0}
  m_AnchoredPosition: {x: 0, y: 10}
  m_SizeDelta: {x: -20, y: 40}
  m_Pivot: {x: 0.5, y: 0}
--- !u!114 &13
MonoBehaviour:
  m_GameObject: {fileID: 11}
  m_Color: {r: 1, g: 0.5, b: 0.5, a: 1}
  m_Sprite: {fileID: 21300000, guid: 66666666666666666666666666666666, type: 3}
  m_Type: 1
  m_FillMethod: 4
  m_FillAmount: 1
--- !u!114 &14
MonoBehaviour:
  m_GameObject: {fileID: 11}
  m_text: Play
  m_fontAsset: {fileID: 11400000, guid: 77777777777777777777777777777777, type: 2}
  m_fontColor: {r: 1, g: 1, b: 1, a: 1}
  m_fontSize: 24
--- !u!114 &15
MonoBehaviour:
  m_GameObject: {fileID: 11}
  m_Transition: 1
  m_Colors:
    m_NormalColor: {r: 1, g: 1, b: 1, a: 1}
    m_PressedColor: {r: 0.8, g: 0.8, b: 0.8, a: 1}
"""

LAYERED = HDR + """--- !u!1 &1
GameObject:
  m_Name: Cloud
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
  m_Children:
  - {fileID: 12}
  - {fileID: 22}
--- !u!1 &11
GameObject:
  m_Name: Front
--- !u!4 &12
Transform:
  m_GameObject: {fileID: 11}
  m_Father: {fileID: 2}
  m_LocalPosition: {x: 1, y: 0, z: 0}
--- !u!212 &13
SpriteRenderer:
  m_GameObject: {fileID: 11}
  m_Enabled: 1
  m_Sprite: {fileID: 21300000, guid: 66666666666666666666666666666666, type: 3}
  m_Color: {r: 1, g: 1, b: 1, a: 0.5}
  m_SortingOrder: 2
--- !u!1 &21
GameObject:
  m_Name: Back
--- !u!4 &22
Transform:
  m_GameObject: {fileID: 21}
  m_Father: {fileID: 2}
  m_LocalPosition: {x: -1, y: 0, z: 0}
--- !u!212 &23
SpriteRenderer:
  m_GameObject: {fileID: 21}
  m_Enabled: 1
  m_Sprite: {fileID: 21300000, guid: 66666666666666666666666666666666, type: 3}
  m_FlipX: 1
  m_SortingOrder: 1
"""


SKIN_MESH = HDR + """--- !u!43 &4300000
Mesh:
  m_Name: Body
  m_SubMeshes:
  - firstByte: 0
    indexCount: 3
    topology: 0
    baseVertex: 0
  m_BindPose:
{bp0}
{bp1}
  m_BoneNameHashes: 0100000002000000
  m_RootBoneNameHash: 1
  m_MeshCompression: 0
  m_IndexFormat: 0
  m_IndexBuffer: {ib}
  m_VertexData:
    m_VertexCount: 3
    m_Channels:
{chans}
    _typelessdata: {vd}
"""

RIG = HDR + """--- !u!1 &1
GameObject:
  m_Name: Rig
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
  m_Children:
  - {fileID: 12}
  - {fileID: 42}
--- !u!95 &3
Animator:
  m_GameObject: {fileID: 1}
  m_Controller: {fileID: 9100000, guid: 88888888888888888888888888888888, type: 2}
--- !u!1 &11
GameObject:
  m_Name: Armature
--- !u!4 &12
Transform:
  m_GameObject: {fileID: 11}
  m_Father: {fileID: 2}
  m_Children:
  - {fileID: 22}
--- !u!1 &21
GameObject:
  m_Name: Bone
--- !u!4 &22
Transform:
  m_GameObject: {fileID: 21}
  m_Father: {fileID: 12}
  m_Children:
  - {fileID: 32}
--- !u!1 &31
GameObject:
  m_Name: Bone2
--- !u!4 &32
Transform:
  m_GameObject: {fileID: 31}
  m_Father: {fileID: 22}
  m_LocalPosition: {x: 0, y: 1, z: 0}
--- !u!1 &41
GameObject:
  m_Name: Body
--- !u!4 &42
Transform:
  m_GameObject: {fileID: 41}
  m_Father: {fileID: 2}
--- !u!137 &43
SkinnedMeshRenderer:
  m_GameObject: {fileID: 41}
  m_Enabled: 1
  m_Materials:
  - {fileID: 2100000, guid: 33333333333333333333333333333333, type: 2}
  m_Mesh: {fileID: 4300000, guid: 99999999999999999999999999999999, type: 2}
  m_Bones:
  - {fileID: 22}
  - {fileID: 32}
  m_RootBone: {fileID: 22}
"""

CONTROLLER = HDR + """--- !u!91 &9100000
AnimatorController:
  m_Name: RigCtl
  m_AnimatorParameters: []
--- !u!1107 &5
AnimatorStateMachine:
  m_Name: Base Layer
  m_DefaultState: {fileID: 6}
--- !u!1102 &6
AnimatorState:
  m_Name: Wave
  m_Speed: 2
  m_Transitions: []
  m_Motion: {fileID: 7400000, guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, type: 2}
"""

CLIP = HDR + """--- !u!74 &7400000
AnimationClip:
  m_Name: Wave
  m_SampleRate: 4
  m_RotationCurves: []
  m_EulerCurves:
  - curve:
      m_Curve:
      - time: 0
        value: {x: 0, y: 0, z: 0}
        inSlope: {x: 0, y: 0, z: 0}
        outSlope: {x: 0, y: 0, z: 0}
      - time: 1
        value: {x: 0, y: 90, z: 0}
        inSlope: {x: 0, y: 0, z: 0}
        outSlope: {x: 0, y: 0, z: 0}
      m_RotationOrder: 4
    path: Armature/Bone/Bone2
  m_PositionCurves:
  - curve:
      m_Curve:
      - time: 0
        value: {x: 0, y: 1, z: 0}
        inSlope: {x: 0, y: 0, z: 0}
        outSlope: {x: 0, y: 0, z: 0}
      - time: 1
        value: {x: 0.5, y: 1, z: 0}
        inSlope: {x: 0, y: 0, z: 0}
        outSlope: {x: 0, y: 0, z: 0}
    path: Armature/Bone/Bone2
  - curve:
      m_Curve:
      - time: 0
        value: {x: 0, y: 0, z: 0}
    path: Missing/Bone
  m_ScaleCurves: []
  m_FloatCurves: []
  m_AnimationClipSettings:
    m_StartTime: 0
    m_StopTime: 1
    m_LoopTime: 1
  m_Events: []
"""


def _meta(path, guid):
    path.with_name(path.name + ".meta").write_text(f"guid: {guid}\n", encoding="utf-8")


def _skin_mesh() -> str:
    chans = []
    for i in range(14):
        if i == 0:
            chans.append((0, 0, 0, 3))
        elif i == 12:
            chans.append((0, 12, 0, 2))
        elif i == 13:
            chans.append((0, 20, 10, 2))
        else:
            chans.append((0, 0, 0, 0))
    ch = "\n".join(f"    - stream: {s}\n      offset: {o}\n      format: {f}\n      dimension: {d}" for s, o, f, d in chans)
    vd = b""
    for p, w, j in (((0, 0, 0), (1, 0), (0, 0)), ((1, 1, 0), (0.5, 0.5), (0, 1)), ((0, 2, 0), (1, 0), (1, 0))):
        vd += struct.pack("<3f2f2I", *p, *w, *j)

    def bp(ty):
        m = np.eye(4)
        m[1, 3] = -ty
        cells = [f"e{r}{c}: {m[r, c]:g}" for r in range(4) for c in range(4)]
        return "  - " + "\n    ".join(cells)

    return SKIN_MESH.format(bp0=bp(0), bp1=bp(1), ib=struct.pack("<3H", 0, 1, 2).hex(), chans=ch, vd=vd.hex())


def _dyn_game(tmp_path):
    proj = _game(tmp_path)
    a = proj / "Assets"
    (a / "GameObject" / "Spark.prefab").write_text(PARTICLE, encoding="utf-8")
    (a / "Material" / "FxMat.mat").write_text(FX_MAT, encoding="utf-8")
    _meta(a / "Material" / "FxMat.mat", "5" * 32)
    (a / "Sprite" / "Btn.asset").write_text(SLICED, encoding="utf-8")
    _meta(a / "Sprite" / "Btn.asset", "6" * 32)
    (a / "GameObject" / "Panel.prefab").write_text(UI, encoding="utf-8")
    (a / "GameObject" / "Cloud.prefab").write_text(LAYERED, encoding="utf-8")
    (a / "Mesh" / "Body.asset").write_text(_skin_mesh(), encoding="utf-8")
    _meta(a / "Mesh" / "Body.asset", "9" * 32)
    (a / "GameObject" / "Rig.prefab").write_text(RIG, encoding="utf-8")
    (a / "AnimatorController").mkdir()
    (a / "AnimatorController" / "RigCtl.controller").write_text(CONTROLLER, encoding="utf-8")
    _meta(a / "AnimatorController" / "RigCtl.controller", "8" * 32)
    (a / "AnimationClip").mkdir()
    (a / "AnimationClip" / "Wave.anim").write_text(CLIP, encoding="utf-8")
    _meta(a / "AnimationClip" / "Wave.anim", "a" * 32)
    return proj


# ------------------------------------------------------------------ VFX
def test_curve_and_gradient_decoding():
    assert vfx.curve({"minMaxState": 3, "scalar": 0.6, "minScalar": 0.4}) == {
        "mode": "random_between_constants", "min": 0.4, "max": 0.6}
    g = vfx.gradient({"key0": {"r": 1, "g": 0, "b": 0, "a": 1}, "key1": {"r": 0, "g": 0, "b": 1, "a": 0},
                      "ctime0": 0, "ctime1": 65535, "atime0": 0, "atime1": 65535, "m_NumColorKeys": 2, "m_NumAlphaKeys": 2})
    s = vfx.sample_gradient(g, 3)
    assert np.allclose(s[1], [0.5, 0, 0.5, 0.5]) and g["color_keys"][1]["hex"] == "#0000ff"


def test_vfx_pack(tmp_path):
    proj = _dyn_game(tmp_path)
    rows = vfx.build_vfx(proj, tmp_path / "lp", models.index(proj), log=lambda *_: None)
    assert [r["name"] for r in rows] == ["Spark"] and rows[0]["flipbooks"] == 1
    out = tmp_path / "lp" / "vfx" / "Spark"
    doc = json.loads((out / "vfx.json").read_text(encoding="utf-8"))
    s = doc["systems"][0]
    assert s["main"]["duration"] == 0.6 and s["main"]["simulation_space"] == "world"
    assert s["modules"]["ShapeModule"]["type_name"] == "cone"
    assert s["modules"]["EmissionModule"]["m_Bursts"][0]["count"] == {"mode": "constant", "value": 12}
    assert "NoiseModule" not in s["modules"]                                  # disabled modules are left out
    assert s["renderer"]["sorting_order"] == 3 and s["materials"][0]["name"] == "FxMat"
    paths = {c["path"] for c in doc["colours"]}
    assert "systems[0].modules.InitialModule.startColor.gradient.color_keys[0].rgb" in paths
    assert "systems[0].materials[0].colors._BaseColor" in paths
    tex = doc["textures"][0]
    assert tex["flipbook"]["tiles"] == [2, 2] and len(tex["flipbook"]["frames"]) == 4
    assert Image.open(out / tex["flipbook"]["frames"][0]).size == (10, 10)
    assert (out / s["modules"]["ColorModule"]["gradient"]["gradient"]["png"]).exists() and (out / "swatches.png").exists()
    # recolour keeps timing → no fail; changing duration → fail
    cand = json.loads(json.dumps(doc))
    cand["systems"][0]["modules"]["InitialModule"]["startColor"]["gradient"]["color_keys"][0]["rgb"] = [0, 0.5, 1]
    assert vfx.recolor_check(doc, cand) == []
    cand["systems"][0]["main"]["duration"] = 2
    assert vfx.recolor_check(doc, cand)[0]["check"] == "main.duration"


# ------------------------------------------------------------------ 2D / UI
def test_sprites_ui_and_layers(tmp_path):
    proj = _dyn_game(tmp_path)
    res = ui2d.build_2d_ui(proj, tmp_path / "lp", models.index(proj), {}, log=lambda *_: None)
    lp = tmp_path / "lp"
    sp = {s["name"]: s for s in json.loads((lp / "2d" / "sprites.json").read_text(encoding="utf-8"))["sprites"]}
    btn = sp["Btn"]
    assert btn["border_lbrt"] == [4, 3, 4, 5] and btn["nine_slice"] and btn["pivot"] == [0.5, 0]
    assert btn["pixels_per_unit"] == 10 and Image.open(lp / btn["file"]).size == (20, 20)
    ui = json.loads((lp / "ui" / "Panel" / "ui.json").read_text(encoding="utf-8"))
    root, child = ui["elements"]
    assert child["parent"] == 0 and child["path"] == "Panel/Button"
    # stretched along the bottom: width 200-20, height 40, 10 px up from the bottom edge (y down → 100-10-40)
    assert child["computed_rect"] == [10, 50, 180, 40]
    kinds = {c["kind"]: c for c in child["components"]}
    assert kinds["Image"]["type"] == "sliced" and kinds["Image"]["sprite"] == "Btn" and kinds["Image"]["hex"] == "#ff8080"
    assert kinds["TextMeshPro"]["text"] == "Play" and kinds["Selectable"]["colors"]["pressed"][0] == 0.8
    assert ui["texts"][0]["text"] == "Play" and (lp / "ui" / "Panel" / "layout.png").exists()
    lay = json.loads((lp / "2d" / "layered" / "Cloud" / "layers.json").read_text(encoding="utf-8"))["layers"]
    assert [x["name"] for x in lay] == ["Back", "Front"]                     # sorting order 1 before 2
    assert lay[0]["flip"] == [True, False] and lay[1]["tint"][3] == 0.5 and lay[1]["position"][0] == 1
    assert (lp / "2d" / "layered" / "Cloud" / "composite.png").exists()
    assert {r["name"] for r in res["ui"]} == {"Panel"} and "Panel/Button" in sp["Btn"]["used_by"]


def test_nine_slice_keeps_corners():
    img = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
    img.paste((0, 0, 255, 255), (0, 0, 2, 2))                                  # top-left corner blue
    out = ui2d._nine(img, 40, 20, [2, 2, 2, 2])
    a = np.asarray(out)
    assert out.size == (40, 20) and tuple(a[0, 0, :3]) == (0, 0, 255) and tuple(a[0, 3, :3]) == (255, 0, 0)


# ------------------------------------------------------------------ rig
def test_euler_order_and_hermite():
    q = rig.euler_to_quat([90, 0, 0])
    assert np.allclose(q, [np.sqrt(.5), 0, 0, np.sqrt(.5)])
    # ZXY: z first, then x, then y → q = qy * qx * qz
    qy, qx, qz = rig.euler_to_quat([0, 30, 0]), rig.euler_to_quat([20, 0, 0]), rig.euler_to_quat([0, 0, 10])
    assert np.allclose(rig.euler_to_quat([20, 30, 10]), rig._qmul(qy, rig._qmul(qx, qz)))
    keys = [{"time": 0, "value": np.array([0.0]), "in": np.array([0.0]), "out": np.array([0.0])},
            {"time": 1, "value": np.array([1.0]), "in": np.array([0.0]), "out": np.array([0.0])}]
    assert np.allclose(rig.hermite(keys, 0.5, 1), [0.5]) and np.allclose(rig.hermite(keys, 2, 1), [1.0])


def test_rig_glb_skin_and_animation(tmp_path):
    proj = _dyn_game(tmp_path)
    rows = rig.build_rigs(proj, tmp_path / "lp", models.index(proj), log=lambda *_: None)
    assert len(rows) == 1 and rows[0]["name"] == "Rig" and rows[0]["clips"] == ["Wave"]
    out = tmp_path / "lp" / "rigs" / "Rig"
    js = _gltf((out / "model.glb").read_bytes())
    names = [n["name"] for n in js["nodes"]]
    skin = js["skins"][0]
    assert [names[j] for j in skin["joints"]] == ["Bone", "Bone2"] and names[skin["skeleton"]] == "Bone"
    prim = js["meshes"][0]["primitives"][0]
    assert {"JOINTS_0", "WEIGHTS_0"} <= set(prim["attributes"])
    anim = js["animations"][0]
    assert anim["name"] == "Wave" and {c["target"]["path"] for c in anim["channels"]} == {"translation", "rotation"}
    assert js["accessors"][anim["samplers"][0]["input"]]["count"] == 5          # 1 s at 4 fps, both ends
    doc = json.loads((out / "rig.json").read_text(encoding="utf-8"))
    assert doc["animator"]["controller"]["states"][0] == {"name": "Wave", "speed": 2.0, "default": True, "clip": "Wave",
                                                          "clip_guid": "a" * 32, "transitions": 0}
    clip = doc["clips"][0]
    assert clip["loop"] and clip["unbound_paths"] == ["Missing/Bone"] and clip["sample_rate"] == 4
    assert doc["skins"][0]["max_influences"] == 2 and doc["skins"][0]["bones"] == ["Bone", "Bone2"]
    # bind pose consistency: joint world × inverse bind == mesh node world (identity here)
    from convertgame.rig import _glb_read
    _, b = _glb_read((out / "model.glb").read_bytes())
    acc = js["accessors"][skin["inverseBindMatrices"]]
    v = js["bufferViews"][acc["bufferView"]]
    ibm = np.frombuffer(bytes(b[v["byteOffset"]:v["byteOffset"] + v["byteLength"]]), np.float32).reshape(-1, 4, 4)
    assert np.allclose(ibm[1].T[1, 3], -1)                                     # Bone2 sits at y = 1


def test_layerpack_dynamic_and_validator(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _dyn_game(tmp_path)
    res = layerpack.build_layerpack(tmp_path, log=lambda *_: None, zip_pack=False)
    assert res["vfx_effects"] == 1 and res["rigs"] == 1 and res["animation_clips"] == 1
    assert res["sprites"] == 1 and res["ui"] == 1 and res["layered_2d"] == 1
    root = tmp_path / "layerpack"
    idx = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert idx["rigs"][0]["fbx"]["skipped"] and (root / "rigs" / "Rig" / "layers.json").exists()
    assert str(tmp_path) not in (root / "vfx" / "Spark" / "vfx.json").read_text(encoding="utf-8")
    # candidate: recoloured VFX (ok), resized sprite (fail), moved UI element (fail), untouched rig (pass)
    cand = tmp_path / "cand"
    (cand / "vfx" / "Spark").mkdir(parents=True)
    doc = json.loads((root / "vfx" / "Spark" / "vfx.json").read_text(encoding="utf-8"))
    doc["systems"][0]["modules"]["ColorModule"]["gradient"]["gradient"]["color_keys"][0]["rgb"] = [0, 1, 1]
    doc["colours"][1]["hex"] = "#00ffff"
    (cand / "vfx" / "Spark" / "vfx.json").write_text(json.dumps(doc), encoding="utf-8")
    rep = constraints.validate(root, cand)
    assert rep["ok"] and any(r["object"] == "vfx:Spark" and r["check"] == "colours" for r in rep["checks"])
    (cand / "2d" / "sprites").mkdir(parents=True)
    Image.new("RGBA", (30, 30)).save(cand / "2d" / "sprites" / "Btn.png")
    (cand / "ui" / "Panel").mkdir(parents=True)
    ui = json.loads((root / "ui" / "Panel" / "ui.json").read_text(encoding="utf-8"))
    ui["elements"][1]["rect"]["anchored_position"] = [0, 50]
    (cand / "ui" / "Panel" / "ui.json").write_text(json.dumps(ui), encoding="utf-8")
    (cand / "rigs" / "Rig").mkdir(parents=True)
    shutil.copy(root / "rigs" / "Rig" / "model.glb", cand / "rigs" / "Rig" / "model.glb")
    rep = constraints.validate(root, cand)
    fails = {(r["object"], r["check"].split(":")[0]) for r in rep["checks"] if r["status"] == "fail"}
    assert ("sprite:Btn", "size") in fails and ("ui:Panel", "layout") in fails
    assert not any(o.startswith("rig:") for o, _ in fails) and rep["objects_checked"] == 4
