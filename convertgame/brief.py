"""Overview + producer brief: one page that gathers every ingredient, lets the producer edit rules / numbers /
scope, and on "accept" writes brief.md (highest-priority doc for the build agents) and opens the Build stage."""

from __future__ import annotations

import json
import shutil
import time
from collections import Counter
from pathlib import Path

MONETIZATION = {"none": "Không làm quảng cáo / IAP trong bản này",
                "mock": "Chỉ mô phỏng quảng cáo / IAP (nút + callback giả, không nối SDK thật)",
                "real": "Làm quảng cáo / IAP thật (producer sẽ cấp cấu hình SDK, SKU, giá)"}


def _json(f: Path):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def default_brief(ws: Path) -> dict:
    spec = _json(ws / "rules_spec.json") or {}
    feel = _json(ws / "feel_profile.json") or {}
    app = (_json(ws / "kit.json") or {}).get("app") or {}
    return {
        "goal": "Làm lại game giống bản gốc, chơi được từ đầu đến cuối.",
        "notes": "", "monetization": "none",
        "rules": [{"id": r.get("id") or f"R{i + 1}", "when": r.get("when", ""), "then": r.get("then", ""), "keep": True}
                  for i, r in enumerate(spec.get("rules", []))],
        "win": list(spec.get("win_conditions", [])), "lose": list(spec.get("lose_conditions", [])),
        "state_variables": [{"name": v.get("name", ""), "initial": str(v.get("initial", ""))}
                            for v in spec.get("state_variables", [])],
        "params": [{"param": p["param"], "value": p["values"][0], "original": p["values"][0], "where": p.get("where", [])}
                   for p in feel.get("timing_params", [])[:60] if p.get("values")],
        "answers": {}, "accepted": False,
        # release: what the playable build is called (the producer decides; defaults = the original game)
        "release_name": app.get("app_name") or "", "release_package": app.get("package") or "",
        "release_version": app.get("version_name") or "1.0", "release_target": "android",
    }


def load_brief(ws: Path) -> dict:
    saved = _json(ws / "brief.json")
    return {**default_brief(ws), **saved} if saved else default_brief(ws)


def save_brief(ws: Path, brief: dict) -> dict:
    cur = load_brief(ws)
    allowed = set(default_brief(ws)) | {"accepted", "accepted_at"}
    cur.update({k: v for k, v in brief.items() if k in allowed})
    cur["updated"] = time.time()
    (ws / "brief.json").write_text(json.dumps(cur, indent=1, ensure_ascii=False), encoding="utf-8")
    return cur


def write_brief_md(ws: Path, brief: dict) -> Path:
    spec = _json(ws / "rules_spec.json") or {}
    orig = {(r.get("id") or f"R{i + 1}"): r for i, r in enumerate(spec.get("rules", []))}
    L = ["# Brief của producer (đã chốt)", "",
         "Tài liệu này được producer duyệt ở bước Overview. Ưu tiên cao hơn GDD / rule spec tự trích.", "",
         "## Mục tiêu", "", brief.get("goal") or "-", "",
         "## Phạm vi", "", f"- Kiếm tiền: {MONETIZATION.get(brief.get('monetization'), brief.get('monetization'))}", ""]
    rules = brief.get("rules") or []
    if rules:
        L += ["## Luật chơi", ""]
        for r in rules:
            o = orig.get(r["id"], {})
            changed = (r.get("when"), r.get("then")) != (o.get("when"), o.get("then"))
            if not r.get("keep", True):
                L.append(f"- ~~{r['id']}~~ **BỎ luật này** (producer quyết định): khi {r.get('when')} → {r.get('then')}")
            else:
                L.append(f"- **{r['id']}**{' ✏️ (producer sửa)' if changed and o else ''}: khi {r.get('when')} → {r.get('then')}")
        L.append("")
    for title, key in (("Điều kiện thắng", "win"), ("Điều kiện thua", "lose")):
        if brief.get(key):
            L += [f"## {title}", ""] + [f"- {x}" for x in brief[key] if str(x).strip()] + [""]
    if brief.get("state_variables"):
        L += ["## Biến trạng thái / số liệu khởi đầu", ""] + [
            f"- `{v['name']}` = {v['initial']}" for v in brief["state_variables"] if v.get("name")] + [""]
    changed = [p for p in brief.get("params") or [] if str(p.get("value")) != str(p.get("original"))]
    if changed:
        L += ["## Thông số game feel producer đã chỉnh", ""] + [
            f"- `{p['param']}`: {p['original']} → **{p['value']}**" for p in changed] + [""]
    qs = spec.get("open_questions") or []
    ans = brief.get("answers") or {}
    answered = [(q, ans.get(str(i))) for i, q in enumerate(qs) if str(ans.get(str(i), "")).strip()]
    if answered:
        L += ["## Trả lời câu hỏi mở", ""] + [f"- {q.get('question')} → **{a}**" for q, a in answered] + [""]
    if (brief.get("notes") or "").strip():
        L += ["## Ghi chú của producer", "", brief["notes"].strip(), ""]
    out = ws / "brief.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def save_gdd(ws: Path, text: str) -> None:
    gdd = ws / "gdd.md"
    if gdd.exists() and not (ws / "gdd.orig.md").exists():
        shutil.copyfile(gdd, ws / "gdd.orig.md")  # keep the AI version once
    gdd.write_text(text, encoding="utf-8")


