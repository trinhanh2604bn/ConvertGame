"""Game-feel profile from the game's own serialized data (no guessing from video).

Open-source "juice" tools (MMFeedbacks, Juicee, Squeezer…) help *author* feel; nothing measures it. We can,
because AssetRipper gives us the real values the designers tuned:
  - timing parameters on game components (…Duration, …Delay, …Speed, …Scale, shake/punch/strength…)
  - AnimationCurves on components (popup in/out curves…) → evaluated (Hermite) and classified
    (linear / ease-in / ease-out / ease-in-out / overshoot / bounce / pulse), with overshoot % and a PNG plot
  - AnimationClips (.anim) → per-property motion (punch scale, pulse, spin, slide…) with duration and range
  - feedback channels: haptics, particles, sound events, tween/feedback libraries in the build
Writes feel_profile.json + feel.md in the workspace and PNG plots in output/feel/.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .levels import load_unity_yaml

FEEL_KEY = re.compile(r"(duration|delay|time|speed|scale|offset|shake|punch|strength|amplitude|frequency|"
                      r"vibrat|haptic|bounce|elastic|ease|overshoot|interval|fade|squash|stretch|jump|force)", re.I)
SKIP_KEY = re.compile(r"(^m_|dontdestroy|timeRegisters|typeName|^IS_|Enabled$)", re.I)
FEEL_LIBS = {
    "DOTween": "tween (DOTween)", "LeanTween": "tween (LeanTween)", "PrimeTween": "tween (PrimeTween)",
    "Lofelt.NiceVibrations": "haptics (Nice Vibrations)", "MoreMountains.Feedbacks": "feedbacks (MMFeedbacks/Feel)",
    "MoreMountains.Feel": "feedbacks (Feel)", "Cinemachine": "camera (Cinemachine)", "Unity.Cinemachine": "camera (Cinemachine)",
    "spine-unity": "2D skeletal animation (Spine)", "Unity.2D.Animation.Runtime": "2D skeletal animation (Unity 2D Animation)",
    "Coffee.UIParticle": "UI particles", "UnityUIExtensions": "UI extensions", "Febucci": "text animation (Text Animator)",
}


# ---------------------------------------------------------------- curves
def _keys(curve, axis: str | None = None) -> list[dict]:
    """Keyframes of an AnimationCurve. Vector curves (position/scale/euler) use `axis`, or the axis that moves most."""
    if isinstance(curve, dict):
        curve = curve.get("m_Curve", curve.get("curve", {}).get("m_Curve") if isinstance(curve.get("curve"), dict) else None)
    if not isinstance(curve, list):
        return []
    if axis is None and curve and isinstance(curve[0], dict) and isinstance(curve[0].get("value"), dict):
        best, axis = -1.0, "x"
        for a in ("x", "y", "z"):
            vals = [_f(k.get("value"), a) for k in curve if isinstance(k, dict)]
            rng = (max(vals) - min(vals)) if vals else 0
            if rng > best:
                best, axis = rng, a
    out = []
    for k in curve:
        if isinstance(k, dict) and "time" in k and "value" in k:
            try:
                out.append({"t": float(k["time"]), "v": _f(k["value"], axis or "x"),
                            "in": _f(k.get("inSlope"), axis or "x"), "out": _f(k.get("outSlope"), axis or "x"),
                            "axis": axis})
            except (TypeError, ValueError):
                pass
    return sorted(out, key=lambda k: k["t"])


def _f(x, axis: str = "x") -> float:
    if isinstance(x, dict):
        x = x.get(axis, 0)
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if x != x or abs(x) == float("inf") else x  # NaN/inf (stepped tangents) → flat


def evaluate(keys: list[dict], t: float) -> float:
    if not keys:
        return 0.0
    if t <= keys[0]["t"]:
        return keys[0]["v"]
    for a, b in zip(keys, keys[1:]):
        if t <= b["t"]:
            dt = b["t"] - a["t"]
            if dt <= 0:
                return b["v"]
            s = (t - a["t"]) / dt
            h00, h10 = 2 * s**3 - 3 * s**2 + 1, s**3 - 2 * s**2 + s
            h01, h11 = -2 * s**3 + 3 * s**2, s**3 - s**2
            return h00 * a["v"] + h10 * dt * a["out"] + h01 * b["v"] + h11 * dt * b["in"]
    return keys[-1]["v"]


def classify(keys: list[dict]) -> dict:
    """Shape of a curve: kind, duration, overshoot %, and 33 samples (for plots/AI)."""
    if len(keys) < 2:
        return {"kind": "constant", "duration": 0.0}
    t0, t1 = keys[0]["t"], keys[-1]["t"]
    dur = t1 - t0
    samples = [evaluate(keys, t0 + dur * i / 32) for i in range(33)]
    v0, v1 = samples[0], samples[-1]
    lo, hi = min(samples), max(samples)
    span = hi - lo
    info = {"duration": round(dur, 3), "start": round(v0, 3), "end": round(v1, 3), "min": round(lo, 3),
            "max": round(hi, 3), "samples": [round(s, 4) for s in samples]}
    if span < 1e-6:
        return {**info, "kind": "constant"}
    peaks = sum(1 for i in range(1, 32) if samples[i] > samples[i - 1] and samples[i] >= samples[i + 1]
                and samples[i] - lo > 0.1 * span)
    if abs(v1 - v0) < 0.05 * span:  # comes back to where it started
        return {**info, "kind": "pulse" if peaks <= 1 else "wobble", "peak": round(hi if hi - v0 > v0 - lo else lo, 3)}
    n = [(s - v0) / (v1 - v0) for s in samples]
    over = max(n) - 1
    under = -min(n)
    q1, q3 = n[8], n[24]
    if peaks >= 2 and over > 0.02:
        kind = "bounce/elastic"
    elif over > 0.02:
        kind = "overshoot (back)"
    elif under > 0.02:
        kind = "anticipation"
    elif q1 < 0.2 and q3 > 0.8:  # smoothstep: q1≈0.16, q3≈0.84
        kind = "ease-in-out"
    elif q1 > 0.35:
        kind = "ease-out"
    elif q1 < 0.2:
        kind = "ease-in"
    else:
        kind = "linear"
    return {**info, "kind": kind, "overshoot_pct": round(max(over, 0) * 100, 1),
            "anticipation_pct": round(max(under, 0) * 100, 1)}


def plot_curve(samples: list[float], dest: Path, title: str = "", w: int = 220, h: int = 130) -> None:
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    d = ImageDraw.Draw(img)
    lo, hi = min(samples), max(samples)
    if hi - lo < 1e-9:
        hi = lo + 1
    pad = 14
    d.rectangle((pad, pad, w - pad, h - pad), outline=(230, 220, 240))
    pts = [(pad + (w - 2 * pad) * i / (len(samples) - 1), h - pad - (h - 2 * pad) * (s - lo) / (hi - lo))
           for i, s in enumerate(samples)]
    d.line(pts, fill=(255, 120, 170), width=3)
    d.text((pad, 1), title[:34], fill=(61, 44, 79))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)


# ---------------------------------------------------------------- scanning
def _scan_component(script: str, data: dict, sink: dict, curves: list, where: str) -> None:
    for key, val in data.items():
        if SKIP_KEY.search(str(key)):
            continue
        if isinstance(val, dict) and "m_Curve" in val:
            ks = _keys(val)
            if len(ks) >= 2:
                curves.append({"name": f"{script}.{key}", "where": where, **classify(ks)})
            continue
        if isinstance(val, (int, float)) and not isinstance(val, bool) and FEEL_KEY.search(str(key)):
            sink[f"{script}.{key}"].append(round(float(val), 4))


def _guid_map(project: Path) -> dict[str, str]:
    from .digest import script_guid_map
    return script_guid_map(project)


def scan_project(project: Path, max_level_prefabs: int = 2) -> dict:
    gmap = _guid_map(project)
    params: dict[str, list[float]] = defaultdict(list)
    where_used: dict[str, set] = defaultdict(set)
    curves: list[dict] = []
    channels = defaultdict(int)
    sound_ids: set[str] = set()
    named_effects: set[str] = set()
    files = sorted((project / "Assets").rglob("*.unity")) + sorted((project / "Assets").rglob("*.prefab"))
    level_like = re.compile(r"^(Level|Challenge|Stage|Lv)\s*\d+", re.I)
    level_seen = 0
    for f in files:
        if level_like.match(f.stem):
            level_seen += 1
            if level_seen > max_level_prefabs:  # level prefabs repeat the same tuning; sample a couple
                continue
        objs = load_unity_yaml(f)
        for fid, (cls, d) in objs.items():
            if cls == 198:
                channels["particle systems"] += 1
            elif cls == 82:
                channels["audio sources"] += 1
            elif cls == 95:
                channels["animators"] += 1
            elif cls == 114 and isinstance(d, dict):
                script = gmap.get((d.get("m_Script") or {}).get("guid"))
                if not script:
                    continue
                before = {k: len(v) for k, v in params.items()}
                _scan_component(script, {k: v for k, v in d.items() if not str(k).startswith("m_")},
                                params, curves, f.stem)
                for k, v in params.items():
                    if len(v) != before.get(k, 0):
                        where_used[k].add(f.stem)
                low = script.lower()
                if "vibrat" in low or "haptic" in low:
                    channels["haptic components"] += 1
                if "particle" in low or "effect" in low:
                    channels["effect components"] += 1
                    for v in d.values():  # named effects, e.g. GmtEffectManager.effects[EffectName=…]
                        if isinstance(v, list):
                            named_effects.update(str(x.get(k)) for x in v if isinstance(x, dict)
                                                 for k in ("EffectName", "effectName", "name", "id") if x.get(k))
                if "sound" in low or "audio" in low:
                    channels["sound components"] += 1
                    for v in d.values():  # sound ids, e.g. SoundManager.soundInfos[id=…]
                        if isinstance(v, list):
                            sound_ids.update(str(x.get(k)) for x in v if isinstance(x, dict)
                                             for k in ("id", "soundId", "name", "key") if x.get(k))
    table = []
    for k, vals in sorted(params.items()):
        uniq = sorted(set(vals))
        if set(uniq) <= {0.0, 1.0} and not re.search(r"(duration|delay|speed|scale)", k, re.I):
            continue  # on/off flags, not tuning values
        table.append({"param": k, "values": uniq[:8], "count": len(vals), "where": sorted(where_used[k])[:5]})
    # de-duplicate identical curves (same component+field+shape)
    seen, uniq_curves = set(), []
    for c in curves:
        key = (c["name"], tuple(c.get("samples", [])[::4]))
        if key not in seen:
            seen.add(key)
            uniq_curves.append(c)
    return {"params": table, "curves": uniq_curves, "channels": dict(channels),
            "sound_ids": sorted(sound_ids), "effects": sorted(named_effects)}


def scan_clips(project: Path) -> list[dict]:
    out = []
    for f in sorted((project / "Assets").rglob("*.anim")):
        objs = load_unity_yaml(f)
        for _, (cls, d) in objs.items():
            if cls != 74 or not isinstance(d, dict):
                continue
            settings = d.get("m_AnimationClipSettings") or {}
            clip = {"name": d.get("m_Name", f.stem), "sample_rate": d.get("m_SampleRate"),
                    "loop": bool(settings.get("m_LoopTime")), "length": _f(settings.get("m_StopTime")),
                    "tracks": []}
            for group, prop in (("m_PositionCurves", "position"), ("m_ScaleCurves", "scale"),
                                ("m_EulerCurves", "rotation"), ("m_FloatCurves", None)):
                for tr in d.get(group) or []:
                    if not isinstance(tr, dict):
                        continue
                    ks = _keys(tr.get("curve"))
                    shape = classify(ks)
                    name = prop or tr.get("attribute", "float")
                    if prop and ks and ks[0].get("axis"):
                        name = f"{prop}.{ks[0]['axis']}"
                    clip["tracks"].append({"property": name, "path": tr.get("path") or "(root)",
                                           **{k: shape[k] for k in shape if k != "samples"},
                                           "samples": shape.get("samples")})
            for tr in d.get("m_PPtrCurves") or []:  # sprite swaps (flipbook)
                frames = (tr or {}).get("curve") or []
                clip["tracks"].append({"property": f"sprite flipbook ({len(frames)} frames)",
                                       "path": tr.get("path") or "(root)", "kind": "flipbook",
                                       "duration": clip["length"]})
            clip["motion"] = _describe_clip(clip)
            out.append(clip)
    return out


def _describe_clip(clip: dict) -> str:
    parts = []
    for t in clip["tracks"]:
        p, kind = t["property"], t.get("kind")
        if kind == "constant":
            continue
        if p.startswith("sprite flipbook"):
            parts.append(p)
        elif p.startswith("scale") and kind in ("pulse", "wobble"):
            parts.append(f"punch/pulse scale to {t.get('peak')}")
        elif p.startswith("rotation") and abs((t.get("end") or 0) - (t.get("start") or 0)) >= 300:
            parts.append("spin")
        elif p.startswith("rotation"):
            parts.append(f"rotate {kind} ({t.get('min')}°…{t.get('max')}°)")
        elif p.startswith("position"):
            parts.append(f"move ({kind})")
        elif "alpha" in p.lower() or "color" in p.lower():
            parts.append(f"fade {p} ({kind})")
        else:
            parts.append(f"{p} ({kind})")
    return ", ".join(dict.fromkeys(parts)) or "no tracks"


def feel_libraries(workspace: Path) -> list[str]:
    cm = workspace / "code" / "code_map.json"
    if not cm.exists():
        return []
    asms = json.loads(cm.read_text(encoding="utf-8")).get("third_party_assemblies", [])
    found = []
    for asm in asms:
        for prefix, label in FEEL_LIBS.items():
            if asm.startswith(prefix) and label not in found:
                found.append(label)
    return found


def sound_events(workspace: Path) -> list[str]:
    """Sound ids the game's sound manager knows (best effort: any component field `id=` in the digest)."""
    dg = workspace / "game_digest.md"
    if not dg.exists():
        return []
    m = re.search(r"SoundManager\([^)]*\)", dg.read_text(encoding="utf-8"))
    return re.findall(r"id=([\w\-]+)", m.group(0)) if m else []


