"""Game rules: level difficulty curve (deterministic) + an AI "rule spec" (structured, VGDL-inspired).

Difficulty: feature-based estimation (as in Utrecht's automated puzzle-difficulty work): every level JSON
from levels.py is turned into numeric features (component counts, distinct/sum of nested values such as
itemColor/itemCount). Features that grow with level order (Spearman ρ ≥ 0.5) are the difficulty drivers;
their normalised mean is the difficulty score. Spikes and breathers are flagged.

Rule spec: an LLM turns digest + GDD + feel + difficulty into JSON with entities, actions, state, rules
(when → then), win/lose, economy, progression and open questions, each with evidence. This mirrors VGDL's
sprite set / interaction set / termination set so it can later drive a simulator or a remake.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path


def _natural(name: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def level_features(level: dict) -> dict[str, float]:
    feats: dict[str, float] = defaultdict(float)
    nested: dict[str, list] = defaultdict(list)
    for obj in level.get("objects", []):
        for comp, fields in obj.get("components", {}).items():
            script = comp.split("#")[0]
            feats[f"count:{script}"] += 1
            if not isinstance(fields, dict):
                continue
            for key, val in fields.items():
                items = val if isinstance(val, list) else [val] if isinstance(val, dict) else []
                for it in items:
                    if isinstance(it, dict):
                        for k2, v2 in it.items():
                            if isinstance(v2, (int, float)) and not isinstance(v2, bool):
                                nested[f"{script}.{key}.{k2}"].append(v2)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    nested[f"{script}.{key}"].append(val)
    for k, vals in nested.items():
        if re.search(r"(color|colour|type|kind|id)$", k, re.I):
            feats[f"distinct:{k}"] = len(set(vals))
        else:
            feats[f"sum:{k}"] = float(sum(vals))
            feats[f"mean:{k}"] = float(sum(vals) / len(vals))
    return dict(feats)


def _rank(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2
        i = j + 1
    return ranks


def spearman(a: list[float], b: list[float]) -> float:
    ra, rb = _rank(a), _rank(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def difficulty_curve(workspace: Path, log=print) -> dict:
    ws = Path(workspace)
    lv_dir = ws / "output" / "levels"
    files = [f for f in lv_dir.glob("*.json") if not f.name.startswith("_")]
    numbered = sorted([f for f in files if re.search(r"\d", f.stem) and re.match(r"^(level|lv|stage)\b", f.stem, re.I)],
                      key=lambda f: _natural(f.stem))
    others = sorted({f.stem for f in files} - {f.stem for f in numbered})
    if len(numbered) < 4:
        return {"skipped": "fewer than 4 numbered levels"}
    levels = [json.loads(f.read_text(encoding="utf-8")) for f in numbered]
    feats = [level_features(lv) for lv in levels]
    keys = sorted({k for f in feats for k in f})
    order = list(range(len(levels)))
    drivers = []
    for k in keys:
        col = [f.get(k, 0.0) for f in feats]
        if max(col) == min(col) or re.search(r"(index|seed|order|offset|position|\bid)$", k, re.I):
            continue  # constants and bookkeeping fields are not difficulty
        rho = spearman(order, col)
        drivers.append({"feature": k, "rho": round(rho, 3), "min": min(col), "max": max(col)})
    drivers.sort(key=lambda d: -d["rho"])
    # drop features that are exact copies of a stronger one (e.g. count:TargetItemContainer == count:…Skin)
    seen_cols, uniq = {}, []
    for d in drivers:
        col = tuple(f.get(d["feature"], 0.0) for f in feats)
        if col in seen_cols:
            seen_cols[col].setdefault("same_as", []).append(d["feature"])
            continue
        seen_cols[col] = d
        uniq.append(d)
    drivers = uniq
    used = [d for d in drivers if d["rho"] >= 0.5 and not d["feature"].startswith("mean:")][:8] \
        or [d for d in drivers if d["rho"] >= 0.5][:8]
    scores = []
    for f in feats:
        parts = [(f.get(d["feature"], 0.0) - d["min"]) / (d["max"] - d["min"]) for d in used]
        scores.append(round(100 * sum(parts) / len(parts), 1) if parts else 0.0)
    rows = []
    for i, (lv, f, s) in enumerate(zip(levels, feats, scores)):
        tag = ""
        if i:
            prev, prev_max = scores[i - 1], max(scores[:i])
            if s <= 0.75 * prev and prev - s >= 8:
                tag = "breather"  # deliberate easy level after a harder one
            elif s - prev_max >= 20:
                tag = "spike"  # jumps well above anything the player has seen
        rows.append({"level": lv["name"], "score": s, "tag": tag,
                     **{d["feature"]: f.get(d["feature"], 0.0) for d in used}})
    result = {"levels": rows, "drivers": used, "all_features": drivers[:40], "not_in_curve": others,
              "method": "feature-based (Spearman ρ≥0.5 with level order, min-max normalised mean)"}
    (ws / "difficulty.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    plot_difficulty(result, ws / "output" / "feel" / "difficulty.png")
    log(f"      difficulty: {len(rows)} levels, drivers: {', '.join(d['feature'] for d in used[:4])}")
    return {"levels": len(rows), "drivers": [d["feature"] for d in used]}


def plot_difficulty(result: dict, dest: Path, w: int = 760, h: int = 300) -> None:
    from PIL import Image, ImageDraw
    rows = result["levels"]
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    pad_l, pad_b, pad_t = 40, 36, 20
    d.line((pad_l, h - pad_b, w - 10, h - pad_b), fill=(200, 190, 210))
    d.line((pad_l, pad_t, pad_l, h - pad_b), fill=(200, 190, 210))
    n = len(rows)
    xs = [pad_l + (w - pad_l - 20) * i / max(1, n - 1) for i in range(n)]
    ys = [h - pad_b - (h - pad_b - pad_t) * r["score"] / 100 for r in rows]
    d.line(list(zip(xs, ys)), fill=(255, 120, 170), width=3)
    for x, y, r in zip(xs, ys, rows):
        col = (230, 60, 80) if r["tag"] == "spike" else (60, 170, 120) if r["tag"] == "breather" else (120, 90, 200)
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=col)
    for i in range(0, n, max(1, n // 10)):
        d.text((xs[i] - 6, h - pad_b + 6), re.sub(r"\D", "", rows[i]["level"]) or str(i + 1), fill=(90, 80, 110))
    for v in (0, 50, 100):
        y = h - pad_b - (h - pad_b - pad_t) * v / 100
        d.text((6, y - 6), str(v), fill=(90, 80, 110))
    d.text((pad_l + 4, 2), "Difficulty score by level (pink); red = spike, green = breather", fill=(61, 44, 79))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)


# ---------------------------------------------------------------- AI rule spec
RULE_SYSTEM = """You are a senior game designer reverse-engineering a mobile game that the user's studio owns.
From the evidence (digest of the game's data, GDD draft, measured game-feel profile, level difficulty table)
write a precise RULE SPEC as JSON only, no prose, with this shape (VGDL-inspired):
{
 "genre": str, "one_line": str,
 "entities": [{"name": str, "role": str, "states": [str], "evidence": str}],
 "player_actions": [{"action": str, "input": str, "effect": str, "evidence": str}],
 "state_variables": [{"name": str, "initial": str, "evidence": str}],
 "rules": [{"id": "R1", "when": str, "then": str, "evidence": str, "confidence": 0..1}],
 "win_conditions": [str], "lose_conditions": [str],
 "economy": [{"resource": str, "sources": [str], "sinks": [str], "numbers": str, "evidence": str}],
 "progression": {"structure": str, "difficulty_drivers": [str], "notes": str},
 "feel": [{"moment": str, "feedback": str, "timing": str, "evidence": str}],
 "open_questions": [{"question": str, "how_to_verify": str}]
}
Rules: cite evidence with exact class/field/asset names or numbers from the input; use confidence < 0.6 for
anything inferred from names only; never invent numbers that are not in the input. Write values in English."""


def rule_spec(workspace: Path, provider: str | None = None) -> Path:
    from .gdd import ask
    ws = Path(workspace)
    parts = []
    for name, limit in (("game_digest.md", 60_000), ("gdd.md", 20_000), ("feel.md", 12_000)):
        f = ws / name
        if f.exists():
            parts.append(f"<{name}>\n{f.read_text(encoding='utf-8')[:limit]}\n</{name}>")
    diff = ws / "difficulty.json"
    if diff.exists():
        d = json.loads(diff.read_text(encoding="utf-8"))
        parts.append("<difficulty>\n" + json.dumps({"drivers": d["drivers"], "levels": d["levels"]})[:12_000]
                     + "\n</difficulty>")
    text, used = ask(RULE_SYSTEM, "\n\n".join(parts) + "\n\nReturn the RULE SPEC JSON.", provider, json_mode=True)
    m = re.search(r"\{.*\}", text, re.S)
    spec = json.loads(m.group(0) if m else text)
    spec["_generated_by"] = used
    out = ws / "rules_spec.json"
    out.write_text(json.dumps(spec, indent=1, ensure_ascii=False), encoding="utf-8")
    (ws / "rules_spec.md").write_text(spec_to_markdown(spec), encoding="utf-8")
    return out


def spec_to_markdown(s: dict) -> str:
    md = [f"# Rule spec: {s.get('genre', '')}", "", s.get("one_line", ""), "",
          f"_Tạo bởi {s.get('_generated_by', '?')}; mỗi luật có bằng chứng và độ tin cậy._", ""]
    md += ["## Luật (when → then)", "", "| # | Khi | Thì | Tin cậy | Bằng chứng |", "|---|---|---|---|---|"]
    md += [f"| {r.get('id')} | {r.get('when')} | {r.get('then')} | {r.get('confidence')} | {r.get('evidence')} |"
           for r in s.get("rules", [])]
    md += ["", "## Thắng / thua", ""] + [f"- ✅ {x}" for x in s.get("win_conditions", [])] + \
          [f"- ❌ {x}" for x in s.get("lose_conditions", [])]
    md += ["", "## Thực thể", ""] + [f"- **{e.get('name')}** ({e.get('role')}): trạng thái {', '.join(e.get('states') or [])}"
                                     for e in s.get("entities", [])]
    md += ["", "## Thao tác người chơi", ""] + [f"- {a.get('action')} ({a.get('input')}) → {a.get('effect')}"
                                                for a in s.get("player_actions", [])]
    md += ["", "## Kinh tế", ""] + [f"- **{e.get('resource')}**: nguồn {', '.join(e.get('sources') or [])}; tiêu "
                                    f"{', '.join(e.get('sinks') or [])}; {e.get('numbers', '')}" for e in s.get("economy", [])]
    p = s.get("progression") or {}
    md += ["", "## Tiến trình", "", f"{p.get('structure', '')}", "",
           "Yếu tố tăng độ khó: " + ", ".join(p.get("difficulty_drivers") or []), "", p.get("notes", "")]
    md += ["", "## Cảm giác (feel)", ""] + [f"- {f.get('moment')}: {f.get('feedback')} ({f.get('timing')})"
                                           for f in s.get("feel", [])]
    md += ["", "## Câu hỏi mở", ""] + [f"- {q.get('question')} → {q.get('how_to_verify')}" for q in s.get("open_questions", [])]
    return "\n".join(md) + "\n"
