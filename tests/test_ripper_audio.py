from __future__ import annotations

import json
import shutil
import struct
import subprocess

import numpy as np
import pytest
from PIL import Image

from convertgame import audio_feel
from convertgame.extractors import ripper_media
from convertgame.manifest import Manifest

MESH = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!43 &4300000
Mesh:
  m_Name: Tri
  m_SubMeshes:
  - serializedVersion: 2
    firstByte: 0
    indexCount: 3
    topology: 0
    baseVertex: 0
  m_MeshCompression: 0
  m_IndexFormat: 0
  m_IndexBuffer: {ib}
  m_VertexData:
    serializedVersion: 3
    m_VertexCount: 3
    m_Channels:
    - stream: 0
      offset: 0
      format: 0
      dimension: 3
    _typelessdata: {vd}
"""

SPRITE = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!213 &21300000
Sprite:
  m_Name: Red
  m_Rect:
    serializedVersion: 2
    x: 0
    y: 0
    width: 10
    height: 5
  m_RD:
    serializedVersion: 3
    texture: {fileID: 2800000, guid: 11111111111111111111111111111111, type: 3}
"""


def _project(root):
    a = root / "unity_project" / "ExportedProject" / "Assets"
    for d in ("Texture2D", "Sprite", "Mesh"):
        (a / d).mkdir(parents=True)
    img = Image.new("RGBA", (20, 20), (0, 0, 255, 255))
    img.paste((255, 0, 0, 255), (0, 15, 10, 20))  # bottom-left 10x5 is red (Unity rect y=0 is the bottom)
    img.save(a / "Texture2D" / "Atlas.png")
    (a / "Texture2D" / "Atlas.png.meta").write_text("guid: 11111111111111111111111111111111\n", encoding="utf-8")
    (a / "Sprite" / "Red.asset").write_text(SPRITE, encoding="utf-8")
    vd = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0).hex()
    ib = struct.pack("<3H", 0, 1, 2).hex()
    (a / "Mesh" / "Tri.asset").write_text(MESH.format(vd=vd, ib=ib), encoding="utf-8")
    return a.parent


def test_mesh_to_obj(tmp_path):
    proj = _project(tmp_path)
    obj = ripper_media.mesh_to_obj(proj / "Assets" / "Mesh" / "Tri.asset")
    assert obj.count("\nv ") == 3 and "\nf 1 3 2" in obj and "v -1.000000 0.000000 0.000000" in obj


def test_import_media_fills_manifest(tmp_path):
    proj = _project(tmp_path)
    man = Manifest(tmp_path)
    stats = ripper_media.import_media(man, proj, log=lambda *_: None)
    assert stats["image"] == 1 and stats["sprite"] == 1 and stats["mesh"] == 1
    sprite = next(a for a in man.assets if a.type == "sprite")
    im = Image.open(tmp_path / "output" / sprite.path).convert("RGBA")
    assert im.size == (10, 5) and im.getpixel((5, 2))[:3] == (255, 0, 0)
    again = ripper_media.import_media(man, proj, log=lambda *_: None)  # idempotent
    assert again["image"] == 0 and again["sprite"] == 0


def test_enums_and_tempo():
    dump = "public enum AudioType // TypeDefIndex: 1\n{\n\tpublic int value__; // 0x0\n\tpublic const AudioType None = 0;\n\tpublic const AudioType Cannon = 4;\n}\n"
    assert audio_feel._enums(dump) == {"AudioType": {0: "None", 4: "Cannon"}}
    sr = audio_feel.SR
    x = np.zeros(sr * 12, np.float32)
    for k in range(0, len(x), int(sr * 0.5)):  # click every 0.5 s = 120 BPM
        x[k:k + 400] = np.hanning(400)
    bpm, conf = audio_feel.tempo(x)
    assert bpm and abs(bpm - 120) < 4


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg needed")
def test_analyse_clip_attack_and_tail(tmp_path):
    f = tmp_path / "hit.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=0.6",
                    "-af", "afade=t=out:st=0.05:d=0.5", str(f)], check=True)
    r = audio_feel.analyse_clip(f, "sfx")
    assert r["attack_ms"] < 80 and 200 < r["tail_ms"] < 700 and 500 < r["brightness_hz"] < 1500
    json.dumps(r)
