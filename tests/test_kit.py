from __future__ import annotations

import json

from convertgame import kit

PREFAB = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &100
GameObject:
  m_Name: PlayButton
--- !u!114 &200
MonoBehaviour:
  m_GameObject: {fileID: 100}
  m_text: PLAY
  m_fontAsset: {fileID: 11400000, guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, type: 2}
  m_fontColor: {r: 1, g: 0.8705882, b: 0.27450982, a: 1}
  m_fontSize: 72
--- !u!114 &300
MonoBehaviour:
  m_GameObject: {fileID: 100}
  m_UiScaleMode: 1
  m_ReferenceResolution: {x: 1080, y: 1920}
--- !u!198 &400
ParticleSystem:
  m_GameObject: {fileID: 100}
  lengthInSec: 1
  looping: 0
  InitialModule:
    startLifetime:
      serializedVersion: 2
      minMaxState: 3
      scalar: 2.2
      minScalar: 1.5
    startSpeed:
      serializedVersion: 2
      minMaxState: 0
      scalar: 5
    maxNumParticles: 1000
"""


def test_sdk_stack_and_masking():
    found = {s["name"] for s in kit.sdk_stack(["lib/arm64-v8a/libil2cpp.so", "com.applovin.adview.AppLovinFullscreenActivity",
                                                "DOTween.dll", "assets/ttp/configurations/billing.json"])}
    assert {"AppLovin MAX", "DOTween", "TTP publishing SDK (CrazyLabs/TabTale)"} <= found
    vals = kit._scalars({"firebase": {"apiKey": "AIzaSyVERYSECRET", "projectId": "demo"}, "bannersAdMobKey": "ca-app-pub-123456"})
    assert vals["firebase.apiKey"].startswith("AIza…") and "SECRET" not in json.dumps(vals)
    assert vals["bannersAdMobKey"].endswith("(ẩn)") and vals["firebase.projectId"] == "demo"


def test_missing_fonts():
    used = [("LilitaOne-Regular Outline 120 SDF", 40), ("Bumpo SDF", 9), ("LiberationSans SDF", 1)]
    assert kit.missing_font_files(used, ["unity/fonts/Bumpo.ttf", "unity/fonts/LiberationSans.ttf"]) == ["LilitaOne-Regular"]


def test_scan_scenes_and_settings(tmp_path):
    proj = tmp_path / "ExportedProject"
    (proj / "Assets" / "Prefabs").mkdir(parents=True)
    (proj / "Assets" / "Prefabs" / "Menu.prefab").write_text(PREFAB, encoding="utf-8")
    (proj / "Assets" / "Fonts").mkdir()
    (proj / "Assets" / "Fonts" / "Lilita SDF.asset.meta").write_text("fileFormatVersion: 2\nguid: " + "a" * 32, encoding="utf-8")
    ps = proj / "ProjectSettings"
    ps.mkdir()
    (ps / "ProjectSettings.asset").write_text("  productName: Demo\n  defaultScreenOrientation: 0\n  m_ActiveColorSpace: 1\n",
                                              encoding="utf-8")
    (ps / "Physics2DSettings.asset").write_text("  m_Gravity: {x: 0, y: -9.81}\n", encoding="utf-8")
    (ps / "TimeManager.asset").write_text("TimeManager:\n  Fixed Timestep:\n    m_Count: 2822400\n", encoding="utf-8")
    s = kit.project_settings(proj)
    assert s["product_name"] == "Demo" and s["default_orientation"] == "portrait" and s["color_space"] == "linear"
    assert s["gravity_2d"] == [0.0, -9.81] and s["fixed_timestep"] == 0.02
    ui = kit.scan_scenes(proj)
    t = ui["texts"][0]
    assert (t["text"], t["object"], t["font"], t["color"]) == ("PLAY", "PlayButton", "Lilita SDF", "#FFDE46")
    assert ui["reference_resolutions"] == [("1080x1920", 1)]
    p = ui["particles"][0]
    assert p["lifetime"] == "1.5–2.2" and p["speed"] == "5" and p["max_particles"] == "1000" and not p["loop"]


def test_live_checklist_sees_files_made_after_the_kit(tmp_path):
    import json as _j
    from convertgame.kit import live_checklist
    (tmp_path / "manifest.json").write_text(_j.dumps({"assets": []}), encoding="utf-8")
    kit = {"checklist": []}
    gdd = lambda: next(r for r in live_checklist(tmp_path, kit) if r["name"] == "GDD")["status"]
    before = gdd()
    (tmp_path / "gdd.md").write_text("# GDD", encoding="utf-8")
    assert before != "ok" and gdd() == "ok"
