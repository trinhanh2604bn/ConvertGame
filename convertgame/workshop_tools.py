"""Asset Workshop (Xưởng asset) image helpers for AI agents: texture kits and the checks on a redrawn texture.

The pixel half of the SmashFest Assets MCP tools (lo-gom scripts/asset-mcp.mjs: get_texture_kit, check_texture),
which call this module's command line; the material/theme tools run lo-gom's own look.js there.

    python -m convertgame.workshop_tools kit   --workshop W [--layerpack L] --texture T [--wish …] --out DIR
    python -m convertgame.workshop_tools check --workshop W [--layerpack L] --texture T --image P [--save F]
                                               [--whole-image] [--new-alpha]

Prints one JSON object. Read-only over a workshop pack (``convertgame workshop-pack`` output: index.json, tex/, uv/)
and, when given, the layer pack it was built from (original PNGs, model views). Nothing here writes the game: the
human drops the checked image into the workshop, which checks it again before "Áp vào game".
Mirrors lo-gom src/reskin-studio/tex-edit.js (imagePrompt, kitZip, takeImage): keep them in step.
"""

from __future__ import annotations

import difflib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

CHANGED = 6  # per-channel difference that counts as "changed" (webp noise stays below)


class Workshop:
    """A workshop pack (+ optional layer pack) opened for reading."""

    def __init__(self, workshop: Path, layerpack: Path | None = None):
        self.root = Path(workshop)
        if not (self.root / "index.json").is_file():
            raise FileNotFoundError(f"{self.root}: không có index.json (tạo bằng `convertgame workshop-pack`)")
        self.index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        if self.index.get("kind") != "smashfest-workshop-pack":
            raise ValueError(f"{self.root}: không phải workshop pack")
        lp = Path(layerpack) if layerpack else None
        if lp and (lp / "layerpack").is_dir():
            lp = lp / "layerpack"
        self.layerpack = lp if lp and lp.is_dir() else None

    # ----- lookup ---------------------------------------------------------------------------------------
    def _guess(self, name: str, pool) -> str:
        close = difflib.get_close_matches(name, list(pool), n=6, cutoff=0.4)
        return f" Gần giống: {', '.join(close)}." if close else ""

    def texture_id(self, key: str) -> str:
        tex = self.index.get("textures") or {}
        if key in tex:
            return key
        hits = [tid for tid, t in tex.items() if t.get("name", "").lower() in (key.lower(), key.lower() + ".png")
                or (t.get("guid") or "").startswith(key.lower())]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise KeyError(f"'{key}' khớp nhiều texture: {', '.join(hits)}: dùng id")
        names = {t.get("name", ""): tid for tid, t in tex.items()}
        raise KeyError(f"Không có texture '{key}'.{self._guess(key, names)}")

    # ----- pixels ---------------------------------------------------------------------------------------
    def original(self, tid: str) -> np.ndarray:
        """The texture's pixels (RGBA): the original PNG from the layer pack, else the workshop's webp copy."""
        t = self.index["textures"][tid]
        w, h = t["size"]
        src = None
        if self.layerpack:
            root = self.layerpack.resolve()
            for c in t.get("copies") or []:
                p = (self.layerpack / c).resolve()
                if p.is_relative_to(root) and p.is_file():
                    src = p
                    break
        src = src or self.root / t["file"]
        with Image.open(src) as im:
            im = im.convert("RGBA")
            if im.size != (w, h):
                im = im.resize((w, h), Image.LANCZOS)
            return np.asarray(im).copy()

    def uv(self, tid: str):
        """(mask bool HxW: texel painted on a model, wire uint8 HxW: UV edges) or None (matcap, extra images)."""
        t = self.index["textures"][tid]
        if not t.get("uv") or not (self.root / t["uv"]).is_file():
            return None
        w, h = t["size"]
        with Image.open(self.root / t["uv"]) as im:
            a = np.asarray(im.convert("RGB").resize((w, h), Image.NEAREST))
        return a[..., 0] >= 128, a[..., 1]

    def views(self, tid: str, limit: int = 4) -> list[Path]:
        """Unlit renders (albedo) of the first object that wears the texture, from the layer pack."""
        if not self.layerpack:
            return []
        for c in self.index["textures"][tid].get("copies") or []:
            parts = Path(c).parts
            if len(parts) > 1 and parts[0] == "objects":
                d = self.layerpack / "objects" / parts[1] / "reskin" / "views"
                if d.is_dir():
                    return sorted(d.glob("*_albedo.png"))[:limit]
        return []


