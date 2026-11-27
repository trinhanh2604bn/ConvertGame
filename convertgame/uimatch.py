"""UI fidelity by element: where each original sprite sits on a reference screen, and how far the rebuild is off.

- locate(screen, sprites): multi-scale masked template matching (OpenCV TM_CCOEFF_NORMED on gray with the sprite's alpha as
  mask, confirmed by colour difference) → boxes of the original sprites on a reference screen (normalised 0..1).
  The share of a screen covered by located sprites also tells whether the gameplay video shows the same game version
  as the APK (a newer version with new art matches almost nothing).
- compare(shot, ref, elements): the screenshot is resized to the reference size, a structural score and a diff
  heat map are computed, and every located element is searched again near its expected place in the shot:
  offset in px and % of the screen, scale ratio, missing elements. A composite image (original | rebuild | diff)
  is written for the reviewer and the UI.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

MATCH = 0.66  # masked zero-mean correlation (gray) for "this sprite is here"
COLOR_DIFF = 32  # mean BGR difference inside the sprite mask at the hit
WORK = 360  # px width used for locating
MIN_PX = 18  # smallest template side tried
TOL_PX = 12  # element offset (px of a 1080-wide screen) still counted as "in place"
TOL_SCALE = 0.12  # size ratio tolerance (locating runs at 360 px, so finer is noise)


def _load_rgba(path: Path) -> np.ndarray | None:
    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    return img


def _trim(rgba: np.ndarray) -> np.ndarray:
    a = rgba[:, :, 3]
    ys, xs = np.where(a > 24)
    if len(xs) == 0:
        return rgba
    return rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _match(screen: np.ndarray, sprite: np.ndarray, scales) -> tuple[float, tuple[int, int, int, int]] | None:
    """Best place of `sprite` (BGRA) in `screen` (BGR) over `scales`. Masked zero-mean correlation on gray (shape),
    then a colour check on the hit (masked plain correlation scores ~0.99 on almost any flat area)."""
    best = None
    sh, sw = screen.shape[:2]
    gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
    for s in scales:
        w, h = int(sprite.shape[1] * s), int(sprite.shape[0] * s)
        if w < MIN_PX or h < MIN_PX or w >= sw or h >= sh:  # tiny templates match noise anywhere
            continue
        t = cv2.resize(sprite, (w, h), interpolation=cv2.INTER_AREA)
        mask = (t[:, :, 3] > 128).astype(np.uint8) * 255
        if mask.mean() < 25:
            continue
        tg = cv2.cvtColor(t[:, :, :3], cv2.COLOR_BGR2GRAY)
        if tg[mask > 0].std() < 6:  # flat sprite: shape correlation is meaningless
            continue
        res = cv2.matchTemplate(gray, tg, cv2.TM_CCOEFF_NORMED, mask=mask)
        res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
        res[(res > 1.0001) | (res < -1.0001)] = 0.0  # flat windows give FLT_MAX garbage
        _, mx, _, loc = cv2.minMaxLoc(res)
        if best is None or mx > best[0]:
            best = (mx, (loc[0], loc[1], w, h))
    if not best or best[0] < MATCH:
        return None
    x, y, w, h = best[1]
    t = cv2.resize(sprite, (w, h), interpolation=cv2.INTER_AREA)
    m = t[:, :, 3] > 128
    diff = np.abs(screen[y:y + h, x:x + w].astype(np.int16) - t[:, :, :3].astype(np.int16))[m].mean()
    if diff > COLOR_DIFF:
        return None
    return round(float(best[0]), 3), (x, y, w, h)


def candidate_sprites(ws: Path, limit: int = 160) -> list[Path]:
    """UI-ish sprites from the extraction: mid-sized, opaque enough, AI-suggested ones first."""
    man = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    refs = (json.loads((ws / "ui_reference.json").read_text(encoding="utf-8")) if (ws / "ui_reference.json").exists()
            else {"screens": []})
    wanted = {a for r in refs["screens"] for a in r.get("assets", [])}
    out, seen = [], set()
    for a in man.get("assets", []):
        if a.get("type") != "sprite" or a.get("origin") == "regenerated" or not a.get("path", "").endswith(".png"):
            continue
        meta = a.get("meta") or {}
        w, h = meta.get("w") or 0, meta.get("h") or 0
        stem = Path(a["path"]).stem
        if stem in seen or not (24 <= w <= 1400 and 24 <= h <= 1400):
            continue
        seen.add(stem)
        out.append((0 if stem in wanted else 1, -(w * h), ws / "output" / a["path"]))
    out.sort()
    return [p for _, _, p in out[:limit]]


def locate(screen_path: Path, sprites: list[Path], ref_width: int = 1080) -> list[dict]:
    """Original sprites found on a reference screen, with normalised boxes. The sprite scale on screen is unknown
    (canvas scaler, pixels per unit), so several scales around screen_width / ref_width are tried."""
    screen = cv2.imread(str(screen_path), cv2.IMREAD_COLOR)
    if screen is None:
        return []
    k = WORK / max(screen.shape[1], 1)  # small working size: fast, enough for UI-sized sprites
    screen = cv2.resize(screen, (WORK, int(screen.shape[0] * k)), interpolation=cv2.INTER_AREA)
    base = WORK / ref_width
    scales = [base * f for f in (0.3, 0.38, 0.47, 0.58, 0.72, 0.9, 1.1, 1.35, 1.7)]  # sprites are often drawn well below native size
    H, W = screen.shape[:2]
    found = []
    for sp in sprites:
        rgba = _load_rgba(sp)
        if rgba is None:
            continue
        rgba = _trim(rgba)
        hit = _match(screen, rgba, scales)
        if hit:
            score, (x, y, w, h) = hit
            found.append({"sprite": sp.stem, "score": score,
                          "box": [round(x / W, 4), round(y / H, 4), round((x + w) / W, 4), round((y + h) / H, 4)],
                          "file": str(sp)})
    # one element per area: keep the best score when two sprites claim the same place
    found.sort(key=lambda e: -e["score"])
    kept = []
    for e in found:
        if all(_iou(e["box"], k2["box"]) < 0.5 for k2 in kept):
            kept.append(e)
    return kept


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def coverage(elements: list[dict]) -> float:
    """Share of the screen area explained by located original sprites (0..1, overlaps counted once on a grid)."""
    grid = np.zeros((100, 100), bool)
    for e in elements:
        x0, y0, x1, y1 = (int(round(v * 100)) for v in e["box"])
        grid[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)] = True
    return round(float(grid.mean()), 3)


def ssim(a: np.ndarray, b: np.ndarray) -> float:
    a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float64)
    b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu_a, mu_b = cv2.GaussianBlur(a, (11, 11), 1.5), cv2.GaussianBlur(b, (11, 11), 1.5)
    va = cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu_a ** 2
    vb = cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu_b ** 2
    cov = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu_a * mu_b
    m = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))
    return round(float(m.mean()), 4)


def compare(shot_path: Path, ref_path: Path, elements: list[dict], out_png: Path | None = None) -> dict:
    """Element-by-element comparison of a rebuild screenshot with a reference screen."""
    ref = cv2.imread(str(ref_path), cv2.IMREAD_COLOR)
    shot = cv2.imread(str(shot_path), cv2.IMREAD_COLOR)
    if ref is None or shot is None:
        return {"error": "cannot read images"}
    W = 540
    ref = cv2.resize(ref, (W, int(ref.shape[0] * W / ref.shape[1])), interpolation=cv2.INTER_AREA)
    aspect_ref, aspect_shot = ref.shape[1] / ref.shape[0], shot.shape[1] / shot.shape[0]
    shot = cv2.resize(shot, (ref.shape[1], ref.shape[0]), interpolation=cv2.INTER_AREA)
    H = ref.shape[0]
    score = ssim(ref, shot)
    rows = []
    for e in elements:
        rgba = _load_rgba(Path(e["file"]))
        if rgba is None:
            continue
        rgba = _trim(rgba)
        x0, y0, x1, y1 = e["box"]
        ew, eh = (x1 - x0) * W, (y1 - y0) * H
        pad_x, pad_y = int(max(ew, 40) * 1.5), int(max(eh, 40) * 1.5)
        rx0, ry0 = max(0, int(x0 * W) - pad_x), max(0, int(y0 * H) - pad_y)
        rx1, ry1 = min(W, int(x1 * W) + pad_x), min(H, int(y1 * H) + pad_y)
        region = shot[ry0:ry1, rx0:rx1]
        base = ew / max(rgba.shape[1], 1)
        hit = _match(region, rgba, [base * f for f in (0.8, 0.87, 0.93, 1.0, 1.07, 1.15, 1.25)])
        if not hit:
            hit_any = _match(shot, rgba, [base * f for f in (0.8, 1.0, 1.25)])
            if hit_any:
                _, (x, y, w, h) = hit_any
                rows.append({"sprite": e["sprite"], "status": "moved", "dx_px": round((x - x0 * W) * 1080 / W),
                             "dy_px": round((y - y0 * H) * 1080 / W), "scale": round(w / ew, 2) if ew else None})
            else:
                rows.append({"sprite": e["sprite"], "status": "missing"})
            continue
        _, (x, y, w, h) = hit
        x += rx0
        y += ry0
        dx, dy = (x - x0 * W) * 1080 / W, (y - y0 * H) * 1080 / W  # in px of a 1080-wide screen
        sc = w / ew if ew else 1.0
        ok = abs(dx) <= TOL_PX and abs(dy) <= TOL_PX and abs(sc - 1) <= TOL_SCALE
        rows.append({"sprite": e["sprite"], "status": "ok" if ok else "off", "dx_px": round(dx), "dy_px": round(dy),
                     "scale": round(sc, 2)})
    n = len(rows)
    ok_n = sum(r["status"] == "ok" for r in rows)
    elem_score = ok_n / n if n else None
    total = round(100 * (0.5 * max(score, 0) + 0.5 * (elem_score if elem_score is not None else max(score, 0))))
    out = {"ssim": score, "elements": rows, "elements_ok": ok_n, "elements_total": n, "score": total,
           "aspect_ref": round(aspect_ref, 3), "aspect_shot": round(aspect_shot, 3)}
    if out_png:
        diff = cv2.absdiff(ref, shot)
        heat = cv2.applyColorMap(cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY), cv2.COLORMAP_JET)
        heat = cv2.addWeighted(ref, 0.35, heat, 0.65, 0)
        for e, r in zip(elements, rows):
            x0, y0, x1, y1 = e["box"]
            color = (60, 200, 60) if r["status"] == "ok" else (40, 160, 255) if r["status"] in ("off", "moved") else (60, 60, 230)
            cv2.rectangle(heat, (int(x0 * W), int(y0 * H)), (int(x1 * W), int(y1 * H)), color, 2)
        gap = np.full((H, 8, 3), 255, np.uint8)
        comp = np.hstack([ref, gap, shot, gap, heat])
        bar = np.full((34, comp.shape[1], 3), 255, np.uint8)
        for i, label in enumerate(("GOC", "BAN LAM LAI", f"KHAC NHAU  ssim {score:.2f}  phan tu {ok_n}/{n}")):
            cv2.putText(bar, label, (8 + i * (W + 8), 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (60, 40, 80), 2)
        cv2.imwrite(str(out_png), np.vstack([bar, comp]))
        out["image"] = out_png.name
    if abs(aspect_ref - aspect_shot) > 0.02:
        out["warning"] = (f"Tỉ lệ khung hình khác nhau (gốc {aspect_ref:.3f}, bản làm lại {aspect_shot:.3f}): chụp lại đúng tỉ lệ "
                          "màn hình gốc trước khi so bố cục.")
    return out


def text(cmp: dict, limit: int = 14) -> str:
    """Human/agent-readable deltas: 'Btn_Settings lệch +14 px phải, +3 px xuống, to hơn 6 %'."""
    if cmp.get("error"):
        return cmp["error"]
    rows = [f"Giống gốc {cmp['score']}% (SSIM {cmp['ssim']}, phần tử đúng chỗ {cmp['elements_ok']}/{cmp['elements_total']})"]
    if cmp.get("warning"):
        rows.append("⚠️ " + cmp["warning"])
    for r in [x for x in cmp["elements"] if x["status"] != "ok"][:limit]:
        if r["status"] == "missing":
            rows.append(f"- `{r['sprite']}`: KHÔNG thấy trên màn hình bản làm lại")
            continue
        parts = []
        if r.get("dx_px"):
            parts.append(f"{r['dx_px']:+d} px {'phải' if r['dx_px'] > 0 else 'trái'}")
        if r.get("dy_px"):
            parts.append(f"{r['dy_px']:+d} px {'xuống' if r['dy_px'] > 0 else 'lên'}")
        if r.get("scale") and abs(r["scale"] - 1) > TOL_SCALE:
            parts.append(f"{'to' if r['scale'] > 1 else 'nhỏ'} hơn {abs(r['scale'] - 1) * 100:.0f}%")
        rows.append(f"- `{r['sprite']}`: lệch " + ", ".join(parts) + (" (ở chỗ khác hẳn)" if r["status"] == "moved" else ""))
    return "\n".join(rows)


def build_layouts(ws: Path, log=print) -> dict:
    """Locate original sprites on every reference screen; store elements + coverage in ui_reference.json."""
    ws = Path(ws)
    f = ws / "ui_reference.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    sprites = candidate_sprites(ws)
    for r in data.get("screens", []):
        img = ws / "videos" / r["video_dir"] / r["file"]
        els = locate(img, sprites)
        r["elements"] = [{k: e[k] for k in ("sprite", "score", "box", "file")} for e in els]
        r["asset_coverage"] = coverage(els)
        log(f"      {r['id']}: {len(els)} sprite gốc tìm thấy, phủ {r['asset_coverage'] * 100:.0f}% màn hình")
    scr = data.get("screens", [])
    covs = [r.get("asset_coverage", 0) for r in scr]
    data["version_match"] = round(sum(covs) / len(covs), 3) if covs else None
    # same version: menus/HUD reuse many original sprites; a different version (new art) locates almost nothing
    data["version_warning"] = bool(scr) and (sum(len(r.get("elements", [])) for r in scr) / len(scr) < 3
                                             and data["version_match"] < 0.05)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
