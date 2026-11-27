"""Ingredient coverage for the build: which extracted ingredients the rebuilt game really uses.

Measured at runtime: every Play Mode run (StudioPlaySmoke) records the audio clips that played, sprites shown,
particles playing, animation clips, texts and fonts on screen, root objects. The studio adds the runs up in
build/runtime_seen.json; screenshots are compared with the reference screens of the original video
(build/ref_matches.json). coverage() puts both against the inventory from the extraction.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

MATCH_OK = 70.0  # similarity (0–100) from which a screenshot counts as "looks like the reference screen"


def _json(f: Path, default=None):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", Path(str(name)).stem.lower())


def inventory(ws: Path) -> dict:
    """Ingredient names per category, from the extraction (manifest, kit, levels, video screens)."""
    man = _json(ws / "manifest.json", {}) or {}
    kit = _json(ws / "kit.json", {}) or {}
    inv: dict[str, list[str]] = {"audio": [], "sprites": [], "fonts": [], "animations": []}
    for a in man.get("assets", []):
        stem = Path(a.get("path", "")).stem
        if a.get("origin") == "regenerated":
            continue
        if a.get("type") == "audio" and a.get("subtype") != "middleware":
            inv["audio"].append(stem)
        elif a.get("type") == "sprite":
            inv["sprites"].append(stem)
        elif a.get("type") == "font":
            inv["fonts"].append(stem)
        elif a.get("type") == "animation" and a.get("subtype") in ("unity_clip", "unity_clip_yaml"):
            inv["animations"].append(stem)
    ui = kit.get("ui") or {}
    inv["particles"] = sorted({p.get("object") for p in ui.get("particles", []) if p.get("object")})
    inv["texts"] = sorted({t["text"] for t in ui.get("texts", []) if t.get("text") and not t["text"].strip().isdigit()})
    idx = _json(ws / "output" / "levels" / "_index.json")
    levels = idx if isinstance(idx, list) else (idx or {}).get("levels", [])
    inv["levels"] = [str(x.get("name") or x.get("file") or "") for x in levels if isinstance(x, dict)]
    refs = (_json(ws / "ui_reference.json", {}) or {}).get("screens", [])
    inv["screens"] = [r["id"] for r in refs]
    inv["ui"] = sorted({Path(a.get("path", "")).stem for a in man.get("assets", []) if a.get("type") == "prefab"
                        and re.search(r"(?i)(popup|screen|panel|menu|window|dialog)", Path(a.get("path", "")).stem)
                        and not Path(a.get("path", "")).stem.startswith("Debug")})
    inv["scenes"] = sorted({Path(a.get("path", "")).stem for a in man.get("assets", []) if a.get("type") == "scene"})
    return {k: sorted(set(v)) for k, v in inv.items()}


def merge_seen(build: Path, seen: dict, task_id) -> dict:
    """Add one run's observations to build/runtime_seen.json: {category: {name: first task id}}."""
    f = build / "runtime_seen.json"
    acc = _json(f, {}) or {}
    for kind, names in (seen or {}).items():
        bucket = acc.setdefault(kind, {})
        for n in names:
            bucket.setdefault(n, task_id)
    f.write_text(json.dumps(acc, ensure_ascii=False, indent=0), encoding="utf-8")
    return acc


def match_references(ws: Path, build: Path, shots: list[Path], task_id) -> list[dict]:
    """Compare screenshots with every reference screen (and its states). Keeps the best score per reference in
    build/ref_matches.json and returns, per shot, its closest reference."""
    from .screens import similarity
    refs = (_json(ws / "ui_reference.json", {}) or {}).get("screens", [])
    if not refs or not shots:
        return []
    f = build / "ref_matches.json"
    best = _json(f, {}) or {}
    pairs = []
    for shot in shots:
        named = re.search(r"ref_(\d+)", shot.name)
        scores = []
        for r in refs:
            files = [ws / "videos" / r["video_dir"] / x for x in [r["file"], *r.get("states", [])]]
            candidates = [(similarity(shot, x), x) for x in files if x.exists()]
            score, source = max(candidates, key=lambda x: x[0]) if candidates else (0.0, None)
            scores.append((score, r, source))
        if named:  # the tester named the shot after the screen it should reproduce
            want = [x for x in scores if x[1]["id"] == f"ref_{int(named.group(1)):02d}"]
            if not want:
                continue  # never silently map an invalid explicit ref id to another screen
            score, ref, source = want[0]
        else:
            score, ref, source = max(scores, key=lambda x: x[0])
        pair = {"shot": shot.name, "ref": ref["id"], "ref_path": str(source.relative_to(ws / "videos")).replace("\\", "/") if source else ref["path"],
                "name": ref.get("name"), "score": score, "named": bool(named)}
        if source:
            from .visual_audit import compare
            pair["visual_audit"] = compare(source, shot, build / "shots" / f"visual_{shot.stem}_{ref['id']}.png")
        pairs.append(pair)
        cur = best.get(ref["id"])
        if not cur or score > cur["score"]:
            best[ref["id"]] = {"score": score, "shot": shot.name, "task": task_id, "ts": time.time()}
    f.write_text(json.dumps(best, ensure_ascii=False, indent=1), encoding="utf-8")
    (build / "ref_matches_current.json").write_text(json.dumps({"task": task_id, "pairs": pairs}, ensure_ascii=False, indent=1), encoding="utf-8")
    return pairs


