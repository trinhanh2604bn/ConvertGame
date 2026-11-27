import json

from PIL import Image

from convertgame.visual_audit import compare
from convertgame.studio import Studio


def test_visual_comparison_keeps_aspect_and_localizes_difference(tmp_path):
    ref, actual, out = (tmp_path / n for n in ("ref.png", "actual.png", "diff.png"))
    Image.new("RGB", (100, 200), "green").save(ref)
    Image.new("RGB", (200, 200), "green").save(actual)
    audit = compare(ref, actual, out)
    assert audit["aspect_error"] == 1
    assert audit["status"] == "requires_visual_review"
    assert audit["region_mean_error"]["top"] > 0
    assert Image.open(out).size == (300, 226)
    audit = compare(ref, ref, out)
    assert all(v == 0 for v in audit["region_mean_error"].values())


def test_visual_task_cannot_be_approved_from_similarity_alone():
    task = {"title": "UI gameplay ref_01"}
    assert Studio._visual_findings(task, {"visual_review": "match"}, [{"score": 100, "named": False}])
    assert Studio._visual_findings(task, {"visual_review": "different", "visual_differences": ["wrong basket"]}, [{"named": True}])[0]["severity"] == "blocking"
    assert not Studio._visual_findings(task, {"visual_review": "match"}, [{"named": True}])
    assert not Studio._visual_findings({"title": "Save coins"}, {}, [])


def test_all_required_screens_need_named_captures():
    task = {"title": "UI", "reference_ids": ["ref_01", "ref_02"]}
    assert Studio._visual_findings(task, {"visual_review": "match"}, [{"named": True, "ref": "ref_01"}])
    assert not Studio._visual_findings(task, {"visual_review": "match"}, [
        {"named": True, "ref": "ref_01"}, {"named": True, "ref": "ref_02"}])


def test_match_cannot_override_visible_differences_or_wrong_viewport():
    task = {"title": "UI", "reference_ids": ["ref_01"]}
    pair = {"named": True, "ref": "ref_01", "visual_audit": {"aspect_error": .22}}
    assert Studio._visual_findings(task, {"visual_review": "match"}, [pair])
    pair["visual_audit"]["aspect_error"] = 0
    assert Studio._visual_findings(task, {"visual_review": "match", "visual_differences": ["wrong basket asset"]}, [pair])
    assert not Studio._visual_findings(task, {"visual_review": "match", "visual_differences": []}, [pair])


def test_retry_assets_keeps_successful_outputs_and_failure_evidence(tmp_path):
    ws = tmp_path / "game"
    ws.mkdir()
    studio = Studio(ws)
    path = studio.dir / "asset_requests.json"
    successful = {"id": "good", "status": "done", "files": ["original.png"]}
    path.write_text(json.dumps([successful, {"id": "bad", "status": "failed", "error": "provider connection failed",
                                            "ref": "ref_02", "box": [.1, .2, .8, .4]}]))
    studio.retry_failed_assets()
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert rows[0] == successful
    assert rows[1]["status"] == "queued" and rows[1]["failures"][0]["error"] == "provider connection failed"
    assert rows[1]["box"] == [.1, .2, .8, .4]
    studio.retry_failed_assets()
    assert len(json.loads(path.read_text(encoding="utf-8"))[1]["failures"]) == 1


def test_delivery_queues_visual_work_instead_of_claiming_done(tmp_path, monkeypatch):
    ws = tmp_path / "game"
    ws.mkdir()
    (ws / "ui_reference.json").write_text(json.dumps({"screens": [{"id": "ref_01"}]}))
    s = Studio(ws)
    s.state.update(status="running", phase="work", plan=[{"id": 1, "title": "Existing", "status": "done"}])
    assert s._work()
    assert s.state["phase"] == "work"
    task = s.state["plan"][-1]
    assert task["visual_delivery"] and task["reference_ids"] == ["ref_01"]
    s.queue_visual_reconstruction()
    assert len(s.state["plan"]) == 2
    task.update(status="done", visual_verified_refs=["ref_01"], commit="current")
    monkeypatch.setattr(s, "_git", lambda *a: "current")
    assert s._visual_delivery_ready()
    monkeypatch.setattr(s, "_git", lambda *a: "newer")
    assert not s._visual_delivery_ready()
    assert s.state["plan"][-1]["status"] == "todo"
