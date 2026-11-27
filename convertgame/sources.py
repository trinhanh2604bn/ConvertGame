"""Mandatory build sources: every prepared ingredient becomes an id the plan, the tasks and the review must cover.

Groups follow the project sidebar (Nguyên liệu) plus the APK source and the gameplay video:
- asset:<category>   Asset tab (manifest / ingredients.md)
- K<n>               Checklist nguyên liệu (kit.json checklist, items not "na")
- R<n> / feel        Rule & Feel (rules_spec.json, feel_checklist.md)
- GDD-<n.n> / code   Code & GDD (gdd.md sections, recovered APK code: code_map, dump.cs, string literals)
- nodecanvas         Ảnh → Asset (NodeCanvas regenerated assets)
- ref_XX / video     gameplay video (reference screens, AI video analysis)

The PM tags each task with the ids it implements; uncovered ids are sent back to the PM and shown to the producer.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

GROUPS = [("asset", "🖼️ Asset"), ("checklist", "🧺 Checklist nguyên liệu"), ("rule", "🎮 Rule & Feel"),
          ("gdd", "📜 Code & GDD"), ("image", "🪄 Ảnh → Asset"), ("video", "🎬 Video gameplay")]


def _json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def gdd_sections(text: str) -> list[dict]:
    """Leaf sections of the GDD: '### 2.1. …' (or '## 3. …' when it has no subsections)."""
    heads = [(m.start(), len(m.group(1)), m.group(2).strip()) for m in re.finditer(r"(?m)^(#{2,3})\s+(.+)$", text)]
    out = []
    for i, (pos, level, title) in enumerate(heads):
        nxt = heads[i + 1] if i + 1 < len(heads) else None
        if level == 2 and nxt and nxt[1] == 3:
            continue  # parent of subsections: the subsections are the sources
        num = re.match(r"(\d+(?:\.\d+)*)", title)
        sid = f"GDD-{num.group(1).rstrip('.')}" if num else f"GDD-s{i + 1}"
        body = text[pos:nxt[0] if nxt else len(text)]
        out.append({"id": sid, "title": title[:120], "where": f"gdd.md § {title[:80]}", "size": len(body)})
    return out


def catalog(ws: Path) -> list[dict]:
    """Every mandatory source item: {id, group, title, where}."""
    ws = Path(ws)
    items: list[dict] = []

    def add(group, sid, title, where):
        items.append({"id": sid, "group": group, "title": title, "where": where})

    try:
        from .ingredients import inventory
        inv = inventory(ws)
    except Exception:  # noqa: BLE001 - a broken inventory must not stop the build
        inv = {}
    for cat, names in inv.items():
        if names:
            add("asset", f"asset:{cat}", f"{cat}: {len(names)} mục", "ingredients.md")
    kit = _json(ws / "kit.json", {}) or {}
    from .kit import live_checklist
    for i, c in enumerate(live_checklist(ws, kit) if kit else [], 1):
        if c.get("status") != "na":
            add("checklist", f"K{i}", f"{c.get('group')}: {c.get('name')} ({c.get('detail', '')})"[:140], "kit.md")
    spec = _json(ws / "rules_spec.json", {}) or {}
    brief = _json(ws / "brief.json", {}) or {}
    rules = brief.get("rules") or spec.get("rules") or []
    for r in rules:
        if r.get("id") and r.get("keep", True):
            add("rule", r["id"], f"khi {str(r.get('when'))[:70]} → {str(r.get('then'))[:70]}", "rules_spec.md / brief.md")
    if (ws / "feel_profile.json").exists() or (ws / "feel.md").exists():
        add("rule", "feel", "toàn bộ thông số + khoảnh khắc feel", "feel_checklist.md, feel.md")
    if (ws / "physics.json").exists():
        add("rule", "physics", "physics gốc: gravity, timestep, vật liệu, Rigidbody/Collider/Joint", "physics.md")
    if (ws / "audio_feel.md").exists():
        add("rule", "audio", "âm thanh: sự kiện → clip, mức to nhỏ, attack/tail, BPM, loop", "audio_feel.md")
    if (ws / "motion.md").exists():
        add("rule", "motion", "chuyển động đo từ video: thời lượng, ease, gia tốc", "motion.md")
    gdd = ws / "gdd.md"
    if gdd.exists():
        for s in gdd_sections(gdd.read_text(encoding="utf-8")):
            add("gdd", s["id"], s["title"], s["where"])
    if (ws / "code" / "code_map.json").exists():
        add("gdd", "code", "code APK: class/field/chữ ký hàm, chuỗi gốc",
            "class khung trong project · MCP game_context('class:<Tên>') · code/stringliteral.json")
    nc = _json(ws / "nodecanvas.json", {}) or {}
    if any(r.get("status") == "done" for r in nc.get("runs", [])) or (ws / "output" / "regenerated").is_dir():
        add("image", "nodecanvas", "asset tạo lại từ ảnh (NodeCanvas)", "Assets/ConvertGame/Regenerated")
    refs = (_json(ws / "ui_reference.json", {}) or {}).get("screens", [])
    for r in refs:
        add("video", r["id"], f"{r.get('name') or 'màn hình'} ({r.get('kind') or '?'})", f"reference/{r['id']}.jpg")
    if list((ws / "videos").glob("*/analysis.json")) if (ws / "videos").is_dir() else []:
        add("video", "video", "phân tích video: luật thấy khi chơi, nhịp, feel, luồng UI", "video_analysis.md")
    return items


def markdown(ws: Path) -> str:
    """Docs/ConvertGame/sources.md for the agents."""
    items = catalog(ws)
    L = ["# Nguồn bắt buộc khi build (mọi task phải bám sát)", "",
         "Mỗi dòng là một nguồn đã chuẩn bị. PM gắn id vào `sources` của task; Dev đọc đúng nguồn trước khi làm, chép giá trị",
         "và ghi id nguồn trong RESULT (`sources_used`); Reviewer chặn duyệt nếu task làm khác/thiếu nguồn đã gắn.",
         "Không tự tính toán hay bịa giá trị ngoài các nguồn này; thiếu thì MCP request_ingredient.", ""]
    for g, label in GROUPS:
        rows = [i for i in items if i["group"] == g]
        if rows:
            L += [f"## {label}"] + [f"- `{i['id']}`: {i['title']} → {i['where']}" for i in rows] + [""]
    return "\n".join(L)


def plan_ids(plan: list[dict]) -> set[str]:
    out: set[str] = set()
    for t in plan:
        if t.get("status") == "skipped":
            continue
        out |= {str(x).strip() for x in t.get("sources") or []}
        for sub in t.get("source_tasks") or []:
            out |= {str(x).strip() for x in sub.get("sources") or []}
    return out


def coverage(ws: Path, plan: list[dict]) -> dict:
    """Which mandatory sources have a task. {total, covered, missing:[ids], by_group:{g:[covered,total]}}"""
    items = catalog(ws)
    have = plan_ids(plan)
    by: dict[str, list[int]] = {}
    missing = []
    for i in items:
        b = by.setdefault(i["group"], [0, 0])
        b[1] += 1
        if i["id"] in have:
            b[0] += 1
        else:
            missing.append(i["id"])
    return {"total": len(items), "covered": len(items) - len(missing), "missing": missing,
            "by_group": {g: by[g] for g, _ in GROUPS if g in by}, "labels": dict(GROUPS)}


def task_sources_text(ws: Path, ids: list[str]) -> str:
    """Lines 'id: title → where' for the ids of one task (for the Dev/Tester prompt)."""
    idx = {i["id"]: i for i in catalog(ws)}
    rows = [f"- `{s}`: {idx[s]['title']} → {idx[s]['where']}" if s in idx else f"- `{s}`" for s in ids]
    return "\n".join(rows)
