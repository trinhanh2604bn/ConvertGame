"""How close the rebuilt game is to the original: one score with an explanation per part.

Parts (weights):
- visual 25 %: best similarity of runtime screenshots to each reference screen from the gameplay video
- ingredients 20 %: extracted audio / sprites / VFX / animation / texts / fonts / levels actually used at runtime
- rules 20 %: rules of the rule spec / producer brief covered by a passing test named after the rule (R3_…)
- feel 25 %: measured feel values (timing fields, curves) still identical to the original serialized data, plus the
  original sound events heard at runtime
- review 10 %: the PM's own estimate after comparing screenshots with the video and its analysis

Everything is measured from files the build produced; nothing is estimated except the review part.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

WEIGHTS = {"visual": 20, "ingredients": 15, "rules": 15, "feel": 20, "code": 20, "review": 10}

STUB_BODY = re.compile(r"^(return\s*(null|false|true|0[fdlum]?|0\.0[fd]?|default(\(.*\))?|string\.Empty|\"\")?\s*;)?$")
SDK_DIRS = re.compile(r"(?i)(tabtale|ttplugins|gameanalytics|facebook|firebase|appsflyer|elephant|applovin|ironsource|"
                      r"admob|google|unity\.|tmpro|textmeshpro|sirenix|dotween|spine|lofelt|nicevibration|i2|plugins)")


def _json(f: Path, default=None):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _index(project: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    assets = project / "Assets"
    if assets.is_dir():
        for pat in ("*.prefab", "*.unity"):
            for f in assets.rglob(pat):
                if "ConvertGameStudio" not in f.parts:
                    out.setdefault(f.stem, []).append(f)
    return out


def _field_blocks(text: str, field: str) -> list[str]:
    """Raw serialized value of every `field:` in a Unity YAML text (multi-line values such as curves included)."""
    out = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(rf"^(\s*){re.escape(field)}:(.*)$", line)
        if not m:
            continue
        indent, block = len(m.group(1)), [m.group(2).strip()]
        for nxt in lines[i + 1:]:
            if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= indent and not nxt.lstrip().startswith("- "):
                break
            if nxt.strip() and (len(nxt) - len(nxt.lstrip())) < indent:
                break
            block.append(nxt.strip())
            if len(block) > 400:
                break
        out.append("\n".join(block))
    return out


def feel_preservation(ws: Path, project: Path) -> dict:
    """Each measured feel value (feel_profile timing params + curves) compared between the original export and
    the build project. preserved / changed / missing (field gone) / unknown (not found in the original either)."""
    feel = _json(ws / "feel_profile.json", {}) or {}
    original = ws / "unity_project" / "ExportedProject"
    items = [(p["param"], p.get("where") or []) for p in feel.get("timing_params", [])]
    items += [(c["name"], [c.get("where")] if c.get("where") else []) for c in feel.get("curves", [])]
    oi, bi = _index(original), _index(project)
    cache: dict[Path, str] = {}

    def values(index, where, field):
        vals = []
        for stem in where:
            for f in index.get(stem, []):
                if f not in cache:
                    try:
                        cache[f] = f.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        cache[f] = ""
                vals += _field_blocks(cache[f], field)
        return sorted(vals)

    rows = []
    for name, where in items:
        field = name.split(".", 1)[1] if "." in name else name
        a, b = values(oi, where, field), values(bi, where, field)
        status = "unknown" if not a else "preserved" if a == b else "missing" if not b else "changed"
        rows.append({"param": name, "where": where[:3], "status": status,
                     "original": a[0][:80] if a else None, "now": b[0][:80] if b else None})
    known = [r for r in rows if r["status"] != "unknown"]
    return {"rows": rows, "known": len(known), "preserved": sum(r["status"] == "preserved" for r in known)}


def rule_ids(ws: Path) -> list[str]:
    brief = _json(ws / "brief.json", {}) or {}
    if brief.get("rules"):
        return [r["id"] for r in brief["rules"] if r.get("keep", True) and r.get("id")]
    return [r.get("id") or f"R{i + 1}" for i, r in enumerate((_json(ws / "rules_spec.json", {}) or {}).get("rules", []))]


def rules_tested(ws: Path, tests: dict | None) -> dict:
    ids = rule_ids(ws)
    passing = [t["name"] for t in (tests or {}).get("tests", []) if t.get("ok")]
    covered = [r for r in ids if any(re.search(rf"(?<![A-Za-z0-9]){re.escape(r)}(?![A-Za-z0-9])", n) for n in passing)]
    feel_tests = [n for n in passing if re.search(r"(?i)(^|[._])feel", n)]
    return {"total": len(ids), "covered": covered, "missing": [r for r in ids if r not in covered], "feel_tests": len(feel_tests)}


def _methods(text: str) -> dict[str, str]:
    """{signature: body} of every method with a block body (AssetRipper/IL2CPP stubs keep this layout)."""
    out, lines, i = {}, text.splitlines(), 0
    sig_re = re.compile(r"^\s*(?:\[.*\]\s*)*(?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|"
                        r"async|extern|unsafe|new)\s+)*[\w<>\[\],\.\? ]+\s+[\w<>\.]+\s*\([^;]*\)\s*(?:where .*)?$")
    while i < len(lines):
        line = lines[i]
        if sig_re.match(line) and not re.match(r"^\s*(if|for|foreach|while|switch|using|lock|catch|return|else)\b", line.strip()) \
                and i + 1 < len(lines) and lines[i + 1].strip() == "{":
            depth, j, body = 0, i + 1, []
            while j < len(lines):
                depth += lines[j].count("{") - lines[j].count("}")
                body.append(lines[j])
                if depth <= 0:
                    break
                j += 1
            inner = " ".join(x.strip() for x in body[1:-1]).strip()
            out[line.strip()] = inner
            i = j + 1
            continue
        i += 1
    return out


def code_restoration(ws: Path, project: Path) -> dict:
    """Game methods that were empty stubs in the recovered export and now have a real body in the build."""
    original = ws / "unity_project" / "ExportedProject" / "Assets" / "Scripts"
    total = restored = 0
    per_file = []
    for f in sorted(original.rglob("*.cs")) if original.is_dir() else []:
        rel = f.relative_to(original)
        if SDK_DIRS.search(rel.as_posix()):
            continue
        try:
            before = _methods(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        stubs = [sig for sig, body in before.items() if STUB_BODY.match(body)]
        if not stubs:
            continue
        nf = project / "Assets" / "Scripts" / rel
        after = _methods(nf.read_text(encoding="utf-8", errors="replace")) if nf.exists() else {}
        done = [sig for sig in stubs if sig in after and not STUB_BODY.match(after[sig])]
        total += len(stubs)
        restored += len(done)
        per_file.append({"file": rel.as_posix(), "stubs": len(stubs), "restored": len(done)})
    todo = sorted((x for x in per_file if x["restored"] < x["stubs"]), key=lambda x: -(x["stubs"] - x["restored"]))
    return {"total": total, "restored": restored, "files": len(per_file), "todo": todo[:25]}


def compute(ws: Path, build: Path, project: Path, tests: dict | None = None, review_score: float | None = None) -> dict:
    from .ingredients import MATCH_OK, coverage
    ws, build = Path(ws), Path(build)
    cov = coverage(ws, build)
    refs = (_json(ws / "ui_reference.json", {}) or {}).get("screens", [])
    matches = _json(build / "ref_matches.json", {}) or {}
    parts: dict[str, dict] = {}
    if refs:
        scores = [(matches.get(r["id"]) or {}).get("score", 0) for r in refs]
        parts["visual"] = {"score": round(sum(scores) / len(scores)),
                           "detail": f"{sum(s >= MATCH_OK for s in scores)}/{len(refs)} màn hình giống ≥ {MATCH_OK:.0f}% "
                                     f"(trung bình {round(sum(scores) / len(scores))}%)"}
    ing = {k: v for k, v in cov.items() if not k.startswith("_") and k != "screens"}
    if ing:
        tot = sum(v["total"] for v in ing.values())
        used = sum(v["used"] for v in ing.values())
        parts["ingredients"] = {"score": round(100 * used / tot) if tot else 0,
                                "detail": ", ".join(f"{k} {v['used']}/{v['total']}" for k, v in ing.items())}
    rt = rules_tested(ws, tests)
    if rt["total"]:
        parts["rules"] = {"score": round(100 * len(rt["covered"]) / rt["total"]),
                          "detail": f"{len(rt['covered'])}/{rt['total']} luật có test đạt"
                                    + (f"; chưa có: {', '.join(rt['missing'][:12])}" if rt["missing"] else "")}
    fp = feel_preservation(ws, project)
    feel = _json(ws / "feel_profile.json", {}) or {}
    sounds = [s for s in feel.get("sound_events", []) if isinstance(s, str)]
    heard = {re.sub(r"[^a-z0-9]", "", x.lower()) for x in ((_json(build / "runtime_seen.json", {}) or {}).get("audio") or {})}
    played = [s for s in sounds if re.sub(r"[^a-z0-9]", "", s.lower()) in heard]
    from .physics import compare as physics_compare
    ph = physics_compare(ws, project)
    if fp["known"] or sounds or ph["known"]:
        pres = fp["preserved"] / fp["known"] if fp["known"] else 1.0
        phys = ph["preserved"] / ph["known"] if ph["known"] else 1.0
        snd = len(played) / len(sounds) if sounds else 1.0
        score = (0.4 * pres + 0.35 * phys + 0.25 * snd) if ph["known"] else (0.6 * pres + 0.4 * snd)
        parts["feel"] = {"score": round(100 * score),
                         "detail": f"{fp['preserved']}/{fp['known']} thông số feel giữ đúng giá trị gốc; "
                                   f"{ph['preserved']}/{ph['known']} giá trị physics giữ đúng; "
                                   f"{len(played)}/{len(sounds)} âm thanh sự kiện đã phát; {rt['feel_tests']} test feel đạt",
                         "changed": ([r for r in fp["rows"] if r["status"] in ("changed", "missing")][:14]
                                     + [{"param": r["param"], "original": str(r["original"])[:80], "now": str(r["now"])[:80]}
                                        for r in ph["rows"] if not r["ok"]][:14])}
    cr = code_restoration(ws, project)
    if cr["total"]:
        parts["code"] = {"score": round(100 * cr["restored"] / cr["total"]),
                         "detail": f"{cr['restored']}/{cr['total']} hàm khung rỗng của game đã có code thật ({cr['files']} file)",
                         "todo": cr["todo"][:12]}
    if review_score is not None:
        parts["review"] = {"score": round(float(review_score)), "detail": "PM so ảnh chạy thử với video gốc"}
    weight = sum(WEIGHTS[k] for k in parts)
    total = round(sum(WEIGHTS[k] * v["score"] for k, v in parts.items()) / weight) if weight else 0
    out = {"score": total, "parts": parts, "rules_missing": rt["missing"]}
    (build / "fidelity.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


LABELS = {"visual": "Giao diện giống ảnh gốc", "ingredients": "Nguyên liệu đã dùng", "rules": "Luật chơi có test",
          "feel": "Game feel giữ nguyên", "code": "Code đã khôi phục", "review": "PM đánh giá"}


def text(fid: dict) -> str:
    rows = [f"Độ giống bản gốc (đo tự động): {fid.get('score', 0)}%"]
    for k, v in (fid.get("parts") or {}).items():
        rows.append(f"- {LABELS.get(k, k)}: {v['score']}% ({v['detail']})")
        for t in (v.get("todo") or [])[:6]:
            rows.append(f"    · {t['file']}: còn {t['stubs'] - t['restored']}/{t['stubs']} hàm rỗng")
        for c in (v.get("changed") or [])[:8]:
            rows.append(f"    · {c['param']} đã {'mất' if c['status'] == 'missing' else 'đổi'}: gốc {c['original']} → {c['now']}")
    return "\n".join(rows)


def feel_checklist(ws: Path) -> str:
    """Docs/ConvertGame/feel_checklist.md: every feel value to copy exactly, with where it lives."""
    feel = _json(ws / "feel_profile.json", {}) or {}
    L = ["# Game feel phải copy y nguyên (checklist)", "",
         "Mọi giá trị dưới đây đo từ dữ liệu gốc. Không đổi, không 'tinh chỉnh cho đẹp'. Giá trị serialized trong prefab/scene",
         "phải giữ nguyên (studio so tự động với bản gốc); code phải đọc và dùng đúng các field đó. Test feel đặt tên bắt đầu",
         "bằng FEEL_ (ví dụ FEEL_ItemMoveDuration). Ưu tiên brief.md nếu producer đã chỉnh.", "",
         "## Thông số thời gian / chuyển động", "| Tham số | Giá trị | Ở đâu |", "|---|---|---|"]
    L += [f"| `{p['param']}` | {', '.join(str(v) for v in p.get('values', []))} | {', '.join(p.get('where', [])[:4])} |"
          for p in feel.get("timing_params", [])]
    if feel.get("curves"):
        L += ["", "## Đường cong (AnimationCurve trong prefab/scene: dùng đúng curve đó, không thay bằng công thức)"]
        L += [f"- `{c['name']}` ({c.get('where')}): {c.get('kind', '')}, {c.get('duration')} s, {c.get('min')}→{c.get('max')}"
              + (f", vượt {c['overshoot_pct']}%" if c.get("overshoot_pct") else "") for c in feel["curves"]]
    if feel.get("clips"):
        L += ["", "## Animation clip (giữ nguyên, phát đúng lúc)"]
        L += [f"- `{c['name']}`: {round(c.get('length') or 0, 3)} s{' lặp' if c.get('loop') else ''}; "
              + "; ".join(f"{t.get('path')} {t.get('property')} {t.get('kind', '')}" for t in c.get("tracks", [])[:3])
              for c in feel["clips"]]
    phys = _json(ws / "physics.json", {}) or {}
    if phys:
        p2 = (phys.get("settings") or {}).get("physics2d") or {}
        tm = (phys.get("settings") or {}).get("time") or {}
        L += ["", "## Physics (giữ NGUYÊN, chi tiết physics.md; studio so tự động với bản gốc)",
              f"- Gravity 2D {p2.get('m_Gravity')}, Fixed Timestep {tm.get('Fixed Timestep')}, TimeScale {tm.get('m_TimeScale')}, "
              f"VelocityIterations {p2.get('m_VelocityIterations')}, PositionIterations {p2.get('m_PositionIterations')}"]
        L += [f"- Vật liệu `{m['name']}`: friction {m.get('friction')}, bounciness {m.get('bounciness')}" for m in phys.get("materials", [])]
        L += [f"- {r['source']}/`{r['object']}` {r['component']} x{r['count']}: "
              + ", ".join(f"{k.removeprefix('m_')}={v}" for k, v in r["fields"].items()
                          if k in ("m_BodyType", "m_Mass", "m_LinearDrag", "m_AngularDrag", "m_GravityScale", "m_Material",
                                   "m_Radius", "m_Size", "m_Constraints", "m_Frequency", "m_DampingRatio", "m_Distance"))
              for r in phys.get("profiles", []) if r["kind"] in ("body", "joint", "effector")][:16]
        if phys.get("code_fields"):
            L.append("- Field physics gán bằng code (đo từ video, motion.md): "
                     + ", ".join(f"`{c['class']}.{c['field']}`" for c in phys["code_fields"][:20]))
    for mfile in sorted((ws / "videos").glob("*/motion/motion.json")) if (ws / "videos").is_dir() else []:
        mo = _json(mfile, {}) or {}
        top = [p for p in mo.get("patterns", []) if p.get("ease") != "?" and p["count"] >= 3][:12]
        if top:
            L += ["", "## Chuyển động đo từ video gốc (chuyển động do code: dùng đúng thời lượng + ease này, chi tiết motion.md)"]
            L += [f"- {p['direction']} ({p.get('reach', '')}): {p['ease']} ({int(p.get('ease_agree', 1) * 100)}% đồng thuận), {p['duration_s']} s, "
                  f"~{p['distance_px']} px, đỉnh {p['peak_speed_px_s']} px/s, x{p['count']}"
                  + (f", vượt {p['overshoot_pct']}%" if p.get("overshoot_pct", 0) >= 5 else "")
                  + (f", gia tốc {p['accel']} {p['accel_unit']}" if p.get("accel") is not None else "") for p in top]
    af = _json(ws / "audio_feel.json", {}) or {}
    if af.get("events"):
        L += ["", "## Sự kiện → âm thanh (bảng âm thanh gốc, chi tiết audio_feel.md: phát đúng clip cho đúng sự kiện)"]
        L += [f"- {e.get('event') or e.get('value')}: " + ", ".join(f"`{c}`" for c in e["clips"]) for e in af["events"][:40]]
    music = [c for c in af.get("clips", []) if c.get("bpm") is not None]
    if music:
        L += ["", "## Nhạc (giữ file, phát lặp như gốc)"]
        L += [f"- `{c['file']}`: {c['duration_s']} s, ~{c['bpm']} BPM, RMS {c['rms_db']} dB, lặp mượt {'có' if c.get('loopable') else 'không'}"
              for c in music]
    mw = (af.get("middleware") or {})
    if mw.get("note"):
        L += ["", f"⚠️ {mw['note']} ({mw.get('files') or mw.get('code')})"]
    if feel.get("sound_events"):
        L += ["", "## Âm thanh theo sự kiện (phát đúng sự kiện, đúng file)",
              ", ".join(f"`{s}`" for s in feel["sound_events"] if isinstance(s, str))]
    if feel.get("effects"):
        L += ["", "## Hiệu ứng có tên", ", ".join(f"`{e}`" for e in feel["effects"])]
    for a in sorted((ws / "videos").glob("*/analysis.json")) if (ws / "videos").is_dir() else []:
        d = _json(a, {}) or {}
        if d.get("feel_moments"):
            L += ["", f"## Khoảnh khắc feel thấy trong video gốc ({a.parent.name[:12]}…)"]
            L += [f"- {m.get('timestamp')}: **{m.get('event')}**: {m.get('visual')}; âm thanh: {m.get('audio')}; "
                  f"~{m.get('approx_duration_ms')} ms" for m in d["feel_moments"]]
    if feel.get("summary"):
        L += ["", "## Tóm tắt"] + [f"- {s}" for s in feel["summary"]]
    return "\n".join(L) + "\n"


def video_analysis_doc(ws: Path) -> str:
    """All gameplay video analyses (AI) in one doc: observed rules, feel moments, UI flow, answers."""
    parts = []
    for a in sorted((ws / "videos").glob("*/analysis.md")) if (ws / "videos").is_dir() else []:
        parts.append(a.read_text(encoding="utf-8", errors="replace"))
    return ("# Phân tích video gameplay gốc (AI)\n\nNguồn bằng chứng về luật chơi, nhịp độ và game feel khi chạy thật.\n\n"
            + "\n\n---\n\n".join(parts)) if parts else ""
