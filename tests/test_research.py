from __future__ import annotations

import importlib
import json

from convertgame import research


def _ws(tmp_path):
    ws = tmp_path / "ws"
    (ws / "build").mkdir(parents=True)
    (ws / "rules_spec.md").write_text("R8: khi EmptyArea đầy → thua, trừ 1 tim\n", encoding="utf-8")
    (ws / "gdd.md").write_text("intro\n" * 50 + "EmptyAreaExtender giá 50 coin, tăng gấp đôi\n" + "x\n" * 50, encoding="utf-8")
    return ws


def test_evidence_contains_matching_slices(tmp_path):
    ws = _ws(tmp_path)
    ev = research.evidence(ws, "Giá EmptyAreaExtender tăng thế nào?")
    assert "<rules_spec.md>" in ev and "EmptyAreaExtender giá 50 coin" in ev and "intro\nintro\nintro\nintro\nintro\nintro" not in ev


def test_request_and_process(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    build = ws / "build"
    monkeypatch.setenv("CONVERTGAME_STUDIO_DIR", str(build))
    monkeypatch.setenv("CONVERTGAME_AGENT", "gpt")
    import convertgame.studio_mcp as m
    m = importlib.reload(m)
    assert "kind must be" in m.request_ingredient("guess")
    assert "precise question" in m.request_ingredient("ask", "giá?")
    assert m.request_ingredient("ask", "Giá EmptyAreaExtender tăng thế nào sau mỗi lần mua?").startswith("Queued")
    assert "already made" in m.request_ingredient("ask", "giá emptyareaextender tăng thế nào sau mỗi lần mua?")
    import convertgame.gdd as gdd
    seen = {}
    monkeypatch.setattr(gdd, "ask", lambda system, user, **kw: (seen.setdefault("user", user) and "Gấp đôi mỗi lần (`gdd.md`)", "fake"))
    done = research.process(ws, build)
    assert done[0]["status"] == "done" and done[0]["by"] == "fake" and "EmptyAreaExtender giá 50" in seen["user"]
    md = (ws / done[0]["answer"]).read_text(encoding="utf-8")
    assert "Gấp đôi mỗi lần" in md and "Yêu cầu bởi gpt" in md
    reqs = json.loads((build / "ingredient_requests.json").read_text(encoding="utf-8"))
    reqs.append({"id": "x2", "kind": "ask", "question": "another precise question here", "status": "queued"})
    (build / "ingredient_requests.json").write_text(json.dumps(reqs), encoding="utf-8")
    assert research.process(ws, build, max_per_build=1)[0]["status"] == "limit"


def test_specialists_follow_the_task():
    from convertgame.studio import Studio
    pick = Studio._specialists(None, {"title": "Popup và âm thanh", "goal": "confetti", "acceptance": []})
    assert "unity-ui-specialist" in pick and "sound-designer" in pick and "technical-artist" in pick
    assert "unity-specialist.md" in Studio._specialists(None, {"title": "Khởi tạo", "goal": "x", "acceptance": []})
