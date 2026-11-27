"""Motion measured from the gameplay video: the feel values code sets at runtime (lost in IL2CPP).

No open-source tool extracts easing/physics from footage, so this combines standard pieces:
  1. three-frame differencing on a small grey copy of every frame at the video's own frame rate (dense optical flow
     was tried first: it loses small fast sprites over a busy board),
  2. changed blobs tracked frame to frame with a constant-velocity gate,
  3. per track: duration, distance, direction, peak speed and when it happens,
     ease fit: cumulative progress along the main direction vs time, least squares against the easing families
     DOTween uses (Linear, In/Out/InOut Quad/Cubic/Quart/Sine/Expo, OutBack, OutBounce, OutElastic),
     overshoot/settle (progress beyond 1 then back), and for falling or rising tracks a constant-acceleration fit
     (v = v0 + a t) → acceleration in px/s² and in Unity units/s² when the camera size is known,
  4. similar tracks grouped into motion patterns (direction, duration, ease) with counts and example times.
Writes motion.json, motion.md and speed-curve plots. compare(a, b) matches patterns of two analyses (original video
vs a rebuild recording) and lists duration / ease / acceleration differences.
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import numpy as np

WORK_W = 180  # analysis width (px): small enough for 30 fps flow on CPU, enough for game objects
DIFF_THR = 22  # grey-level change counted as motion
MIN_AREA = 8  # px² at WORK_W
MAX_MISS = 4  # frames a track may stay hidden before it ends
LONG_REACH = 0.35  # share of the video width: a 'long' travel
NEW_GATE = 0.15  # search radius (share of width) for a track's 2nd point, before its speed is known
MIN_DIST = 0.06  # travel shorter than this share of the width is ignored
MIN_STRAIGHT = 0.6  # net displacement / path length
MIN_EASE_FRAMES = 6  # fewer samples cannot tell easing families apart


# ------------------------------------------------------------------ easing families (t, p in 0..1)
def _back(t, s=1.70158):
    t = t - 1
    return t * t * ((s + 1) * t + s) + 1


def _bounce(t):
    n, d = 7.5625, 2.75
    t = np.asarray(t, float)
    out = np.empty_like(t)
    for i, x in enumerate(t):
        if x < 1 / d:
            out[i] = n * x * x
        elif x < 2 / d:
            x -= 1.5 / d
            out[i] = n * x * x + 0.75
        elif x < 2.5 / d:
            x -= 2.25 / d
            out[i] = n * x * x + 0.9375
        else:
            x -= 2.625 / d
            out[i] = n * x * x + 0.984375
    return out


def _elastic(t):
    t = np.asarray(t, float)
    return np.where(t <= 0, 0, np.where(t >= 1, 1, 2 ** (-10 * t) * np.sin((t * 10 - 0.75) * (2 * math.pi / 3)) + 1))


EASES = {
    "Linear": lambda t: t,
    "InQuad": lambda t: t ** 2, "OutQuad": lambda t: 1 - (1 - t) ** 2,
    "InOutQuad": lambda t: np.where(t < .5, 2 * t * t, 1 - (-2 * t + 2) ** 2 / 2),
    "InCubic": lambda t: t ** 3, "OutCubic": lambda t: 1 - (1 - t) ** 3,
    "InOutCubic": lambda t: np.where(t < .5, 4 * t ** 3, 1 - (-2 * t + 2) ** 3 / 2),
    "OutQuart": lambda t: 1 - (1 - t) ** 4,
    "InSine": lambda t: 1 - np.cos(t * math.pi / 2), "OutSine": lambda t: np.sin(t * math.pi / 2),
    "InOutSine": lambda t: -(np.cos(math.pi * t) - 1) / 2,
    "OutExpo": lambda t: np.where(t >= 1, 1, 1 - 2 ** (-10 * t)),
    "OutBack": _back, "OutBounce": _bounce, "OutElastic": _elastic,
}


def fit_ease(progress: list[float]) -> dict:
    """Best easing family for a normalised progress curve (first sample 0, last 1)."""
    p = np.asarray(progress, float)
    t = np.linspace(0, 1, len(p))
    scores = sorted((float(np.sqrt(np.mean((np.asarray(f(t), float) - p) ** 2))), name) for name, f in EASES.items())
    best, second = scores[0], scores[1]
    return {"ease": best[1], "rmse": round(best[0], 3), "next": second[1], "next_rmse": round(second[0], 3),
            "overshoot_pct": round(max(0.0, float(p.max()) - 1) * 100, 1)}


# ------------------------------------------------------------------ video → tracks
def _frames(video: Path, width: int = WORK_W):
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,r_frame_rate:stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(video)],
                           capture_output=True, text=True)
    st = json.loads(probe.stdout or "{}").get("streams", [{}])[0]
    W, H = int(st.get("width", 0)), int(st.get("height", 0))
    rot = (st.get("tags") or {}).get("rotate") or next((d.get("rotation") for d in st.get("side_data_list", [])
                                                        if "rotation" in d), 0)
    if abs(int(float(rot or 0))) % 180 == 90:  # phone recordings: stored landscape, played portrait (ffmpeg autorotates)
        W, H = H, W
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    h = int(round(H * width / W / 2) * 2) if W else 0
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={width}:{h}", "-f", "rawvideo",
                             "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = width * h
    meta = {"fps": round(fps, 3), "width": W, "height": H, "work_w": width, "work_h": h}

    def gen():
        try:
            while True:
                buf = proc.stdout.read(size)
                if len(buf) < size:
                    break
                yield np.frombuffer(buf, np.uint8).reshape(h, width)
        finally:
            proc.kill()
            proc.wait()
    return meta, gen()


def _regions(before: np.ndarray, now: np.ndarray, after: np.ndarray) -> list[dict]:
    """Moving blobs at frame `now` by three-frame differencing: changed vs the frame before AND vs the frame after.
    Plain two-frame differencing shows a fast sprite twice (where it left and where it arrived); the AND keeps only
    where it is now. Optical flow loses such small fast objects on textured backgrounds; differencing does not."""
    import cv2
    b, n, a = (cv2.GaussianBlur(x, (3, 3), 0) for x in (before, now, after))
    d = np.minimum(cv2.absdiff(b, n), cv2.absdiff(n, a))
    mask = cv2.dilate((d > DIFF_THR).astype(np.uint8), np.ones((3, 3), np.uint8))
    n, _, stats, cent = cv2.connectedComponentsWithStats(mask, 8)
    return [{"c": (float(cent[i][0]), float(cent[i][1])), "area": int(stats[i, cv2.CC_STAT_AREA])}
            for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= MIN_AREA]


def track(video: Path, max_seconds: float | None = None, log=print) -> tuple[dict, list[dict]]:
    """Blob tracks (frame index, centroid, area) with a constant-velocity gate."""
    meta, frames = _frames(video)
    fps = meta["fps"] or 30
    tracks, active, prev, prev2, i = [], [], None, None, -1
    for k_, f in enumerate(frames):
        if max_seconds and k_ / fps > max_seconds:
            frames.close()
            break
        i = k_ - 1  # blobs belong to the middle frame of (prev2, prev, f)
        if prev2 is not None:
            regs = _regions(prev2, prev, f)
            # global greedy assignment: closest (track, blob) pairs first, gate from the track's own speed
            pairs = []
            for ti, tr in enumerate(active):
                x, y = tr["pos"][-1]
                ahead = i - tr["frames"][-1]  # > 1 while the object is hidden (passing over look-alike sprites)
                if len(tr["pos"]) > 1:
                    gap = tr["frames"][-1] - tr["frames"][-2]
                    vx, vy = (x - tr["pos"][-2][0]) / gap, (y - tr["pos"][-2][1]) / gap
                    gate = max(10.0, 3.0 * math.hypot(vx, vy)) * (1 + 0.5 * (ahead - 1))
                else:
                    vx = vy = 0.0
                    gate = NEW_GATE * meta["work_w"] * ahead
                for j, r in enumerate(regs):
                    dd = math.hypot(r["c"][0] - x - vx * ahead, r["c"][1] - y - vy * ahead)
                    if dd < gate:
                        pairs.append((dd, ti, j))
            used, moved = set(), set()
            for _, ti, j in sorted(pairs):
                if ti in moved or j in used:
                    continue
                moved.add(ti)
                used.add(j)
                tr = active[ti]
                tr["miss"] = 0
                tr["frames"].append(i)
                tr["pos"].append(regs[j]["c"])
                tr["area"].append(regs[j]["area"])
            for ti, tr in enumerate(active):
                if ti not in moved:
                    tr["miss"] += 1
            active += [{"frames": [i], "pos": [r["c"]], "area": [r["area"]], "miss": 0}
                       for j, r in enumerate(regs) if j not in used]
            tracks += [t for t in active if t["miss"] > MAX_MISS]
            active = [t for t in active if t["miss"] <= MAX_MISS]
        prev2, prev = prev, f
    tracks += active
    meta["frames"] = i + 2
    log(f"      motion: {meta['frames']} khung hình @ {fps} fps, {len(tracks)} vệt thô")
    return meta, tracks


def _describe(tr: dict, meta: dict, px_per_unit: float | None) -> dict | None:
    n = len(tr["frames"])
    if n < 4:
        return None
    fps, k = meta["fps"], meta["width"] / meta["work_w"]  # work px → video px
    pos = np.asarray(tr["pos"], float)
    disp = pos[-1] - pos[0]
    dist = float(np.hypot(*disp))
    if dist < MIN_DIST * meta["work_w"]:
        return None
    steps = np.diff(pos, axis=0)
    path = float(np.hypot(*steps.T).sum())
    if path <= 0 or dist / path < MIN_STRAIGHT:  # jitter, rotation, scaling in place: not a travel
        return None
    u = disp / dist
    prog = np.clip(((pos - pos[0]) @ u) / dist, -0.5, 2.0)  # 0 → 1 along the main direction
    t = (np.asarray(tr["frames"]) - tr["frames"][0]) / fps
    dt = np.diff(t)
    vel = steps / dt[:, None] * k  # video px/s, between samples
    speed = np.hypot(vel[:, 0], vel[:, 1])
    ang = math.degrees(math.atan2(-u[1], u[0]))  # 0 = right, 90 = up
    d = {"t0": round(tr["frames"][0] / fps, 2), "duration_s": round(float(t[-1]), 3),
         "distance_px": round(dist * k), "direction_deg": round(ang), "peak_speed_px_s": round(float(speed.max())),
         "peak_at": round(float(np.argmax(speed)) / max(len(speed) - 1, 1), 2),
         "speed": [round(float(s)) for s in speed], "frames": n,
         **(fit_ease(prog.tolist()) if n >= MIN_EASE_FRAMES else {"ease": "?", "rmse": 1.0, "overshoot_pct": 0.0})}
    if n >= 6 and abs(u[1]) > 0.8:  # mostly vertical: constant acceleration? (free fall / launch)
        tm = (t[:-1] + t[1:]) / 2
        vy = vel[:, 1]  # +down
        a, b = np.polyfit(tm, vy, 1)
        ss = float(((vy - vy.mean()) ** 2).sum()) or 1.0
        r2 = 1 - float(((vy - (a * tm + b)) ** 2).sum()) / ss
        if r2 > 0.6:
            d["accel_px_s2"] = round(float(a))
            d["accel_r2"] = round(r2, 2)
            if px_per_unit:
                d["accel_unit_s2"] = round(float(a) / px_per_unit, 2)
    return d


def _bucket(dir_deg: float) -> str:
    return ["phải", "lên-phải", "lên", "lên-trái", "trái", "xuống-trái", "xuống", "xuống-phải"][int(((dir_deg + 22.5) % 360) // 45)]


def patterns(moves: list[dict], width: int = 720) -> list[dict]:
    """Group moves by direction, reach (long travel vs short nudge) and duration class. Long travels across the
    screen are usually code-driven (tweens to a target); short ones are mostly physics settling."""
    groups: dict[tuple, list[dict]] = {}
    for m in moves:
        dur = m["duration_s"]
        reach = "xa" if m["distance_px"] >= LONG_REACH * width else "gần"
        key = (_bucket(m["direction_deg"]), reach, round(math.log(max(dur, 0.04), 1.35)))
        groups.setdefault(key, []).append(m)
    out = []
    for (direction, reach, _), ms in groups.items():
        good = [x for x in ms if x["rmse"] <= 0.12 and x["ease"] != "?"] or ms
        votes: dict[str, float] = {}
        for x in good:  # better fits weigh more
            votes[x["ease"]] = votes.get(x["ease"], 0) + 1 / (0.02 + x["rmse"])
        ease = max(votes, key=votes.get)
        agree = round(sum(x["ease"] == ease for x in good) / len(good), 2)
        durs = sorted(x["duration_s"] for x in ms)
        acc = [x["accel_unit_s2"] for x in ms if "accel_unit_s2" in x] or [x["accel_px_s2"] for x in ms if "accel_px_s2" in x]
        out.append({"direction": direction, "reach": reach, "ease": ease, "ease_agree": agree, "count": len(ms), "duration_s": durs[len(durs) // 2],
                    "duration_range": [durs[0], durs[-1]],
                    "distance_px": sorted(x["distance_px"] for x in ms)[len(ms) // 2],
                    "peak_speed_px_s": sorted(x["peak_speed_px_s"] for x in ms)[len(ms) // 2],
                    "overshoot_pct": max(x["overshoot_pct"] for x in ms),
                    "rmse": round(sum(x["rmse"] for x in good) / len(good), 3),
                    "accel": sorted(acc)[len(acc) // 2] if acc else None,
                    "accel_unit": "unit/s²" if any("accel_unit_s2" in x for x in ms) else "px/s²",
                    "times": [x["t0"] for x in ms[:6]]})
    out.sort(key=lambda p: (p["reach"] != "xa", -p["count"]))
    return out


def px_per_unit(ws: Path, video_h: int) -> float | None:
    """Video px per Unity unit from the main orthographic camera size (kit.json project settings)."""
    try:
        kit = json.loads((ws / "kit.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sizes = (kit.get("ui") or {}).get("ortho_sizes") or []  # [[size, count], …], most used first
    size = next((float(s[0] if isinstance(s, list) else s) for s in sizes if s), None)
    return video_h / (2 * size) if size else None


def analyse(video: Path, out_dir: Path, ws: Path | None = None, max_seconds: float | None = None, log=print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    meta, tracks = track(video, max_seconds, log=log)
    ppu = px_per_unit(ws, meta["height"]) if ws else None
    moves = [d for d in (_describe(t, meta, ppu) for t in tracks) if d]
    moves.sort(key=lambda m: m["t0"])
    res = {"video": video.name, "meta": meta, "px_per_unit": round(ppu, 2) if ppu else None,
           "moves": moves, "patterns": patterns(moves, meta["width"])}
    (out_dir / "motion.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    _plots(res, out_dir)
    log(f"      motion: {len(moves)} chuyển động, {len(res['patterns'])} kiểu")
    return res


def _plots(res: dict, out_dir: Path) -> None:
    from .feel import plot_curve
    for i, p in enumerate(res["patterns"][:8]):
        ex = next((m for m in res["moves"] if m["t0"] in p["times"] and m["ease"] == p["ease"]), None)
        if ex and len(ex["speed"]) >= 3:
            top = max(ex["speed"]) or 1
            plot_curve([s / top for s in ex["speed"]], out_dir / f"motion_{i:02d}.png",
                       f"{p['direction']} · {p['ease']} · {p['duration_s']} s")
            p["plot"] = f"motion_{i:02d}.png"


def to_markdown(results: list[dict]) -> str:
    L = ["# Chuyển động đo từ video gốc (theo dõi vật thể từng khung hình)", "",
         "Đo trực tiếp từ video quay game gốc: thời lượng, kiểu ease (tên theo DOTween), độ vượt, gia tốc rơi. Dùng cho chuyển động",
         "do CODE điều khiển (tween, AddForce, velocity gán bằng code): giá trị gốc đã mất khi build IL2CPP nên đây là bằng chứng",
         "duy nhất. Chuyển động do physics (Rigidbody2D) thì giữ đúng physics.md, rồi so gia tốc ở đây để kiểm tra.",
         "Độ tin: thời lượng, quãng, tốc độ đỉnh đáng tin hơn tên ease. Ease chỉ chắc khi đồng thuận ≥ 50% và rmse < 0.08;",
         "thấp hơn thì đường bay có thể là đường cong (DOJump/DOPath) hoặc vệt chỉ bắt được một phần: hỏi bằng request_ingredient",
         "(remeasure) thay vì đoán. Tầm 'xa' (≥ 35% chiều rộng) thường là tween do code; 'gần' phần lớn là physics lắc/lún.", ""]
    for r in results:
        m = r["meta"]
        L += [f"## {r['video']} ({m['width']}x{m['height']}, {m['fps']} fps, {m['frames']} khung hình)"
              + (f" · {r['px_per_unit']} px/unit" if r.get("px_per_unit") else ""), "",
              "| Hướng | Tầm | Ease (đồng thuận) | Số lần | Thời lượng (s) | Quãng (px) | Tốc độ đỉnh (px/s) | Vượt % | Gia tốc | rmse | Ví dụ (giây) |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for p in r["patterns"][:30]:
            acc = f"{p['accel']} {p['accel_unit']}" if p.get("accel") is not None else ""
            L.append(f"| {p['direction']} | {p.get('reach', '')} | {p['ease']} ({int(p.get('ease_agree', 1) * 100)}%) | {p['count']} | {p['duration_s']} ({p['duration_range'][0]}–{p['duration_range'][1]}) "
                     f"| {p['distance_px']} | {p['peak_speed_px_s']} | {p['overshoot_pct']} | {acc} | {p['rmse']} | "
                     f"{', '.join(str(t) for t in p['times'][:4])} |")
        L.append("")
    return "\n".join(L)


def process_videos(ws: Path, log=print) -> list[dict]:
    """motion.json per uploaded video (videos/<dir>/motion/), plus ws/motion.md for the build team."""
    ws = Path(ws)
    results = []
    for up in sorted((ws / "videos" / "_uploads").glob("*")) if (ws / "videos" / "_uploads").is_dir() else []:
        vdir = ws / "videos" / up.stem
        if vdir.is_dir():
            results.append(analyse(up, vdir / "motion", ws, log=log))
    if results:
        (ws / "motion.md").write_text(to_markdown(results), encoding="utf-8")
    return results


def compare(orig: dict, build: dict) -> list[dict]:
    """Each original motion pattern vs the closest rebuild pattern (same direction): duration, ease, accel deltas."""
    rows = []
    for p in orig.get("patterns", [])[:20]:
        cands = [q for q in build.get("patterns", []) if q["direction"] == p["direction"]]
        if not cands:
            rows.append({"pattern": f"{p['direction']} {p['ease']} {p['duration_s']}s", "status": "missing"})
            continue
        q = min(cands, key=lambda q: abs(math.log(q["duration_s"] / p["duration_s"])) + (0 if q["ease"] == p["ease"] else 0.3))
        dd = round((q["duration_s"] - p["duration_s"]) / p["duration_s"] * 100)
        ok = abs(dd) <= 15 and q["ease"] == p["ease"]
        rows.append({"pattern": f"{p['direction']} {p['ease']} {p['duration_s']}s", "status": "ok" if ok else "off",
                     "build": f"{q['ease']} {q['duration_s']}s", "duration_diff_pct": dd,
                     "accel": [p.get("accel"), q.get("accel")]})
    return rows
