from __future__ import annotations

import json

from convertgame import brief


def _ws(tmp_path):
    (tmp_path / "rules_spec.json").write_text(json.dumps({
        "genre": "Puzzle", "rules": [{"id": "R1", "when": "tap cat", "then": "cat flies 0.25s"},
                                     {"id": "R2", "when": "buffer full", "then": "lose"}],
        "win_conditions": ["all targets filled"], "lose_conditions": ["buffer full"],
        "state_variables": [{"name": "coins", "initial": "300"}],
        "open_questions": [{"question": "Price grows how?", "how_to_verify": "play"}]}), encoding="utf-8")
    (tmp_path / "feel_profile.json").write_text(json.dumps({
        "summary": ["snappy"], "timing_params": [{"param": "Item.moveDuration", "values": [0.25], "where": ["Item"]}]}),
        encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"assets": [
        {"type": "sprite", "path": "a.png"}, {"type": "audio", "subtype": "bgm", "path": "b.wav"},
        {"type": "data", "subtype": "level", "path": "l.json"}], "fingerprint": {"engine": "unity"}}), encoding="utf-8")
    (tmp_path / "gdd.md").write_text("# GDD", encoding="utf-8")
    return tmp_path


def test_default_brief_and_overview(tmp_path):
    ws = _ws(tmp_path)
    b = brief.load_brief(ws)
    assert [r["id"] for r in b["rules"]] == ["R1", "R2"] and b["params"][0]["original"] == 0.25 and not b["accepted"]
    o = brief.overview(ws)
    assert o["counts"] == {"sprites": 1, "music": 1, "levels": 1} and o["levels"] == 1 and o["gdd"] == "# GDD"
    assert o["studio_status"] == "new" and o["rules"]["genre"] == "Puzzle"


def test_edit_accept_writes_brief_md(tmp_path):
    ws = _ws(tmp_path)
    b = brief.load_brief(ws)
    b["rules"][0]["then"] = "cat flies 0.4s"
    b["rules"][1]["keep"] = False
    b["params"][0]["value"] = 0.4
    b["monetization"] = "mock"
    b["answers"] = {"0": "x2 each time"}
    b["notes"] = "Level 1-5 first"
    b["hack"] = "ignored"
    saved = brief.save_brief(ws, {**b, "accepted": True})
    assert saved["accepted"] and "hack" not in saved
    md = brief.write_brief_md(ws, saved).read_text(encoding="utf-8")
    assert "**R1** ✏️ (producer sửa): khi tap cat → cat flies 0.4s" in md
    assert "~~R2~~ **BỎ luật này**" in md and "`Item.moveDuration`: 0.25 → **0.4**" in md
    assert "mô phỏng" in md and "Price grows how? → **x2 each time**" in md and "Level 1-5 first" in md
    brief.save_gdd(ws, "# GDD v2")
    assert (ws / "gdd.orig.md").read_text(encoding="utf-8") == "# GDD" and brief.overview(ws)["gdd_edited"]
    assert brief.load_brief(ws)["rules"][0]["then"] == "cat flies 0.4s"