def coverage(ws: Path, build: Path) -> dict:
    """{category: {total, used, missing: [...first names], used_names: [...]}} + overall percentage."""
    inv = inventory(ws)
    seen = _json(build / "runtime_seen.json", {}) or {}
    matches = _json(build / "ref_matches.json", {}) or {}
    out: dict = {}
    for cat in ("screens", "scenes", "ui", "audio", "sprites", "particles", "animations", "texts", "fonts", "levels"):
        names = inv.get(cat, [])
        if not names:
            continue
        if cat == "screens":
            used = [n for n in names if (matches.get(n) or {}).get("score", 0) >= MATCH_OK]
        elif cat == "levels":
            objs = {_norm(x) for x in (seen.get("objects") or {})}
            used = [n for n in names if _norm(n) in objs]
        elif cat == "texts":
            shown = " | ".join(seen.get("texts") or {}).lower()
            used = [n for n in names if n.lower() in shown]
        elif cat == "fonts":
            shown = {_norm(x) for x in (seen.get("fonts") or {})}
            used = [n for n in names if any(_norm(n) in s or s in _norm(n) for s in shown if s)]
        else:
            shown = {_norm(x) for x in (seen.get(cat) or {})}
            used = [n for n in names if _norm(n) in shown]
        out[cat] = {"total": len(names), "used": len(used), "missing": [n for n in names if n not in used][:30]}
        if cat == "screens":
            out[cat]["scores"] = {k: v.get("score") for k, v in matches.items()}
    tot = sum(v["total"] for v in out.values())
    out["_overall"] = round(100 * sum(v["used"] for v in out.values()) / tot) if tot else 0
    return out


LABELS = {"scenes": "Scene đã chạy", "ui": "Màn hình / popup đã mở", "screens": "Màn hình giống bản gốc", "audio": "Âm thanh đã phát", "sprites": "Sprite đã hiện",
          "particles": "VFX đã chạy", "animations": "Animation đã chạy", "texts": "Chữ UI đã hiện",
          "fonts": "Font đã dùng", "levels": "Level đã chạy"}


def coverage_text(cov: dict, limit: int = 8) -> str:
    rows = []
    for k, v in cov.items():
        if k.startswith("_"):
            continue
        miss = ", ".join(v["missing"][:limit])
        rows.append(f"- {LABELS.get(k, k)}: {v['used']}/{v['total']}" + (f" (chưa thấy: {miss}…)" if miss else ""))
    return "\n".join(rows)


def inventory_markdown(ws: Path) -> str:
    """Docs/ConvertGame/ingredients.md: every ingredient the remake must use, compact, for the agents."""
    inv = inventory(ws)
    kit = _json(ws / "kit.json", {}) or {}
    L = ["# Nguyên liệu phải dùng (tất cả đã có sẵn trong project)", "",
         "Không vẽ/tạo placeholder khi đã có asset gốc. Asset nằm trong Assets/Sprite, Assets/Texture2D, Assets/AudioClip,",
         "Assets/Font, Assets/AnimationClip, Assets/GameObject (prefab), Assets/Scenes; asset AI vẽ lại (NodeCanvas) trong",
         "Assets/ConvertGame/Regenerated. Studio đo lúc chạy thử: âm thanh nào phát, sprite/VFX/chữ nào hiện, màn hình nào",
         "giống ảnh tham chiếu (reference/). Mục tiêu: dùng hết.", ""]
    for cat, names in inv.items():
        if not names or cat == "texts":
            continue
        L.append(f"## {LABELS.get(cat, cat)} ({len(names)})")
        L.append(", ".join(f"`{n}`" for n in names[:220]) + (" …" if len(names) > 220 else ""))
        L.append("")
    loc = kit.get("localization") or {}
    if loc.get("system"):
        L += [f"## Đa ngôn ngữ: {loc['system']} ({', '.join(loc.get('languages', []))}, {loc.get('terms')} term)", ""]
    if inv.get("texts"):
        L += [f"## Chữ UI gốc ({len(inv['texts'])})", " · ".join(f"\"{t[:40]}\"" for t in inv["texts"][:150]), ""]
    if kit.get("palette"):
        L += ["## Bảng màu", " ".join(c["hex"] for c in kit["palette"]), ""]
    return "\n".join(L)
