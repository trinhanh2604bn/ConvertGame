"""Workshop pack: slim JSON bundles + atlases from a layer pack, game GLB material mapping, strict JSON."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from convertgame import blender, layerpack, workshop_pack
from tests.test_layerpack_dynamic import _dyn_game


def _glb(path, materials):
    doc = json.dumps({"asset": {"version": "2.0"}, "materials": [{"name": m} for m in materials]}).encode()
    doc += b" " * (-len(doc) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(doc)) + struct.pack("<II", len(doc), 0x4E4F534A) + doc)


@pytest.fixture
def pack(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: None)
    _dyn_game(tmp_path)
    layerpack.build_layerpack(tmp_path, log=lambda *_: None, zip_pack=False)
    return tmp_path / "layerpack"


def test_helpers():
    assert workshop_pack.strip_slot("Can_Conical_0") == "Can_Conical"
    assert workshop_pack.strip_slot("Can_1x1") == "Can_1x1"
    assert workshop_pack.family_of("JamJar_Red_2x")[0] == "hu-mut"
    assert workshop_pack.family_of("CanSquare_3DParticle_1x2")[0] == "lon-vuong"
    assert workshop_pack.family_of("Can_Cone")[0] == "lon-non"
    assert workshop_pack.variant_of("JamJar_Red_3DParticle_Ground_1x1") == "mảnh vỡ chạm đất"
    assert workshop_pack.variant_of("Box_Tnt3DParticle_1x2") == "mảnh vỡ TNT"
    assert workshop_pack.shader_family("Toony Colors Pro 2/Hybrid Shader 2") == "tcp2"
    assert workshop_pack._finite({"a": [0.0, float("inf"), float("nan")]}) == {"a": [0.0, "Infinity", "NaN"]}


def test_build(pack, tmp_path):
    idx_lp = json.loads((pack / "index.json").read_text(encoding="utf-8"))
    obj = idx_lp["objects"][0]["name"]
    mat = idx_lp["objects"][0]["materials"][0]
    game = tmp_path / "game"
    _glb(game / "targets" / f"{obj}.glb", [f"{mat}_0", "Unknown"])
    out = tmp_path / "out"
    counts = workshop_pack.build_workshop_pack(pack, out, game, log=lambda *_: None)
    assert counts["objects"] == len(idx_lp["objects"]) and counts["vfx"] == 1 and counts["ui"] == 1 and counts["rigs"] == 1
    idx = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert idx["kind"] == workshop_pack.KIND
    # game GLB material "<mat>_0" maps to the pack material; unknown names are listed, not guessed
    assert idx["game_map"]["material_map"][f"{mat}_0"] == mat and "Unknown" in idx["game_map"]["unmapped"]
    row = next(o for o in idx["objects"] if o["name"] == obj)
    assert row["in_game"] and row["thumb"][0] == "obj" and idx["atlases"]["obj"]["count"] >= 1
    assert (out / idx["atlases"]["obj"]["file"]).exists()
    mats = json.loads((out / "materials.json").read_text(encoding="utf-8"))
    rec = mats[mat]
    assert obj in rec["used_by"] and set(rec["layers"]) >= {"base"}
    # values are copied, not recomputed
    src = json.loads((pack / "objects" / obj / "layers.json").read_text(encoding="utf-8"))
    for la in src["materials"][0]["layers"]:
        for p in la["params"]:
            if p.get("value") is not None and p.get("type") != "Texture" and "guid" not in p:
                assert rec["params"][p["name"]] == p["value"]
    for tid in rec["textures"].values():
        assert (out / idx["textures"][tid]["file"]).exists()
    assert set(json.loads((out / "vfx.json").read_text(encoding="utf-8"))) == {v["name"] for v in idx["vfx"]}
    # few files: bundles + atlases + textures
    files = [f for f in out.rglob("*") if f.is_file()]
    assert len(files) == counts["files"] and len(files) < 30


def test_refuses_foreign_folder(pack, tmp_path):
    out = tmp_path / "busy"
    out.mkdir()
    (out / "keep.txt").write_text("x")
    with pytest.raises(FileExistsError):
        workshop_pack.build_workshop_pack(pack, out, log=lambda *_: None)
    assert (out / "keep.txt").exists()
    # an existing workshop pack is replaced in place (folder kept)
    out2 = tmp_path / "wp"
    workshop_pack.build_workshop_pack(pack, out2, log=lambda *_: None)
    (out2 / "stale.json").write_text("{}")
    workshop_pack.build_workshop_pack(pack, out2, log=lambda *_: None)
    assert not (out2 / "stale.json").exists() and (out2 / "index.json").exists()


def test_rig_only_material(pack, tmp_path):
    """A scene rig (like Gameplay__RigCannon) whose material no object uses: read from rigs/<name>/layers.json."""
    lp = pack / "rigs" / "Rig" / "layers.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    m = lay["materials"][0]
    m["name"] = m["record"]["name"] = "Cannon"                 # no object in the fixture uses "Cannon"
    for la in m["layers"]:
        for p in la["params"]:
            if p.get("pack_file"):                             # a texture only this rig has
                p["guid"] = "c" * 32
    lp.write_text(json.dumps(lay), encoding="utf-8")
    assert all("Cannon" not in o["materials"] for o in json.loads((pack / "index.json").read_text(encoding="utf-8"))["objects"])
    game = tmp_path / "game"
    _glb(game / "models" / "phao-goc.glb", ["Cannon"])
    out = tmp_path / "out"
    workshop_pack.build_workshop_pack(pack, out, game, log=lambda *_: None)
    idx = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert idx["game_map"]["material_map"]["Cannon"] == "Cannon" and "Cannon" not in idx["game_map"]["unmapped"]
    assert idx["materials"]["Cannon"]["used_by"] == ["Rig"]
    assert next(r for r in idx["rigs"] if r["name"] == "Rig")["materials"] == ["Cannon"]
    rec = json.loads((out / "materials.json").read_text(encoding="utf-8"))["Cannon"]
    for la in m["layers"]:                                     # values copied from the rig's layers.json
        for p in la["params"]:
            if p.get("value") is not None and p.get("type") != "Texture" and "guid" not in p:
                assert rec["params"][p["name"]] == p["value"]
    assert rec["textures"]
    for tid in rec["textures"].values():
        tex = idx["textures"][tid]
        assert (out / tex["file"]).exists() and tex["guid"] == "c" * 32 and tex["name"] == "Atlas.png"
        assert tex["copies"] == ["rigs/Rig/textures/BaseMap__Atlas.png"]


def _uv_fixture(pack):
    """Give the synthetic Can object a UV mask (left half used) and a wire, like reskin/uv/ from the real builder."""
    from PIL import Image
    can = pack / "objects" / "Can"
    (can / "reskin" / "uv").mkdir(parents=True, exist_ok=True)
    mask = Image.new("L", (20, 20), 0)
    mask.paste(255, (0, 0, 10, 20))
    mask.save(can / "reskin" / "uv" / "Atlas__mask.png")
    wire = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    wire.paste((255, 255, 255, 255), (0, 5, 20, 6))
    wire.save(can / "reskin" / "uv" / "Atlas__wire.png")
    rk = can / "reskin" / "reskin.json"
    doc = json.loads(rk.read_text(encoding="utf-8")) if rk.exists() else {}
    doc["uv"] = [{"texture": "Atlas.png", "size": [20, 20], "materials": ["CanMat"],
                  "files": {"mask": "uv/Atlas__mask.png", "wire": "uv/Atlas__wire.png"}}]
    rk.write_text(json.dumps(doc), encoding="utf-8")


def test_texture_uv_and_import(pack, tmp_path):
    import io
    import zipfile

    import numpy as np
    from PIL import Image

    _uv_fixture(pack)
    wp = tmp_path / "wp"
    workshop_pack.build_workshop_pack(pack, wp, log=lambda *_: None)
    idx = json.loads((wp / "index.json").read_text(encoding="utf-8"))
    tid, tex = next((k, v) for k, v in idx["textures"].items() if v["name"] == "Atlas.png")
    assert tex["uv"] and tex["guid"] and not tex["data"]
    assert sorted(tex["copies"]) == ["objects/Can/textures/BaseMap__Atlas.png", "objects/Rig/textures/BaseMap__Atlas.png"]
    with Image.open(wp / tex["uv"]) as im:
        uv = np.asarray(im.convert("RGB"))
    assert uv[3, 2, 0] == 255 and uv[3, 15, 0] == 0          # R = mask: left half
    assert uv[5, 15, 1] == 255 and uv[3, 15, 1] == 0         # G = wire row

    # workshop export: every pixel off by a little (lossy webp) but only one pixel really edited
    with Image.open(pack / tex["copies"][0]) as o:
        orig = np.asarray(o.convert("RGBA")).copy()
    edited = np.clip(orig.astype(int) + 2, 0, 255).astype(np.uint8)
    edited[2, 2] = [255, 0, 0, 255]
    changed = np.zeros((20, 20), np.uint8)
    changed[2, 2] = 255

    def png(arr, mode):
        b = io.BytesIO()
        Image.fromarray(arr, mode).save(b, "PNG")
        return b.getvalue()

    z = tmp_path / "smashfest-textures.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("textures.json", json.dumps({"kind": workshop_pack.TEXTURES_KIND, "schema": 1, "textures": {
            tid: {"name": "Atlas.png", "guid": tex["guid"], "files": tex["copies"] + ["objects/../../evil.png"]}}}))
        zf.writestr(f"edited/{tid}.png", png(edited, "RGBA"))
        zf.writestr(f"changed/{tid}.png", png(changed, "L"))
    out = tmp_path / "reskin"
    res = workshop_pack.import_textures(pack, z, out, log=lambda *_: None)
    assert res["files"] == 2 and res["summary"]["fail"] == 0
    for c in tex["copies"]:
        with Image.open(out / c) as im:
            got = np.asarray(im.convert("RGBA"))
        assert (got[2, 2] == [255, 0, 0, 255]).all()
        got = got.copy(); got[2, 2] = orig[2, 2]
        assert (got == orig).all()                            # untouched pixels are the original's, exactly
    assert (out / "unity" / "Atlas.png").exists() and tex["guid"] in (out / "unity" / "README.txt").read_text(encoding="utf-8")
    assert not (tmp_path / "evil.png").exists() and (out / "report.md").exists()
    with pytest.raises(FileExistsError):
        workshop_pack.import_textures(pack, z, out, log=lambda *_: None)


def test_shared_texture_mask_is_union(pack, tmp_path):
    """A pixel outside Can's UV area but inside Rig's (same shared texture) is not 'outside the UV area'."""
    import numpy as np
    from PIL import Image

    from convertgame.constraints import validate

    _uv_fixture(pack)                                         # Can uses the left half
    rig = pack / "objects" / "Rig"
    (rig / "reskin" / "uv").mkdir(parents=True, exist_ok=True)
    mask = Image.new("L", (20, 20), 0)
    mask.paste(255, (10, 0, 20, 20))                          # Rig uses the right half
    mask.save(rig / "reskin" / "uv" / "Atlas__mask.png")
    rk = rig / "reskin" / "reskin.json"
    doc = json.loads(rk.read_text(encoding="utf-8")) if rk.exists() else {}
    doc["uv"] = [{"texture": "Atlas.png", "files": {"mask": "uv/Atlas__mask.png"}}]
    rk.write_text(json.dumps(doc), encoding="utf-8")
    src = pack / "objects" / "Can" / "textures" / "BaseMap__Atlas.png"
    with Image.open(src) as o:
        arr = np.asarray(o.convert("RGBA")).copy()
    arr[:, 12:] = [0, 200, 0, 255]                            # only Rig's half changes
    cand = tmp_path / "cand" / "objects" / "Can" / "textures"
    cand.mkdir(parents=True)
    Image.fromarray(arr, "RGBA").save(cand / src.name)
    rows = [r for r in validate(pack, tmp_path / "cand")["checks"] if r["check"].startswith("mask:")]
    assert rows and all(r["status"] == "pass" for r in rows)


def test_vfx_edits_import(pack, tmp_path):
    """vfx-edits.json: colours replaced at their paths (only when `from` matches), start size scaled, images copied."""
    import io
    import zipfile

    from PIL import Image

    src = json.loads((pack / "vfx" / "Spark" / "vfx.json").read_text(encoding="utf-8"))
    colour = next(c for c in src["colours"] if len(c["rgba"]) >= 3)
    init = src["systems"][0]["modules"]["InitialModule"]
    before = {k: dict(init[k]) for k in workshop_pack.SIZE_KEYS if isinstance(init.get(k), dict)}
    assert before

    def png(size, colour=(255, 255, 255, 255)):
        b = io.BytesIO()
        Image.new("RGBA", size, colour).save(b, "PNG")
        return b.getvalue()

    edits = {"kind": workshop_pack.VFX_EDITS_KIND, "schema": 1, "effects": {
        "Spark": {"family": False, "size": 1.5, "changes": [
            {"path": colour["path"], "from": colour["rgba"], "to": [0.0, 1.0, 0.0, colour["rgba"][3] if len(colour["rgba"]) > 3 else 1]},
            {"path": colour["path"] + "x", "from": [1, 1, 1, 1], "to": [0, 0, 0, 1]},          # not in the pack
        ]},
        "Missing": {"size": 2, "changes": []},
        "..": {"size": 2, "changes": []},
    }, "images": {
        "redrawn": {"DropRed": {"file": "vfx-images/DropRed.png", "size": [8, 8], "alpha": "key"}},
        "recoloured": {"Spark": {"prefabs": ["Spark"], "sprites": {"smoke": {"file": "vfx-images/Spark/smoke.png"}}},
                       "Evil": {"sprites": {"x": {"file": "vfx-images/../../evil.png"}}}},
    }}
    z = tmp_path / "smashfest-reskin.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("textures.json", json.dumps({"kind": workshop_pack.TEXTURES_KIND, "schema": 1, "textures": {}}))
        zf.writestr("vfx-edits.json", json.dumps(edits))
        zf.writestr("vfx-images/DropRed.png", png((8, 8)))
        zf.writestr("vfx-images/Spark/smoke.png", png((4, 4), (0, 255, 0, 255)))
        zf.writestr("vfx-images/../../evil.png", png((1, 1)))
    out = tmp_path / "reskin"
    res = workshop_pack.import_textures(pack, z, out, log=lambda *_: None)
    assert res["vfx_effects"] == 1 and res["vfx_images"] == 2

    doc = json.loads((out / "vfx" / "Spark" / "vfx.json").read_text(encoding="utf-8"))
    tokens = workshop_pack._path_tokens(colour["path"])
    parent, key = workshop_pack._resolve(doc, tokens)
    assert parent[key][:3] == [0.0, 1.0, 0.0]
    entry = next(c for c in doc["colours"] if c["path"] == colour["path"])
    assert entry["hex"] == "#00ff00" and entry["rgba"][:3] == [0.0, 1.0, 0.0]
    got = doc["systems"][0]["modules"]["InitialModule"]
    for k, v in before.items():
        for f in workshop_pack.SIZE_FIELDS:
            if isinstance(v.get(f), (int, float)):
                assert got[k][f] == pytest.approx(v[f] * 1.5)
    # timing / emission untouched → the validator passes the effect
    rep = (out / "report.md").read_text(encoding="utf-8")
    assert "vfx:Spark" in rep and "vfx:Missing" in rep and "colours_skipped" in rep
    assert res["summary"]["fail"] == 2                           # Missing and ".." only
    assert not (out / "vfx" / "Missing").exists() and not (out / "vfx.json").exists()
    assert (out / "unity" / "vfx" / "DropRed.png").exists() and (out / "unity" / "vfx" / "Spark" / "smoke.png").exists()
    assert not (tmp_path / "evil.png").exists() and not (out / "evil.png").exists()
    readme = (out / "unity" / "vfx" / "README.txt").read_text(encoding="utf-8")
    assert "DropRed.png  8x8  alpha=key" in readme and "Spark/smoke.png" in readme

    # a vfx-only export is accepted; a zip with neither manifest is not
    z2 = tmp_path / "only-vfx.zip"
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr("vfx-edits.json", json.dumps({"kind": workshop_pack.VFX_EDITS_KIND, "effects": {"Spark": {"size": 0.5}}}))
    res2 = workshop_pack.import_textures(pack, z2, tmp_path / "r2", log=lambda *_: None)
    assert res2["vfx_effects"] == 1 and res2["summary"]["fail"] == 0
    z3 = tmp_path / "nothing.zip"
    with zipfile.ZipFile(z3, "w") as zf:
        zf.writestr("README.txt", "x")
    with pytest.raises(ValueError):
        workshop_pack.import_textures(pack, z3, tmp_path / "r3", log=lambda *_: None)


def _png(size, colour=(255, 255, 255, 255)):
    import io

    from PIL import Image
    b = io.BytesIO()
    Image.new("RGBA", size, colour).save(b, "PNG")
    return b.getvalue()


def _zip(path, entries: dict):
    import zipfile
    with zipfile.ZipFile(path, "w") as zf:
        for k, v in entries.items():
            zf.writestr(k, v if isinstance(v, bytes) else json.dumps(v))
    return path


def test_ui_edits_import(pack, tmp_path):
    """ui-edits.json: sprite written at the pack path (validator checks it) + unity/ui with GUID/atlas/9-slice notes."""
    sj = pack / "2d" / "sprites.json"
    doc = json.loads(sj.read_text(encoding="utf-8"))
    btn = next(s for s in doc["sprites"] if s["name"] == "Btn")
    w, h = btn["size_px"]
    # a second sprite cut from the same atlas, and a pack entry whose file would escape the output folder
    doc["sprites"].append(dict(btn, name="Star", file="2d/sprites/Star.png", guid="7" * 32, rect=[20, 0, 20, 20],
                               nine_slice=False, same_texture=["Btn"]))
    doc["sprites"].append(dict(btn, name="Evil", file="2d/sprites/../../evil.png", same_texture=[]))
    sj.write_text(json.dumps(doc), encoding="utf-8")
    (pack / "2d" / "sprites" / "Star.png").write_bytes(_png((w, h), (0, 0, 255, 255)))

    edits = {"kind": workshop_pack.UI_EDITS_KIND, "schema": 1, "sprites": {
        "Btn": {"file": "ui-images/Btn.png", "size": [w, h], "source": "recoloured", "alpha": "keep", "recolor": {"hue": 30}},
        "Star": {"file": "ui-images/Star.png", "size": [w, h], "source": "redrawn", "alpha": "key", "recolor": None},
        "Ghost": {"file": "ui-images/Ghost.png", "size": [4, 4], "source": "redrawn"},
        "Evil": {"file": "ui-images/Evil.png", "size": [w, h]},
    }}
    z = _zip(tmp_path / "ui-only.zip", {
        "ui-edits.json": edits,
        "ui-images/Btn.png": _png((w, h), (255, 0, 0, 255)),
        "ui-images/Star.png": _png((w, h), (0, 255, 0, 255)),
        "ui-images/Ghost.png": _png((4, 4)),
        "ui-images/Evil.png": _png((w, h)),
    })
    out = tmp_path / "reskin"
    res = workshop_pack.import_textures(pack, z, out, log=lambda *_: None)
    assert res["ui_sprites"] == 2 and res["files"] == 0 and res["scene_changes"] == 0
    assert (out / "2d" / "sprites" / "Btn.png").read_bytes() == (out / "unity" / "ui" / "Btn.png").read_bytes()
    assert (out / "2d" / "sprites" / "Star.png").exists() and (out / "unity" / "ui" / "Star.png").exists()
    assert not (tmp_path / "evil.png").exists() and not (out / "unity" / "ui" / "Evil.png").exists()
    assert not (out / "unity" / "ui" / "Ghost.png").exists()
    readme = (out / "unity" / "ui" / "README.txt").read_text(encoding="utf-8")
    assert btn["guid"] in readme and "9-slice border L,B,R,T = [4, 3, 4, 5]" in readme
    assert f"cắt từ atlas {btn['texture']}, rect [20, 0, 20, 20]" in readme
    report = (out / "report.md").read_text(encoding="utf-8")
    # the validator saw the sprites (changed pixels, 9-slice / atlas warnings) and the import rows are merged
    assert "changed:Btn.png" in report and "nine_slice" in report and "atlas" in report
    assert "sprite không có trong gói gốc" in report and "không an toàn" in report
    assert res["summary"]["fail"] == 2 and not res["ok"]                  # Ghost + Evil

    # a path that is not ui-images/<x>.png is refused, nothing written outside the folder
    bad = {"kind": workshop_pack.UI_EDITS_KIND, "schema": 1, "sprites": {
        "Btn": {"file": "ui-images/../../evil.png"}, "Star": {"file": "elsewhere/Star.png"}}}
    z2 = _zip(tmp_path / "bad.zip", {"ui-edits.json": bad, "ui-images/../../evil.png": _png((w, h)),
                                     "elsewhere/Star.png": _png((w, h))})
    res2 = workshop_pack.import_textures(pack, z2, tmp_path / "r2", log=lambda *_: None)
    assert res2["ui_sprites"] == 0 and res2["summary"]["fail"] == 2
    assert not (tmp_path / "evil.png").exists() and not (tmp_path / "r2" / "2d").exists()


def _scene_fixture(pack):
    """The synthetic pack's lighting.json lacks m_AmbientIntensity and a camera: add them like the real capture."""
    p = pack / "lighting.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    sc = doc["scenes"][0]
    sc["render_settings"]["m_AmbientIntensity"] = 1.1
    sc["render_settings"]["m_AmbientMode"] = 0
    sc["cameras"] = [{"name": "Main Camera", "fov": 30.0, "euler": [3.0, 0.0, 0.0]}]
    p.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_scene_edits_import(pack, tmp_path):
    import numpy as np

    orig = _scene_fixture(pack)
    sc0 = orig["scenes"][0]
    sun0 = next(l for l in sc0["lights"] if l["name"] == "Sun")
    edits = {"kind": workshop_pack.SCENE_EDITS_KIND, "schema": 1, "scenes": {
        "Gameplay": {"lights": {"Sun": {"color": [1, 0.85, 0.7], "intensity_scale": 1.5, "yaw": 45},
                                "Moon": {"intensity_scale": 2}},
                     "ambient": {"intensity_scale": 0.5}},
        "Nowhere": {"ambient": {"intensity_scale": 2}},
    }}
    z = _zip(tmp_path / "scene-only.zip", {"scene-edits.json": edits})
    out = tmp_path / "reskin"
    res = workshop_pack.import_textures(pack, z, out, log=lambda *_: None)
    assert res["scene_changes"] == 4 and res["summary"]["fail"] == 2      # Moon + Nowhere
    doc = json.loads((out / "lighting.json").read_text(encoding="utf-8"))
    sc = doc["scenes"][0]
    sun = next(l for l in sc["lights"] if l["name"] == "Sun")
    assert sun["color"] == [1.0, 0.85, 0.7] and sun["use_color_temperature"] is False
    assert sun["intensity"] == round(sun0["intensity"] * 1.5, 4)
    assert sun["euler"] == [sun0["euler"][0], (sun0["euler"][1] + 45) % 360, sun0["euler"][2]]
    q = np.array(sun["rotation"])
    assert q[3] >= 0 and abs(np.linalg.norm(q) - 1) < 1e-5
    assert np.allclose(q, workshop_pack.euler_to_rotation(sun["euler"]))
    assert not np.allclose(q, sun0["rotation"], atol=1e-3)
    assert sc["render_settings"]["m_AmbientIntensity"] == round(1.1 * 0.5, 4)
    # never touched: camera, type, shadows, fog, everything else in the doc
    assert sc["cameras"] == sc0["cameras"]
    for k in ("type", "shadows", "range", "mode", "color_temperature"):
        assert sun[k] == sun0[k]
    for k, v in sc0["render_settings"].items():
        if k != "m_AmbientIntensity":
            assert sc["render_settings"][k] == v
    readme = (out / "unity" / "scene" / "README.txt").read_text(encoding="utf-8")
    assert "Intensity: 1.2 → 1.8" in readme and "Intensity Multiplier: 1.1 → 0.55" in readme
    assert "Use Color Temperature" not in readme                          # the synthetic Sun had it off already
    assert "Rotation" in readme and "Color:" in readme
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "scene:Gameplay" in report and "scene:Nowhere" in report and "light:Moon" in report

    # out-of-range values fail and change nothing; no lighting.json is written
    bad = {"kind": workshop_pack.SCENE_EDITS_KIND, "schema": 1, "scenes": {"Gameplay": {
        "lights": {"Sun": {"intensity_scale": 9, "yaw": 270, "color": [2, 0, 0]}}, "ambient": {"intensity_scale": 0.01}}}}
    res2 = workshop_pack.import_textures(pack, _zip(tmp_path / "bad.zip", {"scene-edits.json": bad}),
                                         tmp_path / "r2", log=lambda *_: None)
    assert res2["scene_changes"] == 0 and res2["summary"]["fail"] == 4
    assert not (tmp_path / "r2" / "lighting.json").exists()
    assert json.loads((pack / "lighting.json").read_text(encoding="utf-8")) == orig      # pack read-only

    # colour temperature on in the pack: turned off with a warn row
    orig["scenes"][0]["lights"][0]["use_color_temperature"] = True
    (pack / "lighting.json").write_text(json.dumps(orig), encoding="utf-8")
    only = {"kind": workshop_pack.SCENE_EDITS_KIND, "schema": 1,
            "scenes": {"Gameplay": {"lights": {"Sun": {"color": [0.5, 0.5, 1.0]}}}}}
    res3 = workshop_pack.import_textures(pack, _zip(tmp_path / "t.zip", {"scene-edits.json": only}),
                                         tmp_path / "r3", log=lambda *_: None)
    assert res3["scene_changes"] == 1 and res3["summary"]["fail"] == 0 and res3["summary"].get("warn", 0) >= 1
    sun3 = json.loads((tmp_path / "r3" / "lighting.json").read_text(encoding="utf-8"))["scenes"][0]["lights"][0]
    assert sun3["use_color_temperature"] is False and sun3["intensity"] == sun0["intensity"]
    assert sun3["rotation"] == sun0["rotation"]
    assert "Use Color Temperature" in (tmp_path / "r3" / "unity" / "scene" / "README.txt").read_text(encoding="utf-8")


