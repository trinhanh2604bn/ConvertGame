"""Workshop image helpers (SmashFest Assets MCP get_texture_kit / check_texture) on a synthetic workshop pack."""

import json
from pathlib import Path

import numpy as np
from PIL import Image

from convertgame import workshop_tools as wt

W = H = 32


def _pack(tmp_path):
    """Workshop pack + layer pack: one colour texture (left half on the model), a mask texture, a shared matcap."""
    ws, lp = tmp_path / "workshop", tmp_path / "layerpack"
    (ws / "tex").mkdir(parents=True)
    (ws / "uv").mkdir()
    rng = np.random.default_rng(3)
    orig = np.zeros((H, W, 4), np.uint8)
    orig[..., 0] = np.arange(W, dtype=np.uint8)[None, :] * 8           # a gradient with edges, so the layout counts
    orig[::4, :, 1] = 200
    orig[..., 2] = 60
    orig[..., 3] = 255
    orig[:4, :4, 3] = 0                                                  # a transparent corner
    box = lp / "objects" / "Box"
    (box / "textures").mkdir(parents=True)
    (box / "reskin" / "views").mkdir(parents=True)
    Image.fromarray(orig, "RGBA").save(box / "textures" / "BaseMap__box.png")
    Image.fromarray(orig, "RGBA").save(ws / "tex" / "t1.webp", "WEBP", lossless=True)
    for side in ("front", "back"):
        Image.fromarray((rng.random((8, 8, 3)) * 255).astype(np.uint8), "RGB").save(box / "reskin" / "views" / f"{side}_albedo.png")
    uv = np.zeros((H, W, 3), np.uint8)
    uv[:, : W // 2, 0] = 255                                             # mask: left half
    uv[:, W // 2 - 1, 1] = 255                                           # wire: the island edge
    Image.fromarray(uv, "RGB").save(ws / "uv" / "t1.webp", "WEBP", lossless=True)
    Image.fromarray(orig, "RGBA").save(ws / "tex" / "m1.webp", "WEBP", lossless=True)
    Image.fromarray(orig, "RGBA").save(ws / "tex" / "cap.webp", "WEBP", lossless=True)
    index = {"kind": "smashfest-workshop-pack", "schema": 2, "textures": {
        "t1": {"name": "box.png", "file": "tex/t1.webp", "size": [W, H], "materials": ["Box"], "guid": "abcdef123456",
               "copies": ["objects/Box/textures/BaseMap__box.png"], "uv": "uv/t1.webp", "data": False},
        "m1": {"name": "box_mask.png", "file": "tex/m1.webp", "size": [W, H], "materials": ["Box"], "data": True},
        "cap": {"name": "shine.png", "file": "tex/cap.webp", "size": [W, H], "materials": ["Box", "Can", "Jar"],
                "data": False}}}
    (ws / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return ws, lp, orig


def _save(tmp_path, arr, name):
    p = tmp_path / name
    Image.fromarray(arr.astype(np.uint8), "RGBA").save(p)
    return p


def test_texture_id_lookup(tmp_path):
    ws, lp, _ = _pack(tmp_path)
    w = wt.Workshop(ws, lp)
    assert w.texture_id("t1") == w.texture_id("box") == w.texture_id("box.png") == w.texture_id("abcdef") == "t1"
    try:
        w.texture_id("bax")
    except KeyError as e:
        assert "Gần giống: box.png" in e.args[0]
    else:
        raise AssertionError("unknown texture accepted")


def test_kit_files_and_prompt(tmp_path):
    ws, lp, orig = _pack(tmp_path)
    res = wt.texture_kit(wt.Workshop(ws, lp), "box", "kẻ sọc", tmp_path / "kit")
    names = [Path(p).name for p in res["files"]]
    assert names == ["1-texture.png", "2-vung-uv.png", "3-luoi-uv.png", "4-back_albedo.png", "5-front_albedo.png",
                     "loi-nhan.txt"]
    assert np.array_equal(np.asarray(Image.open(tmp_path / "kit" / "1-texture.png")), orig)   # the original PNG
    mask = np.asarray(Image.open(tmp_path / "kit" / "2-vung-uv.png"))
    assert mask[0, 0, 0] == 255 and mask[0, W - 1, 0] == 0
    wire = np.asarray(Image.open(tmp_path / "kit" / "3-luoi-uv.png"))
    assert tuple(wire[5, W // 2 - 1, :3]) == (255, 0, 255) and tuple(wire[5, 2]) == tuple(orig[5, 2])
    assert "kẻ sọc" in res["prompt"] and "UV mask" in res["prompt"] and "4 sides" not in res["prompt"]
    assert "2 sides" in res["prompt"]
    # matcap (no UV layout): the whole image, no mask/wire, no layout rule; data textures are refused
    cap = wt.texture_kit(wt.Workshop(ws), "cap", "", tmp_path / "kit2")
    assert [Path(p).name for p in cap["files"]] == ["1-texture.png", "loi-nhan.txt"]
    assert "UV island" not in cap["prompt"] and "UV mask" not in cap["prompt"] and "used as a whole" in cap["prompt"]
    try:
        wt.texture_kit(wt.Workshop(ws), "m1", "", tmp_path / "kit3")
    except ValueError as e:
        assert "ảnh dữ liệu" in str(e)
    else:
        raise AssertionError("data texture accepted")


def test_check_fits_like_the_workshop(tmp_path):
    ws, lp, orig = _pack(tmp_path)
    w = wt.Workshop(ws, lp)
    new = orig.copy()
    new[..., 2] = 220                      # recoloured everywhere, alpha made opaque
    new[..., 3] = 255
    big = Image.fromarray(new, "RGBA").resize((W * 2, H * 2), Image.NEAREST)
    cand = tmp_path / "cand.png"
    big.save(cand)
    res = wt.check_texture(w, "t1", cand, save=tmp_path / "fitted.png")
    text = wt.rows_text(res["rows"])
    assert res["ok"] and "Đã co giãn 64×64 → 32×32" in text and "Giữ độ trong suốt" in text
    assert "Bố cục khớp lưới UV" in text
    fitted = np.asarray(Image.open(tmp_path / "fitted.png"))
    assert fitted[10, 2, 2] == 220 and fitted[10, W - 2, 2] == 60        # inside the UV area new, outside the original
    assert fitted[0, 0, 3] == 0                                          # original transparency kept
    whole = wt.check_texture(w, "t1", cand, only_uv=False, keep_alpha=False, save=tmp_path / "whole.png")
    text = wt.rows_text(whole["rows"])
    assert "phần ngoài vùng UV bị đổi" in text and "Độ trong suốt đổi" in text
    fitted = np.asarray(Image.open(tmp_path / "whole.png"))
    assert fitted[10, W - 2, 2] == 220 and fitted[0, 0, 3] == 255


def test_check_rejects_and_warns(tmp_path):
    ws, lp, orig = _pack(tmp_path)
    w = wt.Workshop(ws, lp)
    wide = _save(tmp_path, np.zeros((H, W * 2, 4)), "wide.png")
    res = wt.check_texture(w, "t1", wide, save=tmp_path / "no.png")
    assert not res["ok"] and "khác tỉ lệ" in res["rows"][0]["text"] and res["saved"] is None
    assert not (tmp_path / "no.png").exists()
    same = wt.check_texture(w, "t1", _save(tmp_path, orig, "same.png"))
    assert "giống hệt ảnh gốc" in wt.rows_text(same["rows"])
    noise = (np.random.default_rng(9).random((H, W, 4)) * 255).astype(np.uint8)
    off = wt.check_texture(w, "t1", _save(tmp_path, noise, "noise.png"))
    assert "lệch so với lưới UV" in wt.rows_text(off["rows"]) and off["ok"]
    assert not wt.check_texture(w, "m1", _save(tmp_path, orig, "m.png"))["ok"]
    cap = wt.check_texture(w, "cap", _save(tmp_path, noise, "cap.png"))
    text = wt.rows_text(cap["rows"])
    assert "không có lưới UV" in text and "dùng chung cho 3 chất liệu" in text


def test_cli_prints_one_json(tmp_path, capsys):
    ws, lp, orig = _pack(tmp_path)
    cand = _save(tmp_path, orig[..., [2, 1, 0, 3]], "swap.png")
    assert wt.main(["check", "--workshop", str(ws), "--layerpack", str(lp), "--texture", "box", "--image", str(cand),
                    "--save", str(tmp_path / "f.png")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["saved"] and "✅" in out["checks"]
    assert wt.main(["kit", "--workshop", str(ws), "--texture", "zzz", "--out", str(tmp_path / "k")]) == 1
    assert "Không có texture" in json.loads(capsys.readouterr().out)["error"]
    assert wt.main(["kit", "--workshop", str(tmp_path), "--texture", "t1", "--out", str(tmp_path / "k")]) == 1
    assert "index.json" in json.loads(capsys.readouterr().out)["error"]
