from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw

from convertgame import ingredients, screens


def _frame(kind: str, shift: int = 0) -> Image.Image:
    im = Image.new("RGB", (180, 320), (150, 190, 160))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 120, 180, 320), fill=(230, 200, 160))  # board
    for i in range(6):
        x = (i * 37 + shift * 11) % 170
        d.ellipse((x, 160 + i * 20, x + 30, 190 + i * 20), fill=(200, 60 + i * 30, 90))
    if kind == "popup":
        im = Image.blend(im, Image.new("RGB", im.size, (0, 0, 0)), 0.55)
        d = ImageDraw.Draw(im)
        d.rectangle((30, 250, 150, 285), fill=(230, 40, 40))
        d.text((60, 90), "FAIL", fill=(255, 120, 60))
    return im


def test_similarity_separates_screens_and_tolerates_states():
    play_a, play_b, popup = _frame("play"), _frame("play", 3), _frame("popup")
    assert screens.similarity(play_a, play_a) == 100
    assert screens.similarity(play_a, play_b) > screens.similarity(play_a, popup) + 15


def test_segments_cluster_and_drop_transitions():
    hashes = [1] * 6 + [2 ** 255 - 1] + [1] * 2 + [2 ** 200 - 1] * 4
    segs = screens._segments(hashes, fps=2)
    assert [round(s["end"] - s["start"], 1) for s in segs] == [3.0, 1.0, 2.0]  # the 1-frame flash is dropped
    clusters = screens._cluster(segs)
    assert len(clusters) == 2 and clusters[0]["duration"] == 4.0 and len(clusters[0]["segments"]) == 2


@pytest.mark.skipif(not shutil.which("ffmpeg") and not __import__("convertgame.audio", fromlist=["x"]).ffmpeg_exe(),
                    reason="ffmpeg required")
def test_extract_screens_from_video(tmp_path):
    from convertgame.audio import ffmpeg_exe
    frames = tmp_path / "f"
    frames.mkdir()
    seq = [("play", i) for i in range(10)] + [("popup", 0)] * 6
    for i, (k, sh) in enumerate(seq):
        _frame(k, sh).save(frames / f"{i:03d}.png")
    video = tmp_path / "g.mp4"
    subprocess.run([ffmpeg_exe(), "-loglevel", "error", "-framerate", "2", "-i", str(frames / "%03d.png"),
                    "-pix_fmt", "yuv420p", str(video), "-y"], check=True)
    out = screens.extract_screens(video, tmp_path / "v", log=lambda *_: None)
    assert len(out) == 2 and out[0]["first"] < out[1]["first"]  # gameplay states grouped, popup separate
    assert (tmp_path / "v" / out[1]["file"]).exists() and (tmp_path / "v" / "screens" / "contact_sheet.jpg").exists()


def _ws(tmp_path):
    ws = tmp_path / "ws"
    vd = ws / "videos" / "vid1" / "screens"
    vd.mkdir(parents=True)
    _frame("play").save(vd / "screen_01.jpg")
    _frame("popup").save(vd / "screen_02.jpg")
    (ws / "videos" / "vid1" / "screens.json").write_text(json.dumps({"screens": [
        {"file": "screens/screen_01.jpg", "t": 1, "duration": 9, "name": "Gameplay", "kind": "gameplay"},
        {"file": "screens/screen_02.jpg", "t": 9, "duration": 2, "name": "Fail", "kind": "popup",
         "layout": [{"element": "TRY AGAIN", "position": "bottom"}]}]}), encoding="utf-8")
    (ws / "manifest.json").write_text(json.dumps({"assets": [
        {"type": "audio", "subtype": "sfx", "path": "a/Pop.wav"}, {"type": "audio", "subtype": "bgm", "path": "a/Bgm.ogg"},
        {"type": "sprite", "path": "s/Btn_Red.png"}, {"type": "sprite", "path": "s/Cat.png"},
        {"type": "sprite", "path": "r/x.png", "origin": "regenerated"}]}), encoding="utf-8")
    (ws / "kit.json").write_text(json.dumps({"ui": {"particles": [{"object": "Confetti"}],
                                                    "texts": [{"text": "TRY AGAIN"}, {"text": "12"}]}}), encoding="utf-8")
    return ws


def test_reference_and_coverage(tmp_path):
    ws = _ws(tmp_path)
    ref = screens.build_ui_reference(ws)
    assert [r["id"] for r in ref["screens"]] == ["ref_01", "ref_02"]
    md = (ws / "ui_reference.md").read_text(encoding="utf-8")
    assert "GIỐNG Y CHANG" in md and "reference/ref_02.jpg" in md and "TRY AGAIN" in md
    inv = ingredients.inventory(ws)
    assert inv["audio"] == ["Bgm", "Pop"] and inv["sprites"] == ["Btn_Red", "Cat"] and inv["texts"] == ["TRY AGAIN"]
    build = ws / "build"
    build.mkdir()
    ingredients.merge_seen(build, {"audio": ["Pop"], "sprites": ["Btn_Red"], "texts": ["TRY AGAIN"]}, 1)
    ingredients.merge_seen(build, {"audio": ["Pop", "Bgm"]}, 2)
    shot = build / "ref_02.png"
    _frame("popup", 1).save(shot)
    pairs = ingredients.match_references(ws, build, [shot], 2)
    assert pairs[0]["ref"] == "ref_02" and pairs[0]["named"] and pairs[0]["score"] >= ingredients.MATCH_OK
    cov = ingredients.coverage(ws, build)
    assert cov["audio"] == {"total": 2, "used": 2, "missing": []}
    assert cov["sprites"]["missing"] == ["Cat"] and cov["screens"]["used"] == 1 and cov["particles"]["used"] == 0
    assert "Âm thanh đã phát: 2/2" in ingredients.coverage_text(cov)
    assert "Btn_Red" in ingredients.inventory_markdown(ws)


def test_reference_matching_tracks_actual_state_and_current_evidence(tmp_path):
    ws = _ws(tmp_path)
    refs = screens.build_ui_reference(ws)
    state = ws / "videos/vid1/screens/alternate.png"
    Image.new("RGB", (180, 320), "blue").save(state)
    refs["screens"][0]["states"] = ["screens/alternate.png"]
    (ws / "ui_reference.json").write_text(json.dumps(refs), encoding="utf-8")
    build = ws / "build"
    build.mkdir()
    shot = build / "ref_01.png"
    Image.open(state).save(shot)
    pair = ingredients.match_references(ws, build, [shot], 8)[0]
    assert pair["ref_path"] == "vid1/screens/alternate.png"
    assert (build / "shots" / pair["visual_audit"]["comparison"]).exists()
    assert json.loads((build / "ref_matches_current.json").read_text())["task"] == 8
    unknown = build / "ref_99.png"
    Image.open(state).save(unknown)
    assert ingredients.match_references(ws, build, [unknown], 9) == []