def test_euler_to_rotation_synthetic(pack):
    """Recomputing from the synthetic pack's own euler reproduces its quaternion (Unity Z, X, Y order)."""
    import numpy as np
    sun = json.loads((pack / "lighting.json").read_text(encoding="utf-8"))["scenes"][0]["lights"][0]
    q = np.array(workshop_pack.euler_to_rotation(sun["euler"]))
    assert min(np.abs(q - sun["rotation"]).max(), np.abs(q + sun["rotation"]).max()) < 1e-3


# OPTIONAL REAL-DATA CHECK: reads the local Smashfest layer pack read-only when it exists; skipped otherwise.
REAL_LIGHTING = (Path(__file__).resolve().parents[1]
                 / "workspace" / "smash-fest-547-apkpure-9774a5" / "layerpack" / "lighting.json")


@pytest.mark.skipif(not REAL_LIGHTING.is_file(), reason="real Smashfest layer pack not present (optional real-data check)")
def test_euler_to_rotation_real_pack():
    import numpy as np
    doc = json.loads(REAL_LIGHTING.read_text(encoding="utf-8"))
    sc = next(s for s in doc["scenes"] if s["scene"] == "Gameplay")
    light = next(l for l in sc["lights"] if l["name"] == "Directional Light")
    q = np.array(workshop_pack.euler_to_rotation(light["euler"]))
    assert min(np.abs(q - light["rotation"]).max(), np.abs(q + light["rotation"]).max()) < 1e-3


