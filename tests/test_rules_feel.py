from __future__ import annotations

import json
import subprocess

import pytest

from convertgame.audio import ffmpeg_exe
from convertgame.feel import classify, evaluate
from convertgame.rules import difficulty_curve, level_features, spearman


def _k(t, v, i=0.0, o=0.0):
    return {"t": t, "v": v, "in": i, "out": o}


def test_curve_classification():
    linear = [_k(0, 0, 1, 1), _k(1, 1, 1, 1)]
    assert classify(linear)["kind"] == "linear"
    assert abs(evaluate(linear, 0.5) - 0.5) < 1e-6
    ease_in_out = [_k(0, 0), _k(1, 1)]  # flat tangents = smoothstep
    assert classify(ease_in_out)["kind"] == "ease-in-out"
    # the popup curve from Kitty Jam: rises past 1 then settles back
    back = [_k(0, 0, 2, 2), _k(0.6, 1.0925, 0.8, 0.8), _k(1, 1, 0, 0)]
    c = classify(back)
    assert c["kind"] == "overshoot (back)" and 9 < c["overshoot_pct"] < 15
    pulse = [_k(0, 1), _k(0.5, 1.3), _k(1, 1)]
    assert classify(pulse)["kind"] == "pulse"


def _level(name, containers, colors):
    objs = [{"name": f"c{i}", "path": f"{name}/c{i}", "position": [0, 0, 0],
             "components": {"ItemContainerSetup": {"ContainerItemsInfo": [{"itemColor": i % colors, "itemCount": 2}]},
                            "ItemContainer": {}}} for i in range(containers)]
    objs.append({"name": "EmptyAreaController", "path": f"{name}/E", "position": None,
                 "components": {"EmptyAreaController": {"ItemAreaMoveDuration": 0.15}}})
    return {"name": name, "objects": objs}


def test_difficulty_curve(tmp_path):
    lv = tmp_path / "output" / "levels"
    lv.mkdir(parents=True)
    sizes = [2, 4, 6, 3, 10, 12, 14, 16]  # level 4 is a deliberate breather
    for i, n in enumerate(sizes, 1):
        (lv / f"Level {i}.json").write_text(json.dumps(_level(f"Level {i}", n, 2 + i // 3)))
    (lv / "LevelBase.json").write_text(json.dumps(_level("LevelBase", 1, 1)))
    f = level_features(_level("x", 3, 2))
    assert f["count:ItemContainer"] == 3 and f["distinct:ItemContainerSetup.ContainerItemsInfo.itemColor"] == 2
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)

    r = difficulty_curve(tmp_path, log=lambda *_: None)
    assert r["levels"] == 8 and "count:ItemContainer" in r["drivers"]
    d = json.loads((tmp_path / "difficulty.json").read_text(encoding="utf-8"))
    assert d["not_in_curve"] == ["LevelBase"]
    assert [x["level"] for x in d["levels"]][:2] == ["Level 1", "Level 2"]  # natural order
    assert d["levels"][-1]["score"] == 100.0
    assert any(x["tag"] == "breather" and x["level"] == "Level 4" for x in d["levels"])
    assert (tmp_path / "output" / "feel" / "difficulty.png").exists()


@pytest.mark.skipif(not ffmpeg_exe(), reason="needs ffmpeg")
def test_video_measurements(tmp_path):
    from convertgame.video import probe_duration, scene_changes, sound_onsets
    exe = ffmpeg_exe()
    v = tmp_path / "clip.mp4"
    # 3 colour cuts + 3 short beeps separated by silence
    subprocess.run([exe, "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=red:s=160x120:d=2,format=yuv420p",
                    "-f", "lavfi", "-i", "color=blue:s=160x120:d=2,format=yuv420p",
                    "-f", "lavfi", "-i", "color=green:s=160x120:d=2,format=yuv420p",
                    "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,2),0.3),sin(2*PI*880*t),0)':d=6",
                    "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a",
                    "-c:v", "libx264", "-c:a", "aac", str(v)], check=True, capture_output=True)
    assert 5.5 < probe_duration(exe, v) < 6.5
    scenes = scene_changes(exe, v, tmp_path / "frames")
    assert len(scenes) >= 2 and all((tmp_path / s["frame"]).exists() for s in scenes)
    onsets = sound_onsets(exe, v)
    assert len(onsets) >= 2
