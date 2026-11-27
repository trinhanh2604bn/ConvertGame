from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from convertgame.nodecanvas import _generated_asset_ids
from convertgame.pack import category
from convertgame.pipeline import run
from convertgame.postprocess import clean_halo
from convertgame.server import create_app
from tests.test_pipeline import make_apk


def test_generated_asset_ids_from_tasks_and_skips_sources():
    tasks = [{"source_asset_id": "src1", "status": "completed", "output_asset_id": "out1"},
             {"source_asset_id": "src2", "status": "completed", "output_asset_id": "out2"},
             {"source_asset_id": "src3", "status": "failed"}]
    assert _generated_asset_ids(tasks) == ["out1", "out2"]
    assert _generated_asset_ids({"result": {"asset_ids": ["a", "b"]}}) == ["a", "b"]


def test_studio_and_callback_share_nodecanvas_bridge(monkeypatch):
    import convertgame.nodecanvas as nc
    created = []
    monkeypatch.setattr(nc, "_BRIDGES", {})
    monkeypatch.setattr(nc, "NodeCanvasBridge", lambda url: created.append(url) or object())
    first = nc.get_bridge("http://127.0.0.1:7860/nodecanvas/callback")
    assert nc.get_bridge("http://127.0.0.1:7860/nodecanvas/callback/") is first
    assert len(created) == 1


def test_clean_halo_keeps_object_and_see_through_centre(tmp_path):
    im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((10, 10, 190, 190), fill=(255, 255, 255, 30))   # faint glow (halo)
    d.ellipse((50, 50, 150, 150), outline=(200, 100, 255, 255), width=8)  # bubble rim
    d.ellipse((70, 70, 130, 130), fill=(255, 255, 255, 40))   # see-through centre (keep!)
    p = tmp_path / "bubble.png"
    im.save(p)
    r = clean_halo(p, grow=4, pad=2)
    out = Image.open(p)
    assert r["changed"] and r["halo_pixels_removed"] > 0
    assert out.size[0] < 200 and out.size[1] < 200          # trimmed to the object
    cx, cy = out.size[0] // 2, out.size[1] // 2
    assert out.getpixel((cx, cy))[3] == 40                   # centre transparency preserved
    assert (tmp_path / "raw" / "bubble.png").exists()        # original kept


def test_regenerated_category_and_api(tmp_path):
    assert category({"type": "sprite", "origin": "regenerated"}) == "regenerated"
    root = tmp_path / "ws"
    run(make_apk(tmp_path / "g.apk"), root / "demo", use_assetripper=False, log=lambda *_: None)
    ws = root / "demo"
    reg = ws / "output" / "regenerated"
    reg.mkdir(parents=True)
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(reg / "cat.png")
    m = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    m["assets"].append({"id": "regen1", "type": "sprite", "path": "regenerated/cat.png", "source": "nodecanvas:p/a",
                        "subtype": "regenerated", "origin": "regenerated", "meta": {"w": 8, "h": 8}})
    (ws / "manifest.json").write_text(json.dumps(m), encoding="utf-8")

    c = TestClient(create_app(root))
    a = next(x for x in c.get("/api/jobs/demo/assets").json() if x["id"] == "regen1")
    assert a["category"] == "regenerated" and a["origin"] == "regenerated"
    import io
    import zipfile
    names = zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/demo/pack?audio=wav").content)).namelist()
    assert "GamePack/Regenerated/cat.png" in names
    assert c.get("/api/jobs/demo/nodecanvas").json()["runs"] == []
    st = c.get("/api/nodecanvas/status").json()
    assert "available" in st
    # re-running the pipeline keeps NodeCanvas results (they cost AI quota)
    run(make_apk(tmp_path / "g.apk"), ws, use_assetripper=False, log=lambda *_: None)
    assert (ws / "output" / "regenerated" / "cat.png").exists()
    assert any(x["id"] == "regen1" for x in c.get("/api/jobs/demo/assets").json())
    # validation happens before any network call
    assert c.post("/api/jobs/demo/nodecanvas", data={"detail": "whole"}).status_code == 400
    assert c.post("/api/jobs/demo/nodecanvas", data={"detail": "nope", "asset_id": "regen1"}).status_code == 400


def test_call_many_wraps_oauth_timeout_in_user_friendly_error():
    from convertgame.nodecanvas import NodeCanvasBridge

    bridge = NodeCanvasBridge("http://127.0.0.1:7860/nodecanvas/callback")

    async def boom(*args):
        raise TimeoutError("waiting for oauth callback")

    bridge._call_many = boom

    try:
        with pytest.raises(RuntimeError, match="Đăng nhập NodeCanvas.*hết thời gian"):
            bridge.call_many([("whoami", {})], timeout=1)
    finally:
        bridge._loop.call_soon_threadsafe(bridge._loop.stop)