def test_vfx_redrawn_sprite_goes_to_2d(pack, tmp_path):
    """A redrawn particle image that is also a 2D sprite of the pack is written at its sprite path for the validator."""
    sj = json.loads((pack / "2d" / "sprites.json").read_text(encoding="utf-8"))
    btn = next(s for s in sj["sprites"] if s["name"] == "Btn")
    edits = {"kind": workshop_pack.VFX_EDITS_KIND, "schema": 1, "effects": {},
             "images": {"redrawn": {"Btn": {"file": "vfx-images/Btn.png", "alpha": "keep"}}}}
    z = _zip(tmp_path / "fx.zip", {"vfx-edits.json": edits,
                                   "vfx-images/Btn.png": _png(tuple(btn["size_px"]), (9, 9, 9, 255))})
    out = tmp_path / "reskin"
    res = workshop_pack.import_textures(pack, z, out, log=lambda *_: None)
    assert res["vfx_images"] == 1
    assert (out / "2d" / "sprites" / "Btn.png").read_bytes() == (out / "unity" / "vfx" / "Btn.png").read_bytes()
    readme = (out / "unity" / "vfx" / "README.txt").read_text(encoding="utf-8")
    assert btn["guid"] in readme and "không có trong layer pack" not in readme
    assert "changed:Btn.png" in (out / "report.md").read_text(encoding="utf-8")