def overview(ws: Path) -> dict:
    from .pack import category
    man = _json(ws / "manifest.json") or {}
    kit = _json(ws / "kit.json") or {}
    feel = _json(ws / "feel_profile.json") or {}
    diff = _json(ws / "difficulty.json") or {}
    spec = _json(ws / "rules_spec.json")
    cats = Counter(category(a) for a in man.get("assets", []))
    cats.pop(None, None)
    levels = sum(1 for a in man.get("assets", []) if a.get("subtype") == "level")
    ui = kit.get("ui") or {}
    loc = kit.get("localization") or {}
    from .kit import live_checklist
    rows = live_checklist(ws, kit) if kit else []
    videos = len(list((ws / "videos").glob("*/analysis.json"))) if (ws / "videos").is_dir() else 0
    gdd = ws / "gdd.md"
    studio = _json(ws / "build" / "studio.json") or {}
    return {
        "app": {k: (kit.get("app") or {}).get(k) for k in ("app_name", "package", "version_name", "orientation",
                                                            "min_sdk", "target_sdk", "icon")},
        "fingerprint": man.get("fingerprint", {}),
        "counts": dict(cats), "levels": levels,
        "extras": {"particles": len(ui.get("particles", [])), "ui_texts": len(ui.get("texts", [])),
                   "languages": loc.get("languages", []), "sdks": len(kit.get("sdks", [])),
                   "resolution": (ui.get("reference_resolutions") or [[None]])[0][0], "videos": videos,
                   "palette": [c["hex"] for c in (kit.get("palette") or [])[:8]], "fonts_missing": kit.get("fonts_missing", [])},
        "checklist": rows,
        "readiness": dict(Counter(r["status"] for r in rows)),
        "rules": None if not spec else {k: spec.get(k) for k in ("genre", "one_line", "economy", "progression",
                                                                  "open_questions", "_generated_by")},
        "feel": {"summary": feel.get("summary", [])},
        "difficulty": None if not diff.get("levels") else {
            "drivers": diff.get("drivers", [])[:6], "method": diff.get("method"),
            "spikes": [r["level"] for r in diff["levels"] if r.get("tag") == "spike"],
            "breathers": [r["level"] for r in diff["levels"] if r.get("tag") == "breather"]},
        "gdd": gdd.read_text(encoding="utf-8")[:80000] if gdd.exists() else None,
        "gdd_edited": (ws / "gdd.orig.md").exists(),
        "brief": load_brief(ws),
        "studio_status": studio.get("status", "new"),
    }