def build_feel_profile(workspace: Path, log=print) -> dict:
    ws = Path(workspace)
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return {"skipped": "no Unity project"}
    scan = scan_project(project)
    clips = scan_clips(project)
    out_dir = ws / "output" / "feel"
    for i, c in enumerate(scan["curves"]):
        if c.get("samples"):
            f = out_dir / f"curve_{i:02d}.png"
            plot_curve(c["samples"], f, f"{c['name']} · {c['kind']}")
            c["plot"] = f"feel/{f.name}"
    for clip in clips:
        for j, t in enumerate(clip["tracks"]):
            if t.get("samples") and t.get("kind") != "constant":
                f = out_dir / f"clip_{re.sub(r'[^A-Za-z0-9]+', '_', clip['name'])}_{j}.png"
                plot_curve(t["samples"], f, f"{clip['name']} {t['property']} · {t['kind']}")
                t["plot"] = f"feel/{f.name}"
    profile = {
        "libraries": feel_libraries(ws),
        "channels": scan["channels"],
        "sound_events": scan["sound_ids"] or sound_events(ws),
        "effects": scan["effects"],
        "timing_params": scan["params"],
        "curves": scan["curves"],
        "clips": clips,
    }
    profile["summary"] = summarise(profile)
    (ws / "feel_profile.json").write_text(json.dumps(profile, indent=1, ensure_ascii=False), encoding="utf-8")
    (ws / "feel.md").write_text(to_markdown(profile), encoding="utf-8")
    log(f"      feel: {len(scan['params'])} timing params, {len(scan['curves'])} curves, {len(clips)} clips")
    from .physics import build_physics_profile
    phys = build_physics_profile(ws, log=log)
    return {"params": len(scan["params"]), "curves": len(scan["curves"]), "clips": len(clips),
            "physics": phys.get("profiles", 0)}