def _looks_pack(root):
    """A hand-made layer pack: Toon on two objects and a rig, a .mat beside it like workspace/<job>/unity_project."""
    def mat(name, file):
        return {"name": name, "record": {
            "name": name, "file": file, "shader": {"name": "Toony Colors Pro 2/Hybrid Shader 2"},
            "floats": {"_RimMin": 0.5, "_UseRim": 1, "_UseOutline": 0, "_SpecularType": 0},
            "ints": {}, "colors": {"_SColor": [0.6, 0.2, 0, 1]}, "textures": {},
            "keywords": ["TCP2_RIM_LIGHTING"], "keywords_inactive": ["TCP2_SPECULAR_STYLIZED"]},
            "layers": [
                {"id": "rim", "enabled": True, "gate": ["_UseRim"], "params": [
                    {"name": "_UseRim", "value": 1, "toggle": True, "keyword": "TCP2_RIM_LIGHTING"},
                    {"name": "_RimMin", "value": 0.5, "range": [0, 2]}]},
                {"id": "outline", "enabled": False, "gate": ["_UseOutline"], "params": [
                    {"name": "_UseOutline", "value": 0, "toggle": True, "keyword": None}]},
                {"id": "specular", "enabled": True, "gate": ["_UseSpecular"], "params": [
                    {"name": "_SpecularType", "value": 0, "enum": [{"label": "GGX", "keyword": None},
                                                                  {"label": "Stylized", "keyword": "TCP2_SPECULAR_STYLIZED"}]}]},
                {"id": "shading", "enabled": True, "gate": [], "params": [{"name": "_SColor", "value": [0.6, 0.2, 0, 1]}]}],
            "unknown": []}
    pack = root / "layerpack"
    for rel in ("objects/Jar/layers.json", "objects/JarBig/layers.json", "rigs/Gun/layers.json"):
        (pack / rel).parent.mkdir(parents=True, exist_ok=True)
        m = mat("Toon", "Assets/Material/Toon.mat") if "Gun" not in rel else mat("GunMat", "Assets/Material/GunMat.mat")
        (pack / rel).write_text(json.dumps({"schema": 1, "materials": [m]}), encoding="utf-8")
    src = root / "unity_project" / "ExportedProject" / "Assets" / "Material" / "Toon.mat"
    src.parent.mkdir(parents=True)
    src.write_text("\n".join([
        "%YAML 1.1", "--- !u!21 &2100000", "Material:", "  m_Name: Toon",
        "  m_ValidKeywords:", "  - TCP2_RIM_LIGHTING", "  m_InvalidKeywords:", "  - TCP2_SPECULAR_STYLIZED",
        "  m_SavedProperties:", "    serializedVersion: 3", "    m_TexEnvs:", "      _BaseMap:",
        "        m_Texture: {fileID: 0}", "    m_Ints: []", "    m_Floats:", "      _RimMin: 0.5", "      _SpecularType: 0",
        "      _UseOutline: 0", "      _UseRim: 1", "    m_Colors:", "      _SColor: {r: 0.6, g: 0.2, b: 0, a: 1}",
        "  m_BuildTextureStacks: []", ""]), encoding="utf-8")
    return pack


