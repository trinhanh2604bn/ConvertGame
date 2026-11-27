from __future__ import annotations

import json

import numpy as np
from PIL import Image

from convertgame import models, refresh
from tests.test_ripper_audio import _project

SPRITE_PREFAB = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1
GameObject:
  m_Name: Cat
  m_IsActive: 1
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalPosition: {x: 0, y: 0, z: 0}
  m_LocalScale: {x: 1, y: 1, z: 1}
  m_Father: {fileID: 0}
--- !u!212 &3
SpriteRenderer:
  m_GameObject: {fileID: 1}
  m_Enabled: 1
  m_SortingLayerID: 0
  m_SortingOrder: 0
  m_Sprite: {fileID: 21300000, guid: 44444444444444444444444444444444, type: 2}
  m_Color: {r: 1, g: 1, b: 1, a: 1}
  m_FlipX: 0
  m_DrawMode: 0
--- !u!1 &4
GameObject:
  m_Name: Hidden
  m_IsActive: 0
--- !u!4 &5
Transform:
  m_GameObject: {fileID: 4}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalPosition: {x: 50, y: 0, z: 0}
  m_LocalScale: {x: 1, y: 1, z: 1}
  m_Father: {fileID: 0}
--- !u!212 &6
SpriteRenderer:
  m_GameObject: {fileID: 4}
  m_Enabled: 1
  m_Sprite: {fileID: 21300000, guid: 44444444444444444444444444444444, type: 2}
"""

SPRITE = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!213 &21300000
Sprite:
  m_Name: RedSprite
  m_Rect:
    serializedVersion: 2
    x: 0
    y: 0
    width: 10
    height: 5
  m_PixelsToUnits: 10
  m_Pivot: {x: 0.5, y: 0.5}
  m_RD:
    serializedVersion: 3
    texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
"""


def test_builtin_meshes():
    for fid in models.BUILTIN_MESH:
        m = models.builtin_mesh(fid)
        assert m and len(m["positions"]) and len(m["submeshes"][0]) % 3 == 0
    cube = models.builtin_mesh(10202)
    assert np.allclose(cube["positions"].min(0), -0.5) and np.allclose(cube["positions"].max(0), 0.5)
    assert models._mesh_ref({"fileID": 10202, "guid": models.BUILTIN_GUID}) == "builtin:10202"


def test_render_2d_composite_skips_inactive(tmp_path):
    proj = _project(tmp_path)
    a = proj / "Assets"
    (a / "Sprite" / "RedSprite.asset").write_text(SPRITE, encoding="utf-8")
    (a / "Sprite" / "RedSprite.asset.meta").write_text("guid: 44444444444444444444444444444444\n", encoding="utf-8")
    (a / "GameObject").mkdir()
    (a / "GameObject" / "Cat.prefab").write_text(SPRITE_PREFAB, encoding="utf-8")
    idx = models.index(proj)
    img, n = models.render_2d(a / "GameObject" / "Cat.prefab", idx, models.sprite_index(proj), {}, {}, size=100)
    assert n == 1  # the inactive object is not drawn
    assert img.size == (100, 50)  # 10×5 px at 10 ppu → 1×0.5 units, aspect kept
    assert img.getpixel((50, 25))[:3] == (255, 0, 0)


def test_refresh_stamps_version(tmp_path):
    proj = _project(tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps({"assets": [], "errors": []}), encoding="utf-8")
    assert refresh.needs_refresh(tmp_path)
    rep = refresh.refresh_workspace(tmp_path, steps=("media", "objects", "audit"), log=lambda *_: None)
    assert all(r["ok"] for r in rep.values()), rep
    assert not refresh.needs_refresh(tmp_path)
    man = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert man["pipeline_version"] == refresh.PIPELINE_VERSION and any(x["type"] == "sprite" for x in man["assets"])
    assert (tmp_path / "audit.json").exists() and Image.open(next((tmp_path / "output").rglob("*.png")))
