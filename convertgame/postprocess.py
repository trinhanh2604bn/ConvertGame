"""After extraction: OGG copies of audio, GIF previews of sprite frame sequences."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from .audio import ffmpeg_exe, to_ogg
from .manifest import Asset, Manifest

SEQ = re.compile(r"^(?P<base>.*?)[_\- ]?(?P<num>\d{1,4})$")


def audio_to_ogg(manifest: Manifest, log=print) -> int:
    if not ffmpeg_exe():
        log("      ffmpeg not found: audio stays WAV only")
        return 0
    n = 0
    for a in manifest.assets:
        if a.type != "audio" or not a.path or not a.path.lower().endswith(".wav"):
            continue
        src = manifest.output / a.path
        dest = manifest.output / "audio_ogg" / Path(a.path).with_suffix(".ogg")
        if to_ogg(src, dest):
            a.meta["ogg"] = manifest.rel(dest)
            a.meta["ogg_size"] = dest.stat().st_size
            n += 1
    log(f"      {n} audio file(s) → OGG")
    return n


def clean_halo(path: Path, core_alpha: int = 60, grow: int = 9, pad: int = 4) -> dict:
    """Remove the faint glow/halo AI image generators leave around a cut-out, then trim to content.

    Keeps everything inside the object's outline (including legit see-through interiors such as a
    soap bubble's centre): core = alpha > core_alpha, grown by `grow` px, holes filled; pixels outside
    become fully transparent. The untouched file is kept in raw/ next to it.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    im = Image.open(path).convert("RGBA")
    a = im.getchannel("A")
    core = a.point(lambda v: 255 if v > core_alpha else 0)
    if not core.getbbox():
        return {"changed": False}
    size = grow * 2 + 1
    grown = core.filter(ImageFilter.MaxFilter(size if size % 2 else size + 1))
    # fill holes: flood the background from a 1px border, everything not reached is "inside"
    w, h = grown.size
    canvas = Image.new("L", (w + 2, h + 2), 0)
    canvas.paste(grown, (1, 1))
    ImageDraw.floodfill(canvas, (0, 0), 128)
    inside = canvas.crop((1, 1, w + 1, h + 1)).point(lambda v: 0 if v == 128 else 255)
    new_a = ImageChops.multiply(a, inside)
    removed = sum(ImageChops.subtract(a, new_a).point(lambda v: 1 if v else 0).histogram()[1:])
    box = new_a.getbbox()
    raw = path.parent / "raw" / path.name
    raw.parent.mkdir(exist_ok=True)
    if not raw.exists():
        im.save(raw)
    im.putalpha(new_a)
    if box:
        box = (max(0, box[0] - pad), max(0, box[1] - pad), min(w, box[2] + pad), min(h, box[3] + pad))
        im = im.crop(box)
    im.save(path)
    return {"changed": True, "halo_pixels_removed": removed, "size": im.size}


def save_gif(frames, dest: Path, fps: float) -> bool:
    """frames: list of RGBA PIL images (different sizes allowed; centred on a common canvas)."""
    from PIL import Image

    frames = [f.convert("RGBA") for f in frames if f is not None and f.width and f.height]
    if len(frames) < 2:
        return False
    w = max(f.width for f in frames)
    h = max(f.height for f in frames)
    scale = min(1.0, 256 / max(w, h))  # previews only; originals stay in Sprites/
    canvas = []
    for f in frames:
        c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        c.paste(f, ((w - f.width) // 2, (h - f.height) // 2))
        if scale < 1:
            c = c.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        canvas.append(c)
    dest.parent.mkdir(parents=True, exist_ok=True)
    duration = int(1000 / max(1.0, min(fps, 60.0)))
    canvas[0].save(dest, save_all=True, append_images=canvas[1:], duration=duration, loop=0,
                   disposal=2, optimize=False)
    return True


def sprite_sequences(manifest: Manifest, fps: float = 12, log=print) -> int:
    """Group sprites named like walk_01, walk_02… into an animated GIF preview."""
    from PIL import Image

    groups: dict[str, list[tuple[int, Asset]]] = defaultdict(list)
    for a in manifest.assets:
        if a.type != "sprite" or not a.path:
            continue
        m = SEQ.match(Path(a.path).stem)
        if m and m.group("base"):
            groups[m.group("base")].append((int(m.group("num")), a))
    n = 0
    for base, items in groups.items():
        nums = sorted({i for i, _ in items})
        if len(nums) < 3:
            continue
        items.sort(key=lambda t: t[0])
        seen, ordered = set(), []
        for i, a in items:
            if i not in seen:
                seen.add(i)
                ordered.append(a)
        frames = [Image.open(manifest.output / a.path) for a in ordered]
        dest = manifest.output / "previews" / f"{base}_seq.gif"
        if save_gif(frames, dest, fps):
            manifest.add(Asset("animation", manifest.rel(dest), "sprite name sequence", subtype="sprite_frames",
                               meta={"frames": [Path(a.path).name for a in ordered], "fps": fps}))
            n += 1
    log(f"      {n} sprite sequence GIF(s)")
    return n
