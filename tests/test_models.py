from __future__ import annotations

import json
import struct

import numpy as np
from PIL import Image

from convertgame import models
from tests.test_ripper_audio import _project

PREFAB = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1
GameObject:
  m_Name: Can
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalPosition: {x: 0, y: 2, z: 0}
  m_LocalScale: {x: 2, y: 2, z: 2}
  m_Father: {fileID: 0}
--- !u!33 &3
MeshFilter:
  m_GameObject: {fileID: 1}
  m_Mesh: {fileID: 4300000, guid: 22222222222222222222222222222222, type: 2}
--- !u!23 &4
MeshRenderer:
  m_GameObject: {fileID: 1}
  m_Enabled: 1
  m_Materials:
  - {fileID: 2100000, guid: 33333333333333333333333333333333, type: 2}
"""

MAT = """%YAML 1.1
--- !u!21 &2100000
Material:
  m_Name: CanMat
  m_SavedProperties:
    m_TexEnvs:
    - _BumpMap:
        m_Texture: {fileID: 0}
    - _MainTexture:
        m_Texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
    m_Colors:
    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}
"""


def test_assemble_render_and_glb(tmp_path):
    proj = _project(tmp_path)
    a = proj / "Assets"
    (a / "Mesh" / "Tri.asset.meta").write_text("guid: 22222222222222222222222222222222\n", encoding="utf-8")
    (a / "Material").mkdir()
    (a / "Material" / "CanMat.mat").write_text(MAT, encoding="utf-8")
    (a / "Material" / "CanMat.mat.meta").write_text("guid: 33333333333333333333333333333333\n", encoding="utf-8")
    (a / "GameObject").mkdir()
    (a / "GameObject" / "Can.prefab").write_text(PREFAB, encoding="utf-8")
    idx = models.index(proj)
    parts = models.assemble(a / "GameObject" / "Can.prefab", idx, {}, {})
    assert len(parts) == 1 and parts[0]["material"]["texture"].name == "Atlas.png"
    assert np.allclose(parts[0]["positions"][1], [2, 2, 0])  # scale 2 then move up 2
    img = models.render(parts, size=64)
    assert img.getbbox() is not None
    glb = models.to_glb(parts)
    magic, ver, length = struct.unpack_from("<III", glb)
    assert magic == 0x46546C67 and ver == 2 and length == len(glb)
    js_len = struct.unpack_from("<I", glb, 12)[0]
    gltf = json.loads(glb[20:20 + js_len])
    assert gltf["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"] == 0 and gltf["images"]

    (tmp_path / "manifest.json").write_text(json.dumps({"assets": [], "errors": []}), encoding="utf-8")
    res = models.build_models(tmp_path, log=lambda *_: None)
    assert res["models"] == 1
    man = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    m = next(x for x in man["assets"] if x["type"] == "model")
    assert m["meta"]["thumb"].endswith(".png") and (tmp_path / "output" / m["path"]).exists()
    assert Image.open(tmp_path / "output" / m["meta"]["thumb"]).size == (256, 256)