def test_looks_import(tmp_path):
    pack = _looks_pack(tmp_path)
    doc = {"kind": "smashfest-looks", "schema": 2, "materials": {
        "Toon": {"file": "Assets/Material/Toon.mat", "shader": "Toony Colors Pro 2/Hybrid Shader 2",
                 "properties": {"_SColor": [0.1, 0.2, 0.9, 1], "_RimMin": 0.25, "_UseOutline": 1, "_UseRim": 0,
                                "_SpecularType": 1, "_Ghost": 3},
                 "keywords": {"enable": [], "disable": ["TCP2_RIM_LIGHTING"]}},
        "GunMat": {"properties": {"_RimMin": 7, "_SColor": [1, 0, 0]}},
        "Nope": {"properties": {"_RimMin": 1}}}}
    zip_path = _zip(tmp_path / "x.zip", {"smashfest-looks.json": doc})
    res = workshop_pack.import_textures(pack, zip_path, tmp_path / "out", log=lambda *_: None)
    out = tmp_path / "out"
    assert res["materials"] == 1 and not res["ok"]
    for obj in ("Jar", "JarBig"):
        m = json.loads((out / "objects" / obj / "layers.json").read_text(encoding="utf-8"))["materials"][0]
        r = m["record"]
        assert r["colors"]["_SColor"] == [0.1, 0.2, 0.9, 1] and r["floats"]["_RimMin"] == 0.25
        assert r["floats"]["_SpecularType"] == 1 and "_Ghost" not in r["floats"]
        assert r["keywords"] == ["TCP2_SPECULAR_STYLIZED"] and r["keywords_inactive"] == []
        layers = {la["id"]: la for la in m["layers"]}
        assert layers["outline"]["enabled"] and not layers["rim"]["enabled"]
        assert layers["rim"]["params"][1]["value"] == 0.25
    assert not (out / "rigs").exists()                       # GunMat: every value refused, nothing written
    text = (out / "unity" / "materials" / "Toon.mat").read_text(encoding="utf-8")
    assert "      _RimMin: 0.25" in text and "      _UseOutline: 1" in text and "      _SpecularType: 1" in text
    assert "      _SColor: {r: 0.1, g: 0.2, b: 0.9, a: 1}" in text
    assert "  m_ValidKeywords:\n  - TCP2_SPECULAR_STYLIZED\n  m_InvalidKeywords: []" in text
    assert "m_TexEnvs:\n      _BaseMap:\n        m_Texture: {fileID: 0}" in text
    readme = (out / "unity" / "materials" / "README.txt").read_text(encoding="utf-8")
    assert "_RimMin: 0.5 → 0.25" in readme and "+TCP2_SPECULAR_STYLIZED" in readme and "−TCP2_RIM_LIGHTING" in readme
    rep = (out / "report.md").read_text(encoding="utf-8")
    for needle in ("_Ghost: chất liệu gốc không có thuộc tính này", "_RimMin = 7 ngoài khoảng 0–2",
                   "_SColor: màu không hợp lệ", "chất liệu không có trong gói gốc", "bật thêm lớp outline",
                   "dùng ở 2 vật: Jar, JarBig", "material_edit:Toon"):
        assert needle in rep, needle


