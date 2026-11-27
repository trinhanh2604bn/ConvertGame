from __future__ import annotations

import importlib
import json

from PIL import Image

from convertgame import fidelity


PREFAB = """--- !u!114 &1
MonoBehaviour:
  ItemTargetMoveDuration: {dur}
  animCurve:
    serializedVersion: 2
    m_Curve:
    - time: 0
      value: 0
    - time: 1
      value: {end}
  other: 3
"""


def _ws(tmp_path, dur="0.25", end="1"):
    ws = tmp_path / "ws"
    for root, d, e in ((ws / "unity_project" / "ExportedProject", "0.25", "1"), (ws / "build" / "project", dur, end)):
        (root / "Assets" / "GameObject").mkdir(parents=True)
        (root / "Assets" / "GameObject" / "Item.prefab").write_text(PREFAB.format(dur=d, end=e), encoding="utf-8")
    (ws / "feel_profile.json").write_text(json.dumps({
        "timing_params": [{"param": "ItemBehaviourController.ItemTargetMoveDuration", "values": [0.25], "where": ["Item"]}],
        "curves": [{"name": "Popup.animCurve", "where": "Item", "duration": 1, "kind": "ease-out"}],
        "sound_events": ["brick-merge", "btn-click"], "clips": [], "summary": ["snappy"]}), encoding="utf-8")
    (ws / "rules_spec.json").write_text(json.dumps({"rules": [{"id": "R1"}, {"id": "R2"}, {"id": "R10"}]}), encoding="utf-8")
    (ws / "manifest.json").write_text(json.dumps({"assets": [{"type": "audio", "subtype": "sfx", "path": "a/brick-merge.wav"}]}),
                                      encoding="utf-8")
    return ws


def test_feel_preservation_detects_changed_values(tmp_path):
    ws = _ws(tmp_path)
    fp = fidelity.feel_preservation(ws, ws / "build" / "project")
    assert fp["known"] == 2 and fp["preserved"] == 2
    ws2 = _ws(tmp_path / "b", dur="0.4", end="1.2")
    rows = {r["param"]: r for r in fidelity.feel_preservation(ws2, ws2 / "build" / "project")["rows"]}
    assert rows["ItemBehaviourController.ItemTargetMoveDuration"]["status"] == "changed"
    assert rows["Popup.animCurve"]["status"] == "changed"


def test_rules_tested_by_name_and_score(tmp_path):
    ws = _ws(tmp_path)
    tests = {"tests": [{"name": "Task3Tests.R1_CatsFly", "ok": True}, {"name": "Task3Tests.R10_Price", "ok": False},
                       {"name": "T.FEEL_MoveDuration", "ok": True}, {"name": "T.R2x", "ok": True}]}
    rt = fidelity.rules_tested(ws, tests)
    assert rt["covered"] == ["R1"] and rt["missing"] == ["R2", "R10"] and rt["feel_tests"] == 1
    build = ws / "build"
    (build / "runtime_seen.json").write_text(json.dumps({"audio": {"brick-merge": 1}}), encoding="utf-8")
    out = fidelity.compute(ws, build, build / "project", tests, review_score=50)
    assert out["parts"]["feel"]["score"] == 80  # 2/2 preserved (60) + 1/2 sounds (20)
    assert out["parts"]["rules"]["score"] == 33 and out["parts"]["review"]["score"] == 50
    assert 0 < out["score"] < 100 and (build / "fidelity.json").exists()
    assert "Game feel giữ nguyên: 80%" in fidelity.text(out)
    md = fidelity.feel_checklist(ws)
    assert "ItemTargetMoveDuration" in md and "FEEL_" in md and "`btn-click`" in md


def test_request_asset_tool_validates_and_queues(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    build = ws / "build"
    (ws / "videos" / "v" / "screens").mkdir(parents=True)
    build.mkdir()
    Image.new("RGB", (100, 200), "red").save(ws / "videos" / "v" / "screens" / "screen_01.jpg")
    (ws / "ui_reference.json").write_text(json.dumps({"screens": [
        {"id": "ref_01", "video_dir": "v", "file": "screens/screen_01.jpg"}]}), encoding="utf-8")
    monkeypatch.setenv("CONVERTGAME_STUDIO_DIR", str(build))
    monkeypatch.setenv("CONVERTGAME_AGENT", "claude")
    import convertgame.studio_mcp as m
    m = importlib.reload(m)
    assert "Unknown reference" in m.request_asset("Fail text", "red 3D FAIL", "ref_09")
    assert "box must be" in m.request_asset("Fail text", "red 3D FAIL", "ref_01", [0.5, 0.2, 0.1, 0.3])
    assert m.request_asset("Fail text", "red 3D FAIL", "ref_01", [0.2, 0.2, 0.8, 0.3]).startswith("Queued")
    assert "already requested" in m.request_asset("fail TEXT", "dup", "ref_01")
    reqs = json.loads((build / "asset_requests.json").read_text(encoding="utf-8"))
    assert len(reqs) == 1 and reqs[0]["status"] == "queued" and reqs[0]["source"].endswith("screen_01.jpg")


def test_asset_request_needs_login_is_reported(tmp_path, monkeypatch):
    from convertgame import studio as st
    import convertgame.nodecanvas as nc
    ws = tmp_path / "ws"
    (ws / "build").mkdir(parents=True)
    s = st.Studio(ws)
    (s.dir / "asset_requests.json").write_text(json.dumps([{"id": "a1", "name": "Btn", "ref": "ref_01", "status": "queued",
                                                            "source": "x.jpg"}]), encoding="utf-8")
    monkeypatch.setattr(nc.NodeCanvasBridge, "signed_in", lambda self: False)
    s._process_asset_requests()
    reqs = json.loads((s.dir / "asset_requests.json").read_text(encoding="utf-8"))
    assert reqs[0]["status"] == "needs_login" and "chưa đăng nhập" in s.messages()[-1]["text"]


def test_code_restoration_counts_stub_methods(tmp_path):
    ws = tmp_path / "ws"
    stub = ("namespace G\n{\n\tpublic class Box : MonoBehaviour\n\t{\n\t\tprivate void Awake()\n\t\t{\n\t\t}\n\n"
            "\t\tpublic bool CanBuy(int coins)\n\t\t{\n\t\t\treturn false;\n\t\t}\n\n"
            "\t\tpublic Item Find(Color c)\n\t\t{\n\t\t\treturn null;\n\t\t}\n\t}\n}\n")
    done = stub.replace("\t\t\treturn false;", "\t\t\treturn coins >= price;")
    for root, text in ((ws / "unity_project" / "ExportedProject", stub), (ws / "build" / "project", done)):
        f = root / "Assets" / "Scripts" / "Assembly-CSharp" / "G" / "Box.cs"
        f.parent.mkdir(parents=True)
        f.write_text(text, encoding="utf-8")
        sdk = root / "Assets" / "Scripts" / "Assembly-CSharp" / "Tabtale" / "Ads.cs"
        sdk.parent.mkdir(parents=True)
        sdk.write_text(stub.replace("Box", "Ads"), encoding="utf-8")  # SDK folders are not game code
    cr = fidelity.code_restoration(ws, ws / "build" / "project")
    assert (cr["total"], cr["restored"], cr["files"]) == (3, 1, 1)
    assert cr["todo"][0] == {"file": "Assembly-CSharp/G/Box.cs", "stubs": 3, "restored": 1}