# ---------------------------------------------------------------------------------------------- textures
def image_prompt(ws: Workshop, tid: str, wish: str, views: int = 4, uv: bool = True) -> str:
    t = ws.index["textures"][tid]
    w, h = t["size"]
    shape = "square" if w == h else f"{w}:{h}"
    head = [f"Image 1 is a game texture (a UV atlas), {w}x{h} px. Image 2 is its UV mask: white = the parts painted "
            "on the 3D model, black = unused.",
            "Image 3 is the same texture with the UV edges drawn in magenta."
            + (f" The other images show the model from {views} sides, without lighting." if views else "")] if uv \
        else [f"Image 1 is a game texture ({w}x{h} px) used as a whole (no UV layout: a matcap or an extra image)."]
    return "\n".join([
        *head,
        f"Repaint image 1 in this style: {wish or '(keep the style, only refresh the colours)'}.",
        "Rules:",
        *(["- Keep the exact layout: every UV island stays in the same place, shape and size, so it still wraps the "
           "3D model correctly."] if uv else []),
        f"- Output a {shape} image with the same framing as image 1, no border, no text, no watermark, no magenta lines.",
        "- Flat colour only: no lighting, shadows, highlights or reflections painted in (the game adds them).",
        *(["- Only the areas inside the UV islands matter; the empty areas may stay as they are."] if uv else []),
        "Return only the new texture image.",
        "",
        f'(Vietnamese: Vẽ lại ảnh 1 theo phong cách "{wish or "giữ phong cách"}", giữ nguyên bố cục và tỉ lệ, không vẽ '
        + ("bóng/ánh sáng, chỉ đổi vùng trắng của ảnh 2.)" if uv else "bóng/ánh sáng.)"),
    ])


def _wire(base: np.ndarray, wire: np.ndarray) -> np.ndarray:
    out = base.astype(np.float32).copy()
    a = (wire.astype(np.float32) / 255)[..., None]
    magenta = np.array([255, 0, 255], np.float32)
    out[..., :3] = out[..., :3] * (1 - a) + magenta * a
    out[..., 3] = np.where(a[..., 0] > 0, 255, out[..., 3])
    return out.round().astype(np.uint8)


