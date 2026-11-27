"""Local visual evidence, not an automatic claim of visual equivalence."""
from pathlib import Path
import json

from PIL import Image, ImageChops, ImageDraw, ImageStat


def asset_sheets(ws: Path, output: Path, per_page: int = 48) -> list[Path]:
    """Bounded visual inventory with stable manifest ids; no caches or Unity imports."""
    from .pack import asset_file
    assets = json.loads((ws / "manifest.json").read_text(encoding="utf-8")).get("assets", [])
    rows = []
    output.mkdir(parents=True, exist_ok=True)
    for asset in assets:
        if asset.get("type") not in {"sprite", "image"} or asset.get("origin") == "regenerated":
            continue
        source = asset_file(ws, asset)
        if source:
            rows.append((asset, source))
    pages, index = [], []
    for start in range(0, len(rows), per_page):
        subset = rows[start:start + per_page]
        sheet = Image.new("RGB", (6 * 144, ((len(subset) + 5) // 6) * 130), "#e0e0e0")
        draw = ImageDraw.Draw(sheet)
        name = f"assets_{start // per_page + 1:02d}.jpg"
        for i, (asset, source) in enumerate(subset):
            x, y = i % 6 * 144, i // 6 * 130
            try:
                with Image.open(source) as original:
                    thumb = original.convert("RGBA")
                    thumb.thumbnail((136, 96))
                sheet.paste(thumb, (x + (144 - thumb.width) // 2, y), thumb)
            except (OSError, ValueError):
                continue
            label = str(asset.get("id") or start + i)
            draw.text((x + 3, y + 97), label, fill="black")
            draw.text((x + 3, y + 111), source.stem[:21].encode("ascii", "replace").decode(), fill="black")
            index.append({"id": label, "path": asset["path"], "sheet": name, "cell": i,
                          "type": asset["type"], "origin": asset.get("origin", "original")})
        target = output / name
        sheet.save(target)
        pages.append(target)
    (output / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return pages


def compare(reference: Path, actual: Path, output: Path) -> dict:
    """Reference/current/absolute-difference sheet; preserve aspect ratio, never crop."""
    with Image.open(reference) as image:
        ref = image.convert("RGB")
    with Image.open(actual) as image:
        shot = image.convert("RGB")
    aspect_error = abs((shot.width / shot.height) / (ref.width / ref.height) - 1)
    width = min(ref.width, 480)
    height = max(1, round(ref.height * width / ref.width))
    ref = ref.resize((width, height), Image.Resampling.LANCZOS)
    # Letterbox on aspect mismatch: stretching could conceal incorrect camera/layout.
    scale = min(width / shot.width, height / shot.height)
    fitted = shot.resize((max(1, round(shot.width * scale)), max(1, round(shot.height * scale))), Image.Resampling.LANCZOS)
    current = Image.new("RGB", ref.size, "#ff00ff")
    current.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2))
    delta = ImageChops.difference(ref, current)
    regions = {}
    for name, top, bottom in (("top", 0, .3), ("board", .3, .85), ("bottom", .85, 1)):
        crop = delta.crop((0, int(height * top), width, max(int(height * top) + 1, int(height * bottom))))
        regions[name] = round(sum(ImageStat.Stat(crop).mean) / 3 / 255, 4)
    sheet = Image.new("RGB", (width * 3, height + 26), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (label, image) in enumerate((("ORIGINAL", ref), ("CURRENT", current), ("ABS DIFF (diagnostic)", delta))):
        draw.text((i * width + 4, 7), label, fill="black")
        sheet.paste(image, (i * width, 26))
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output)
    return {"comparison": output.name, "aspect_error": round(aspect_error, 4),
            "region_mean_error": regions, "status": "requires_visual_review",
            "note": "Same screen/state/level required; pixel differences are diagnostic, not an approval score."}
