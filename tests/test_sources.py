from __future__ import annotations

import json

from convertgame import sources


def _ws(tmp_path):
    (tmp_path / "gdd.md").write_text("# GDD\n## 1. Tổng quan\ntext\n## 2. Luật\n### 2.1. Core loop\na\n### 2.2. Tham số\nb\n",
                                     encoding="utf-8")
    (tmp_path / "rules_spec.json").write_text(json.dumps({"rules": [{"id": "R1", "when": "a", "then": "b"}]}), encoding="utf-8")
    (tmp_path / "kit.json").write_text(json.dumps({"checklist": [
        {"group": "UI", "name": "Font", "status": "ok"}, {"group": "3D", "name": "Mesh", "status": "na"}]}), encoding="utf-8")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "code_map.json").write_text("{}", encoding="utf-8")
    (tmp_path / "ui_reference.json").write_text(json.dumps({"screens": [{"id": "ref_01", "name": "Level"}]}), encoding="utf-8")
    return tmp_path


def test_gdd_leaf_sections():
    ids = [s["id"] for s in sources.gdd_sections("## 1. A\nx\n## 2. B\n### 2.1. C\ny\n### 2.2. D\n")]
    assert ids == ["GDD-1", "GDD-2.1", "GDD-2.2"]


def test_catalog_and_coverage(tmp_path):
    ws = _ws(tmp_path)
    ids = {i["id"] for i in sources.catalog(ws)}
    assert {"GDD-1", "GDD-2.1", "GDD-2.2", "R1", "K1", "code", "ref_01"} <= ids and "K2" not in ids
    plan = [{"status": "done", "sources": ["R1", "GDD-1"]},
            {"status": "todo", "source_tasks": [{"sources": ["code"]}], "sources": ["ref_01"]},
            {"status": "skipped", "sources": ["K1"]}]
    cov = sources.coverage(ws, plan)
    assert set(cov["missing"]) == ids - {"R1", "GDD-1", "code", "ref_01"}
    assert cov["by_group"]["gdd"] == [2, 4]
    md = sources.markdown(ws)
    assert "`GDD-2.1`" in md and "Checklist" in md and "`ref_01`" in md
    assert "`R1`: khi a → b" in sources.task_sources_text(ws, ["R1", "X9"]) + "\n"