def texture_kit(ws: Workshop, texture: str, wish: str, out_dir: Path) -> dict:
    """The kit the workshop zips for ChatGPT Images, as files: texture, UV mask, texture + UV wire, model views,
    prompt. A data texture (mask/normal) is refused like in the workshop."""
    tid = ws.texture_id(texture)
    t = ws.index["textures"][tid]
    if t.get("data"):
        raise ValueError(f"{t.get('name')} là ảnh dữ liệu (mặt nạ/normal), không phải ảnh màu: không vẽ lại.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = ws.original(tid)
    files = []

    def save(name, arr_or_path):
        p = out_dir / name
        if isinstance(arr_or_path, Path):
            p.write_bytes(arr_or_path.read_bytes())
        else:
            Image.fromarray(arr_or_path).save(p, "PNG")
        files.append(str(p))
    save("1-texture.png", base)
    uv = ws.uv(tid)
    if uv:
        mask, wire = uv
        m = np.where(mask, 255, 0).astype(np.uint8)
        save("2-vung-uv.png", np.dstack([m, m, m, np.full_like(m, 255)]))
        save("3-luoi-uv.png", _wire(base, wire))
    views = ws.views(tid) if uv else []
    for i, v in enumerate(views):
        save(f"{4 + i}-{v.stem}.png", v)
    prompt = image_prompt(ws, tid, wish, len(views), uv=bool(uv))
    (out_dir / "loi-nhan.txt").write_text(prompt, encoding="utf-8")
    files.append(str(out_dir / "loi-nhan.txt"))
    w, h = t["size"]
    return {"texture": tid, "name": t.get("name"), "size": [w, h], "files": files, "prompt": prompt,
            "uv": bool(uv), "materials": t.get("materials") or [],
            "next": "Vẽ lại bằng ChatGPT Images (đính kèm ảnh theo số thứ tự, dán loi-nhan.txt), rồi gọi check_texture "
                    "với ảnh kết quả; ảnh đạt thì thả vào ô \"Thả ảnh vào đây\" của texture này trong Xưởng."}


def _edges(rgba: np.ndarray, size: int = 128) -> np.ndarray:
    g = np.asarray(Image.fromarray(rgba).convert("RGB").resize((size, size), Image.BILINEAR), np.float32)
    lum = 0.3 * g[..., 0] + 0.59 * g[..., 1] + 0.11 * g[..., 2]
    e = np.zeros_like(lum)
    e[1:-1, 1:-1] = np.abs(lum[1:-1, 2:] - lum[1:-1, :-2]) + np.abs(lum[2:, 1:-1] - lum[:-2, 1:-1])
    return e


def _corr(a: np.ndarray, b: np.ndarray, keep: np.ndarray | None) -> float:
    if keep is not None:
        a, b = a[keep], b[keep]
    if not a.size:
        return 1.0
    a, b = a - a.mean(), b - b.mean()
    va, vb = float((a * a).sum()), float((b * b).sum())
    return float((a * b).sum() / np.sqrt(va * vb)) if va and vb else 0.0


def check_texture(ws: Workshop, texture: str, image: Path, only_uv: bool = True, keep_alpha: bool = True,
                  save: Path | None = None) -> dict:
    """tex-edit.js takeImage: fit a candidate image to the texture and report what the workshop will say.
    save: write the fitted PNG (original size, outside the UV area and alpha from the original as asked)."""
    tid = ws.texture_id(texture)
    t = ws.index["textures"][tid]
    w, h = t["size"]
    rows = []

    def add(status, text):
        rows.append({"status": status, "text": text})
    done = {"texture": tid, "name": t.get("name"), "size": [w, h], "rows": rows, "saved": None}
    if t.get("data"):
        add("fail", "Đây là ảnh dữ liệu (mặt nạ/normal), không phải ảnh màu: không vẽ lại.")
        return dict(done, ok=False)
    with Image.open(image) as im:
        bw, bh = im.size
        if abs((bw / bh) / (w / h) - 1) > 0.02:
            add("fail", f"Ảnh mới {bw}×{bh} khác tỉ lệ ảnh gốc {w}×{h}: các mảng UV sẽ lệch. Nhờ AI trả ảnh đúng tỉ lệ "
                        f"{'vuông' if w == h else f'{w}:{h}'}.")
            return dict(done, ok=False)
        new = np.asarray(im.convert("RGBA").resize((w, h), Image.LANCZOS) if (bw, bh) != (w, h)
                         else im.convert("RGBA")).copy()
    add("pass" if (bw, bh) == (w, h) else "warn", f"Đúng kích thước {w}×{h} px" if (bw, bh) == (w, h)
        else f"Đã co giãn {bw}×{bh} → {w}×{h} px (giữ đúng cỡ gốc để game và Unity nhận)")
    base, uv = ws.original(tid), ws.uv(tid)
    inside = uv[0] if uv else np.ones((h, w), bool)
    a, b = base.astype(np.int16), new.astype(np.int16)
    diff = np.abs(a[..., :3] - b[..., :3]).sum(axis=2) > CHANGED * 3
    use = inside | (not only_uv)
    out = np.where(use[..., None], new, base)
    if keep_alpha:
        out[..., 3] = base[..., 3]
    outside_n = int((~inside).sum())
    outside = int((diff & ~inside).sum())
    if not uv:
        add("warn", "Ảnh này không có lưới UV (ảnh ánh kim hoặc ảnh phụ): cả ảnh được thay.")
    elif only_uv:
        add("pass", "Phần ngoài vùng UV giữ nguyên ảnh gốc")
    else:
        frac = outside / max(outside_n, 1)
        add("warn" if frac > 0.02 else "pass",
            f"{round(frac * 100)}% phần ngoài vùng UV bị đổi (không ai nhìn thấy, nhưng ảnh nặng hơn khi nén)"
            if frac > 0.02 else "Phần ngoài vùng UV gần như không đổi")
    alpha_diff = float((np.abs(out[..., 3].astype(np.int16) - a[..., 3]) > CHANGED).mean())
    if keep_alpha:
        add("pass", "Giữ độ trong suốt (alpha) gốc")
    else:
        add("warn" if alpha_diff > 0.01 else "pass", "Độ trong suốt đổi: viền cắt/xuyên thấu của vật có thể khác"
            if alpha_diff > 0.01 else "Độ trong suốt không đổi")
    changed = int((diff & use).sum())
    if not changed:
        add("warn", "Ảnh mới giống hệt ảnh gốc trong vùng UV")
    keep = None
    if uv:
        ys = (np.arange(128) * h // 128)[:, None]
        xs = (np.arange(128) * w // 128)[None, :]
        keep = inside[ys, xs]
    r = max(0.0, _corr(_edges(base), _edges(new), keep))
    add("warn" if r < 0.25 else "pass", f"Hình mới có vẻ lệch so với lưới UV (độ khớp {round(r * 100)}%): xoay mô hình "
        "3D xem có bị vỡ hình không" if r < 0.25 else f"Bố cục khớp lưới UV (độ khớp {round(r * 100)}%)")
    mats = t.get("materials") or []
    if len(mats) > 1:
        add("warn", f"Ảnh dùng chung cho {len(mats)} chất liệu ({', '.join(mats[:5])}{'…' if len(mats) > 5 else ''}): "
                    "tất cả cùng đổi")
    if save:
        save = Path(save)
        save.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(out.astype(np.uint8), "RGBA").save(save, "PNG")
        done["saved"] = str(save)
    done.update(ok=not any(x["status"] == "fail" for x in rows), changed_pixels=changed,
                uv_match=round(r, 3))
    return done


# ---------------------------------------------------------------------------------------------- text
ICON = {"pass": "✅", "warn": "⚠️", "fail": "❌"}


def rows_text(rows: list[dict]) -> str:
    return "\n".join(f"{ICON.get(r['status'], '•')} {r['text']}" for r in rows)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m convertgame.workshop_tools", description=__doc__.split(chr(10))[0])
    ap.add_argument("cmd", choices=["kit", "check"])
    ap.add_argument("--workshop", required=True, help="workshop pack folder (index.json, tex/, uv/)")
    ap.add_argument("--layerpack", help="layer pack folder: original PNGs and model views (optional)")
    ap.add_argument("--texture", required=True, help="texture id, file name or GUID prefix")
    ap.add_argument("--wish", default="", help="kit: the new style in words")
    ap.add_argument("--out", help="kit: folder for the files")
    ap.add_argument("--image", help="check: the new image")
    ap.add_argument("--save", help="check: write the fitted PNG here")
    ap.add_argument("--whole-image", action="store_true", help="check: take the image outside the UV area too")
    ap.add_argument("--new-alpha", action="store_true", help="check: take the new image's transparency")
    args = ap.parse_args(argv)
    try:
        ws = Workshop(Path(args.workshop), Path(args.layerpack) if args.layerpack else None)
        if args.cmd == "kit":
            if not args.out:
                raise ValueError("kit cần --out")
            res = texture_kit(ws, args.texture, args.wish, Path(args.out))
        else:
            if not args.image or not Path(args.image).is_file():
                raise ValueError(f"không thấy ảnh {args.image}")
            res = check_texture(ws, args.texture, Path(args.image), not args.whole_image, not args.new_alpha,
                                Path(args.save) if args.save else None)
            res["checks"] = rows_text(res["rows"])
    except (KeyError, ValueError, OSError) as e:
        res = {"error": str(e.args[0] if isinstance(e, KeyError) else e)}
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False))
    return 1 if "error" in res else 0


if __name__ == "__main__":
    sys.exit(main())
