from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
from convertgame import screens, uimatch, unity_run  # noqa: E402


def _sprite(path: Path, w=120, h=90, seed=0) -> None:
    """Distinct coarse pattern per seed (survives downscaling to the 360 px working size)."""
    rng = np.random.default_rng(seed)
    cells = rng.integers(0, 255, (3, 4, 3), dtype=np.uint8)
    img = np.zeros((h, w, 4), np.uint8)
    img[:, :, :3] = cv2.resize(cells, (w, h), interpolation=cv2.INTER_NEAREST)
    img[:, :, 3] = 255
    cv2.imwrite(str(path), img)


def _screen(path: Path, sprites: list[tuple[Path, int, int, float]], size=(720, 1568)) -> None:
    W, H = size
    scr = np.full((H, W, 3), (120, 170, 120), np.uint8)
    for sp, x, y, s in sprites:
        t = cv2.imread(str(sp), cv2.IMREAD_UNCHANGED)
        t = cv2.resize(t, (int(t.shape[1] * s), int(t.shape[0] * s)))
        scr[y:y + t.shape[0], x:x + t.shape[1]] = t[:, :, :3]
    cv2.imwrite(str(path), scr)


def test_locate_and_compare_report_offsets(tmp_path):
    a, b = tmp_path / "Btn_Play.png", tmp_path / "Icon_Coin.png"
    _sprite(a, seed=1)
    _sprite(b, 100, 100, seed=2)
    ref = tmp_path / "ref.jpg"
    _screen(ref, [(a, 100, 300, 1.0), (b, 450, 900, 1.0)])
    els = uimatch.locate(ref, [a, b], ref_width=720)
    assert {e["sprite"] for e in els} == {"Btn_Play", "Icon_Coin"}
    box = next(e for e in els if e["sprite"] == "Btn_Play")["box"]
    assert abs(box[0] - 100 / 720) < 0.02 and abs(box[1] - 300 / 1568) < 0.02

    same = uimatch.compare(ref, ref, els, tmp_path / "same.png")
    assert same["elements_ok"] == 2 and (tmp_path / "same.png").exists()

    shot = tmp_path / "shot.png"  # coin moved 60 px right (720 wide → ~90 px at 1080), button missing
    _screen(shot, [(b, 510, 900, 1.0)])
    cmp = uimatch.compare(shot, ref, els)
    rows = {r["sprite"]: r for r in cmp["elements"]}
    assert rows["Btn_Play"]["status"] == "missing"
    assert rows["Icon_Coin"]["status"] in ("off", "moved") and 70 <= rows["Icon_Coin"]["dx_px"] <= 110
    txt = uimatch.text(cmp)
    assert "Btn_Play" in txt and "phải" in txt


def test_aspect_warning_and_shot_size(tmp_path):
    ref, shot = tmp_path / "r.jpg", tmp_path / "s.png"
    _screen(ref, [])
    _screen(shot, [], size=(540, 960))
    assert "Tỉ lệ" in uimatch.compare(shot, ref, []).get("warning", "")
    vdir = tmp_path / "videos" / "v1" / "screens"
    vdir.mkdir(parents=True)
    (vdir / "screen_01.jpg").write_bytes(ref.read_bytes())
    (tmp_path / "ui_reference.json").write_text(json.dumps(
        {"screens": [{"id": "ref_01", "video_dir": "v1", "file": "screens/screen_01.jpg"}]}), encoding="utf-8")
    assert unity_run.shot_size(tmp_path) == "441x960"


def test_version_warning_in_reference_markdown():
    md = screens.reference_markdown([{"id": "ref_01", "elements": [{"sprite": "X", "box": [0, 0, .1, .1], "score": .9}]}],
                                    version_warning=True)
    assert "PHIÊN BẢN KHÁC" in md and "`X` @" in md
    assert "PHIÊN BẢN KHÁC" not in screens.reference_markdown([{"id": "ref_01"}])