def test_looks_rig_and_unchanged(tmp_path):
    pack = _looks_pack(tmp_path)
    doc = {"kind": "smashfest-looks", "materials": {"GunMat": {"properties": {"_SColor": [0, 0, 0, 1]}},
                                                     "Toon": {"properties": {"_RimMin": 0.5}}}}
    res = workshop_pack.import_looks(pack, doc, tmp_path / "out", log=lambda *_: None)
    assert res["materials"] == 1 and res["mat_files"] == 0
    gun = json.loads((tmp_path / "out" / "rigs" / "Gun" / "layers.json").read_text(encoding="utf-8"))
    assert gun["materials"][0]["record"]["colors"]["_SColor"] == [0, 0, 0, 1]
    msgs = {(c["object"], c["check"]): c["message"] for c in res["checks"]}
    assert "không thấy file .mat gốc" in msgs[("material:GunMat", "mat_file")]
    assert "không có giá trị nào khác gốc" in msgs[("material:Toon", "unchanged")]


def test_patch_mat_keyword_forms():
    text, missing = workshop_pack.patch_mat("  m_ValidKeywords: []\n  m_InvalidKeywords: [A, B]\n    m_Floats:\n      _X: 1\n",
                                            {"_X": 0.5, "_Y": 2}, {}, ["B"], [])
    assert text == "  m_ValidKeywords:\n  - B\n  m_InvalidKeywords:\n  - A\n    m_Floats:\n      _X: 0.5\n"
    assert missing == ["_Y"]
    old, _ = workshop_pack.patch_mat("  m_ShaderKeywords: K1 K2\n", {}, {}, ["K3"], ["K1"])
    assert old == "  m_ShaderKeywords: K2 K3\n"
