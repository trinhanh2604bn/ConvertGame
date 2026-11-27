from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest

from convertgame import motion, physics

PREFAB = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &100
GameObject:
  m_Name: Cat (3)
--- !u!50 &101
Rigidbody2D:
  serializedVersion: 4
  m_GameObject: {fileID: 100}
  m_BodyType: 0
  m_Mass: 0.1
  m_LinearDrag: 4
  m_GravityScale: 0.8
  m_Material: {fileID: 6200000, guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, type: 2}
--- !u!58 &102
CircleCollider2D:
  m_GameObject: {fileID: 100}
  m_IsTrigger: 0
  m_Radius: 0.56
"""


def _project(root, drag=4):
    (root / "Assets").mkdir(parents=True)
    (root / "ProjectSettings").mkdir()
    (root / "ProjectSettings" / "Physics2DSettings.asset").write_text(
        "%YAML 1.1\n--- !u!19 &1\nPhysics2DSettings:\n  m_Gravity: {x: 0, y: -9.81}\n  m_VelocityIterations: 8\n", encoding="utf-8")
    (root / "ProjectSettings" / "TimeManager.asset").write_text(
        "%YAML 1.1\n--- !u!5 &1\nTimeManager:\n  Fixed Timestep: 0.02\n  m_TimeScale: 1\n", encoding="utf-8")
    (root / "Assets" / "Bubble.physicsMaterial2D").write_text(
        "%YAML 1.1\n--- !u!62 &6200000\nPhysicsMaterial2D:\n  m_Name: Bubble\n  friction: 0.01\n  bounciness: 0\n", encoding="utf-8")
    (root / "Assets" / "Bubble.physicsMaterial2D.meta").write_text("guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n", encoding="utf-8")
    for i in (1, 2):
        (root / "Assets" / f"Level {i}.prefab").write_text(PREFAB.replace("m_LinearDrag: 4", f"m_LinearDrag: {drag}"), encoding="utf-8")


def test_physics_profile_groups_and_compares(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    _project(ws / "unity_project" / "ExportedProject")
    monkeypatch.setattr("convertgame.digest.script_guid_map", lambda p: {})
    physics.build_physics_profile(ws, log=lambda *_: None)
    import json
    prof = json.loads((ws / "physics.json").read_text(encoding="utf-8"))
    body = next(p for p in prof["profiles"] if p["component"] == "Rigidbody2D")
    assert body["count"] == 2 and body["object"] == "Cat" and body["source"] == "levels/*"
    assert body["fields"]["m_Material"] == "Bubble" and body["fields"]["m_GravityScale"] == 0.8
    assert prof["settings"]["time"]["Fixed Timestep"] == 0.02
    assert any("gia tốc rơi -7.848" in d for d in prof["derived"])
    md = (ws / "physics.md").read_text(encoding="utf-8")
    assert "friction=0.01" in md and "Rigidbody2D x2" in md

    same = tmp_path / "same"
    _project(same)
    assert physics.compare(ws, same)["preserved"] == physics.compare(ws, same)["known"]
    changed = tmp_path / "changed"
    _project(changed, drag=1)
    cmp = physics.compare(ws, changed)
    assert cmp["preserved"] < cmp["known"] and any("Rigidbody2D" in r["param"] and not r["ok"] for r in cmp["rows"])


@pytest.mark.parametrize("ease", ["Linear", "OutQuad", "InOutCubic", "OutBack"])
def test_fit_ease_recovers_family(ease):
    t = np.linspace(0, 1, 12)
    assert motion.fit_ease(list(motion.EASES[ease](t)))["ease"] == ease


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg needed")
def test_motion_measures_a_tween_from_video(tmp_path):
    cv2 = pytest.importorskip("cv2")
    W, H, fps = 360, 640, 30
    frames = tmp_path / "f"
    frames.mkdir()
    n = 40
    for i in range(n):
        img = np.full((H, W, 3), 200, np.uint8)
        k = min(max((i - 5) / 20, 0), 1)  # 20-frame move = 0.667 s, InOutCubic
        p = motion.EASES["InOutCubic"](np.array([k]))[0]
        y = int(560 - p * 420)
        cv2.circle(img, (180, y), 22, (30, 30, 220), -1)
        cv2.imwrite(str(frames / f"{i:03d}.png"), img)
    video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", str(frames / "%03d.png"),
                    "-pix_fmt", "yuv420p", str(video)], check=True)
    res = motion.analyse(video, tmp_path / "out", log=lambda *_: None)
    up = [m for m in res["moves"] if m["direction_deg"] > 45 and m["distance_px"] > 300]
    assert up, res["moves"]
    m = max(up, key=lambda m: m["distance_px"])
    assert 0.5 <= m["duration_s"] <= 0.8
    assert m["ease"] in ("InOutCubic", "InOutQuad", "InOutSine")