def summarise(p: dict) -> list[str]:
    """A few human sentences: the game's 'feel signature'."""
    out = []
    durs = [v for row in p["timing_params"] if re.search(r"duration", row["param"], re.I)
            for v in row["values"] if 0 < v <= 5]
    if durs:
        durs.sort()
        out.append(f"Tween durations range {durs[0]:g}–{durs[-1]:g}s (median {durs[len(durs) // 2]:g}s): "
                   + ("snappy" if durs[len(durs) // 2] <= 0.3 else "relaxed") + " pacing.")
    kinds = defaultdict(int)
    for c in p["curves"]:
        kinds[c["kind"]] += 1
    if kinds:
        out.append("Curve shapes: " + ", ".join(f"{k} ×{n}" for k, n in sorted(kinds.items(), key=lambda x: -x[1])) + ".")
    over = [c for c in p["curves"] if c.get("overshoot_pct", 0) > 2]
    if over:
        out.append(f"Overshoot used for pop-in feel (up to {max(c['overshoot_pct'] for c in over):g}%).")
    if p["clips"]:
        out.append("Animation clips: " + "; ".join(f"{c['name']} = {c['motion']}" for c in p["clips"][:8]) + ".")
    ch = p["channels"]
    fb = [lib for lib in p["libraries"]]
    if fb:
        out.append("Feel libraries: " + ", ".join(fb) + ".")
    if ch:
        out.append("Feedback channels: " + ", ".join(f"{k} {v}" for k, v in ch.items()) + ".")
    if p["sound_events"]:
        out.append(f"{len(p['sound_events'])} sound events: " + ", ".join(p["sound_events"][:20]) + ".")
    if p.get("effects"):
        out.append("Named effects: " + ", ".join(p["effects"][:15]) + ".")
    return out


def to_markdown(p: dict) -> str:
    md = ["# Game feel profile", "", "Đo từ dữ liệu gốc trong game (giá trị designer đã chỉnh), không suy từ video.", ""]
    md += [f"- {s}" for s in p["summary"]] + [""]
    md += ["## Tham số thời gian / chuyển động", "", "| Tham số | Giá trị | Số lần | Ở đâu |", "|---|---|---|---|"]
    md += [f"| `{r['param']}` | {', '.join(f'{v:g}' for v in r['values'])} | {r['count']} | {', '.join(r['where'])} |"
           for r in p["timing_params"]]
    md += ["", "## Đường cong (AnimationCurve)", "", "| Đường cong | Dạng | Thời lượng | Vượt (%) | Ở đâu |", "|---|---|---|---|---|"]
    md += [f"| `{c['name']}` | {c['kind']} | {c.get('duration', 0):g}s | {c.get('overshoot_pct', 0):g} | {c['where']} |"
           for c in p["curves"]]
    md += ["", "## Animation clip", "", "| Clip | Dài | Lặp | Chuyển động |", "|---|---|---|---|"]
    md += [f"| {c['name']} | {c['length']:g}s | {'có' if c['loop'] else 'không'} | {c['motion']} |" for c in p["clips"]]
    return "\n".join(md) + "\n"