def context_pack(ws: Path, limit: int = 11000) -> str:
    """One small file the build agents read first (instead of the GDD, digest and code map: ~450 k characters)."""
    spec = _json(ws / "rules_spec.json") or {}
    feel = _json(ws / "feel_profile.json") or {}
    kit = _json(ws / "kit.json") or {}
    code = _json(ws / "code" / "code_map.json") or {}
    brief = load_brief(ws) if (ws / "brief.json").exists() else None
    app, ui = kit.get("app") or {}, kit.get("ui") or {}
    L = ["# Context pack (đọc file này trước; chỉ tra file khác khi thiếu chi tiết)", ""]
    L.append(f"**Game**: {app.get('app_name') or ws.name} · {spec.get('genre') or ''} · {app.get('orientation') or ''} · "
             f"canvas {(ui.get('reference_resolutions') or [['?']])[0][0]}")
    if spec.get("one_line"):
        L.append(f"**Core loop**: {spec['one_line']}")
    if brief:
        L += ["", "## Brief của producer (ưu tiên cao nhất)", f"- Mục tiêu: {brief.get('goal')}",
              f"- Kiếm tiền: {MONETIZATION.get(brief.get('monetization'), brief.get('monetization'))}"]
        if (brief.get("notes") or "").strip():
            L.append(f"- Ghi chú: {brief['notes'].strip()[:600]}")
        changed = [p for p in brief.get("params") or [] if str(p.get("value")) != str(p.get("original"))]
        L += [f"- Thông số đã chỉnh: `{p['param']}` = {p['value']} (gốc {p['original']})" for p in changed[:15]]
    rules = (brief or {}).get("rules") or [{"id": r.get("id"), "when": r.get("when"), "then": r.get("then"), "keep": True}
                                           for r in spec.get("rules", [])]
    if rules:
        L += ["", "## Luật chơi"]
        L += [f"- {r['id']}{'' if r.get('keep', True) else ' (BỎ)'}: khi {str(r.get('when'))[:160]} → {str(r.get('then'))[:200]}"
              for r in rules[:20]]
    for title, key in (("Thắng", "win"), ("Thua", "lose")):
        vals = (brief or {}).get(key) or spec.get(f"{key}_conditions") or []
        L += [f"- **{title}**: {str(v)[:220]}" for v in vals[:3]]
    sv = (brief or {}).get("state_variables") or spec.get("state_variables") or []
    if sv:
        L += ["", "## Số liệu khởi đầu", ", ".join(f"`{v.get('name')}`={v.get('initial')}" for v in sv[:14])]
    eco = spec.get("economy") or []
    if eco:
        L += ["", "## Kinh tế"] + [f"- {e.get('resource')}: {str(e.get('numbers') or '')[:160]}" for e in eco[:5]]
    params = (brief or {}).get("params") or [{"param": p["param"], "value": p["values"][0]}
                                             for p in feel.get("timing_params", []) if p.get("values")]
    if params:
        L += ["", "## Thông số feel chính", ", ".join(f"`{p['param']}`={p['value']}" for p in params[:28])]
    idx = _json(ws / "output" / "levels" / "_index.json")
    if idx:
        names = [str(x.get("name") or x.get("file") or "") for x in (idx if isinstance(idx, list) else idx.get("levels", []))]
        L += ["", f"## Level: {len(names)} (chi tiết: MCP game_context('level:<tên>'))", ", ".join(names[:8]) + (" …" if len(names) > 8 else "")]
    stubs = [x["name"] for x in kit.get("stub_libs") or []]
    if stubs:
        L += ["", "## Thư viện đang là khung rỗng (gọi không có tác dụng)", ", ".join(stubs)]
    classes = [c for c in code.get("game_classes", []) if c.get("assembly") == "Assembly-CSharp.dll"]
    by_ns: dict[str, list[str]] = {}
    for c in classes:
        by_ns.setdefault(c.get("namespace") or "(global)", []).append(c["name"])
    if by_ns:
        L += ["", "## Class của game theo namespace (chi tiết: MCP game_context('class:<Tên>'))"]
        for ns, names in sorted(by_ns.items(), key=lambda kv: -len(kv[1]))[:6]:
            L.append(f"- {ns} ({len(names)}): " + ", ".join(sorted(names)[:70]) + (" …" if len(names) > 70 else ""))
    refs = (_json(ws / "ui_reference.json") or {}).get("screens", [])
    if refs:
        L += ["", f"## Màn hình tham chiếu từ video gốc ({len(refs)}): UI phải giống y chang (Docs/ConvertGame/reference.md)"]
        L += [f"- {r['id']}: {r.get('name') or 'màn hình'} ({r.get('kind') or '?'}) → reference/{r['id']}.jpg" for r in refs[:24]]
    L += ["", "## Mục tiêu: bản sao y chang game gốc (skill faithful-clone)",
          "- Dùng hết nguyên liệu: Docs/ConvertGame/ingredients.md (âm thanh, sprite, VFX, animation, chữ, font, level)",
          "- Copy toàn bộ game feel: Docs/ConvertGame/feel_checklist.md (giá trị serialized phải giữ nguyên)",
          "- Luật/nhịp thấy khi chơi thật: Docs/ConvertGame/video_analysis.md",
          "- Thiếu asset so với ảnh gốc: MCP request_asset (NodeCanvas tạo asset tương tự)"]
    L += ["", "## Nguồn bắt buộc", "- Docs/ConvertGame/sources.md: mọi nguồn đã chuẩn bị kèm id (asset, checklist, luật, feel, "
          "mục GDD, code APK, asset NodeCanvas, màn hình video). Task ghi `sources:`; làm đúng từng nguồn, không tự tính."]
    L += ["", "## Tra thêm ở đâu", "- Docs/ConvertGame/rules_spec.md, feel.md (ngắn) · gdd.md, kit.md (dài: grep từ khoá, đừng đọc cả file)",
          "- MCP game_context: class:<Tên>, digest:<từ khoá>, level:<tên>, assets:<từ khoá>"]
    text = "\n".join(L)
    return text if len(text) <= limit else text[:limit] + "\n… (cắt bớt)"
