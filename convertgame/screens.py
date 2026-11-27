"""Reference screens from gameplay videos: the build team copies the UI from these images.

1. ffmpeg samples the video (2 fps, tiny grayscale thumbs) and every distinct, stable screen is found with a
   difference hash: a new segment starts when the picture changes a lot (new screen / popup), short transitions
   are dropped, segments that look alike are merged (a screen that appears several times is one screen).
2. One full-resolution frame per screen is written to videos/<dir>/screens/screen_XX.jpg + a contact sheet.
3. Optional AI pass (Gemini free keys, or Claude): name each screen, describe its layout element by element
   (position, size, colour, text) and guess which extracted sprites/textures it uses (names from the manifest).
4. build_ui_reference(ws) gathers the screens of every video into ws/ui_reference.json with global ids ref_01…

similarity(a, b) scores a game screenshot against a reference screen (0–100) for the build review.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

HASH_W, HASH_H = 16, 16  # 256-bit difference hash


def _ffmpeg() -> str:
    from .audio import ffmpeg_exe
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("Cần ffmpeg để tách màn hình từ video")
    return exe


def dhash(img: Image.Image) -> int:
    g = ImageOps.grayscale(img).resize((HASH_W + 1, HASH_H), Image.Resampling.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for y in range(HASH_H):
        row = px[y * (HASH_W + 1):(y + 1) * (HASH_W + 1)]
        for x in range(HASH_W):
            bits = (bits << 1) | (row[x] > row[x + 1])
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def similarity(a: Path | Image.Image, b: Path | Image.Image) -> float:
    """0–100: how much a screenshot looks like a reference screen (layout + colour, size independent)."""
    ia = (Image.open(a) if not isinstance(a, Image.Image) else a).convert("RGB")
    ib = (Image.open(b) if not isinstance(b, Image.Image) else b).convert("RGB")
    size = (36, 64) if ia.height >= ia.width else (64, 36)
    xa, xb = (i.resize(size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(1)) for i in (ia, ib))
    color = sum(abs(p - q) for pa, pb in zip(xa.getdata(), xb.getdata()) for p, q in zip(pa, pb)) / (size[0] * size[1] * 3)
    ga, gb = ImageOps.grayscale(xa), ImageOps.grayscale(xb)
    # structure: compare local contrast (edges) so a darker/brighter capture of the same layout still scores well
    ea, eb = (g.filter(ImageFilter.FIND_EDGES) for g in (ga, gb))
    edge = sum(abs(p - q) for p, q in zip(ea.getdata(), eb.getdata())) / (size[0] * size[1])
    hd = hamming(dhash(ia), dhash(ib)) / (HASH_W * HASH_H)
    score = 100 * (0.4 * (1 - min(color / 96, 1)) + 0.3 * (1 - min(edge / 64, 1)) + 0.3 * (1 - min(hd / 0.5, 1)))
    return round(max(0.0, score), 1)


def color_grid(img: Image.Image) -> list[int]:
    """4x8 average colours: catches what a gradient hash ignores (a popup dims the whole screen)."""
    return [c for px in img.convert("RGB").resize((4, 8), Image.Resampling.BOX).getdata() for c in px]


def grid_diff(a: list[int], b: list[int]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def _segments(hashes: list[int], fps: float, grids: list[list[int]] | None = None, cut: float = 0.24,
              grid_cut: float = 22.0, min_len: int = 2) -> list[dict]:
    """Consecutive runs of similar frames. A run shorter than min_len samples is a transition and is dropped."""
    bits = HASH_W * HASH_H
    grids = grids or [[0]] * len(hashes)
    segs: list[dict] = []
    for i, h in enumerate(hashes):
        if segs and hamming(h, segs[-1]["ref"]) <= cut * bits and grid_diff(grids[i], segs[-1]["grid"]) <= grid_cut:
            segs[-1]["frames"].append(i)
        else:
            segs.append({"ref": h, "grid": grids[i], "frames": [i]})
    out = []
    for s in segs:
        if len(s["frames"]) >= min_len:
            mid = s["frames"][len(s["frames"]) // 2]
            out.append({"start": s["frames"][0] / fps, "end": (s["frames"][-1] + 1) / fps, "mid": mid / fps,
                        "hash": hashes[mid], "grid": grids[mid]})
    return out


def _cluster(segs: list[dict], merge: float = 0.2, grid_merge: float = 18.0) -> list[dict]:
    bits = HASH_W * HASH_H
    screens: list[dict] = []
    for s in segs:
        for c in screens:
            if hamming(s["hash"], c["hash"]) <= merge * bits and grid_diff(s.get("grid", [0]), c.get("grid", [0])) <= grid_merge:
                c["segments"].append(s)
                break
        else:
            screens.append({"hash": s["hash"], "grid": s.get("grid", [0]), "segments": [s]})
    for c in screens:
        c["duration"] = round(sum(s["end"] - s["start"] for s in c["segments"]), 1)
        best = max(c["segments"], key=lambda s: s["end"] - s["start"])
        c["t"] = round(best["mid"], 2)
        c["first"] = round(min(s["start"] for s in c["segments"]), 2)
    return screens


def extract_screens(video: Path, out_dir: Path, fps: float = 2.0, max_screens: int = 24, same: float = 55.0,
                    log=print) -> list[dict]:
    """Distinct screens of one video → out_dir/screens/screen_XX.jpg + screens.json. Returns the screen list."""
    exe = _ffmpeg()
    thumbs = out_dir / "_thumbs"
    shutil.rmtree(thumbs, ignore_errors=True)
    thumbs.mkdir(parents=True)
    subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf", f"fps={fps},scale=64:-2",
                    str(thumbs / "t_%05d.png"), "-y"], check=False, capture_output=True, timeout=900)
    files = sorted(thumbs.glob("t_*.png"))
    if not files:
        shutil.rmtree(thumbs, ignore_errors=True)
        raise RuntimeError("ffmpeg không tách được khung hình nào từ video")
    imgs = [Image.open(f) for f in files]
    hashes, grids = [dhash(i) for i in imgs], [color_grid(i) for i in imgs]
    shutil.rmtree(thumbs, ignore_errors=True)
    states = _cluster(_segments(hashes, fps, grids))
    if len(states) > max_screens * 3:  # keep the states the player sees longest
        keep = sorted(states, key=lambda c: -c["duration"])[:max_screens * 3]
        states = [c for c in states if c in keep]
    states.sort(key=lambda c: c["first"])
    sdir = out_dir / "screens"
    shutil.rmtree(sdir, ignore_errors=True)
    (sdir / "_states").mkdir(parents=True)
    for i, c in enumerate(states):
        c["img"] = sdir / "_states" / f"state_{i:02d}.jpg"
        subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-ss", f"{c['t']:.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale='if(gt(ih,1600),-2,iw)':'min(ih,1600)'", "-q:v", "3",
                        str(c["img"]), "-y"], check=False, capture_output=True, timeout=120)
    states = [c for c in states if c["img"].exists()]
    # states of the same screen (gameplay board in different positions) → one screen; popups/menus stay apart
    groups: list[list[dict]] = []
    for c in states:
        for g in groups:
            if min(similarity(c["img"], o["img"]) for o in g) >= same:
                g.append(c)
                break
        else:
            groups.append([c])
    groups = sorted(groups, key=lambda g: -sum(c["duration"] for c in g))[:max_screens]
    groups.sort(key=lambda g: min(c["first"] for c in g))
    out = []
    for i, g in enumerate(groups, 1):
        main = max(g, key=lambda c: c["duration"])
        name = f"screen_{i:02d}.jpg"
        shutil.copyfile(main["img"], sdir / name)
        extra = []
        for j, c in enumerate([c for c in g if c is not main][:5], 2):
            extra.append(f"screens/screen_{i:02d}_s{j}.jpg")
            shutil.copyfile(c["img"], sdir / Path(extra[-1]).name)
        out.append({"file": f"screens/{name}", "states": extra, "t": main["t"],
                    "first": min(c["first"] for c in g), "duration": round(sum(c["duration"] for c in g), 1),
                    "occurrences": sum(len(c["segments"]) for c in g),
                    "times": sorted(round(s["start"], 1) for c in g for s in c["segments"])[:12]})
    shutil.rmtree(sdir / "_states", ignore_errors=True)
    _contact_sheet([sdir / Path(s["file"]).name for s in out], sdir / "contact_sheet.jpg")
    (out_dir / "screens.json").write_text(json.dumps({"video": video.name, "screens": out}, indent=1, ensure_ascii=False),
                                          encoding="utf-8")
    log(f"      screens: {len(out)} màn hình ({len(states)} trạng thái) từ {len(files)} khung hình")
    return out


def _contact_sheet(files: list[Path], dest: Path, w: int = 180) -> None:
    from PIL import ImageDraw
    if not files:
        return
    ims = [Image.open(f).convert("RGB") for f in files]
    h = max(round(w * im.height / im.width) for im in ims)
    cols = min(6, len(ims))
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (w + 8) + 8, rows * (h + 30) + 8), "white")
    d = ImageDraw.Draw(sheet)
    for i, im in enumerate(ims):
        x, y = 8 + (i % cols) * (w + 8), 8 + (i // cols) * (h + 30)
        sheet.paste(im.resize((w, round(w * im.height / im.width))), (x, y))
        d.text((x + 2, y + h + 6), files[i].stem, fill="black")
    sheet.save(dest, quality=85)


LABEL_SYSTEM = """Bạn là UI designer kiêm kỹ sư Unity. Studio sở hữu game này và đang làm lại giao diện GIỐNG Y CHANG bản gốc.
Bạn nhận các ảnh chụp màn hình của game gốc (theo thứ tự xuất hiện trong video) và danh sách tên sprite/texture đã tách được.
Trả về JSON: {"screens":[{"index":1,"name":"tên ngắn tiếng Việt","kind":"loading|menu|gameplay|popup|shop|settings|other",
"layout":[{"element":"tên phần tử","position":"vị trí (ví dụ góc trên trái, giữa, đáy)","size":"tỉ lệ so với màn hình",
"style":"màu, hình dạng, chữ, hiệu ứng","text":"chữ hiển thị nếu có"}],
"texts":["mọi chữ nhìn thấy"],"assets":["tên sprite/texture trong danh sách có vẻ được dùng"],"notes":"điểm cần chú ý khi dựng lại"}]}
Chỉ nêu điều nhìn thấy; tên asset chỉ lấy từ danh sách được cung cấp."""


def label_screens(ws: Path, video_dir: Path, provider: str | None = None, log=print) -> bool:
    """AI description of each screen (layout, texts, asset guesses). Updates screens.json. False when no AI."""
    import io
    from .gdd import available_providers, claude_with_images, gemini_text
    data = json.loads((video_dir / "screens.json").read_text(encoding="utf-8"))
    screens = data.get("screens", [])
    providers = available_providers()
    order = [provider] if provider in providers else [p for p in ("gemini", "claude") if p in providers]
    if not screens or not order:
        return False
    names: list[str] = []
    try:
        man = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
        names = sorted({Path(a["path"]).stem for a in man.get("assets", []) if a.get("type") in ("sprite", "image")})[:700]
    except (OSError, ValueError):
        pass
    images = []
    for s in screens:
        im = Image.open(video_dir / s["file"]).convert("RGB")
        im.thumbnail((540, 1170))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        images.append((buf.getvalue(), "image/jpeg"))
    user = (f"{len(screens)} ảnh theo thứ tự (index 1..{len(screens)}).\nTên sprite/texture đã tách: " + ", ".join(names)
            + "\n\nMô tả từng màn hình theo schema.")
    text = None
    for p in order:
        try:
            text, used = (gemini_text(LABEL_SYSTEM, user, json_mode=True, inline=images) if p == "gemini"
                          else claude_with_images(LABEL_SYSTEM, user + "\nChỉ trả JSON.", images))
            break
        except Exception as e:  # try the next provider
            log(f"      ! screen labels with {p}: {e}")
    if not text:
        return False
    try:
        got = json.loads(text[text.find("{"):text.rfind("}") + 1]).get("screens", [])
    except ValueError:
        return False
    known = set(names)
    for g in got:
        i = int(g.get("index") or 0) - 1
        if 0 <= i < len(screens):
            screens[i].update({k: g.get(k) for k in ("name", "kind", "layout", "texts", "notes") if g.get(k)})
            screens[i]["assets"] = [a for a in g.get("assets") or [] if a in known][:40]
    data["labeled_by"] = used
    (video_dir / "screens.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return True


def build_ui_reference(ws: Path) -> dict:
    """All screens of all videos with global ids (ref_01…) → ws/ui_reference.json (+ .md for the agents)."""
    refs = []
    for sj in sorted((ws / "videos").glob("*/screens.json")) if (ws / "videos").is_dir() else []:
        try:
            data = json.loads(sj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for s in data.get("screens", []):
            if (sj.parent / s["file"]).exists():
                refs.append({**s, "id": f"ref_{len(refs) + 1:02d}", "video_dir": sj.parent.name,
                             "path": f"{sj.parent.name}/{s['file']}"})
    out = {"screens": refs}
    (ws / "ui_reference.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    (ws / "ui_reference.md").write_text(reference_markdown(refs), encoding="utf-8")
    return out


VERSION_WARNING = ("> ⚠️ **Video có vẻ là PHIÊN BẢN KHÁC với APK đã trích xuất**: gần như không sprite gốc nào định vị "
                   "được trên ảnh video. Đừng tự vẽ art mới cho giống video: dựng giao diện bằng prefab/sprite gốc của APK, "
                   "ghi khác biệt vào báo cáo và để người dùng quyết định (APK đúng bản / quay video mới / tạo asset "
                   "bằng NodeCanvas).")


def reference_markdown(refs: list[dict], image_dir: str = "reference", version_warning: bool = False) -> str:
    L = ["# Màn hình tham chiếu (ảnh chụp từ video game gốc)", "",
         "Giao diện bản làm lại phải GIỐNG Y CHANG các ảnh này: bố cục, kích thước tương đối, màu, chữ, font, asset.",
         f"Ảnh nằm trong `{image_dir}/<id>.jpg` (mở bằng Read để xem).", ""]
    if version_warning:
        L += [VERSION_WARNING, ""]
    for r in refs:
        L.append(f"## {r['id']}: {r.get('name') or 'Màn hình'} ({r.get('kind') or '?'}) · giây {r.get('t')} · "
                 f"xuất hiện {r.get('occurrences', 1)} lần, tổng {r.get('duration')} s")
        L.append(f"Ảnh: `{image_dir}/{r['id']}.jpg`")
        for el in (r.get("layout") or [])[:20]:
            L.append(f"- **{el.get('element')}**: {el.get('position', '')}; {el.get('size', '')}; {el.get('style', '')}"
                     + (f"; chữ \"{el['text']}\"" if el.get("text") else ""))
        if r.get("texts"):
            L.append("- Chữ: " + " · ".join(f"\"{t}\"" for t in r["texts"][:20]))
        if r.get("assets"):
            L.append("- Asset có vẻ dùng: " + ", ".join(f"`{a}`" for a in r["assets"]))
        if r.get("notes"):
            L.append(f"- Ghi chú: {r['notes']}")
        if r.get("elements"):
            L.append("- Sprite gốc định vị bằng OpenCV (hộp x0,y0,x1,y1 theo tỉ lệ 0..1 của màn hình; đặt đúng chỗ này):")
            L += [f"  - `{e['sprite']}` @ {e['box']} (khớp {e['score']})" for e in r["elements"][:25]]
        L.append("")
    return "\n".join(L)


def process_videos(ws: Path, label: bool = True, log=print) -> dict:
    """(Re)extract screens of every uploaded video, label them, rebuild ui_reference.json."""
    ws = Path(ws)
    for up in sorted((ws / "videos" / "_uploads").glob("*")) if (ws / "videos" / "_uploads").is_dir() else []:
        vdir = ws / "videos" / up.stem
        if not vdir.is_dir():
            continue
        extract_screens(up, vdir, log=log)
        if label:
            label_screens(ws, vdir, log=log)
    build_ui_reference(ws)
    return locate_elements(ws, log=log)


def locate_elements(ws: Path, log=print) -> dict:
    """Pin original sprites on each reference screen (OpenCV) and flag a video of another game version."""
    ws = Path(ws)
    if (ws / "manifest.json").exists() and (ws / "ui_reference.json").exists():
        try:
            from .uimatch import build_layouts
            return build_layouts(ws, log=log)
        except ImportError as e:  # opencv not installed: layout pins are optional
            log(f"      bỏ qua định vị sprite: {e}")
    return json.loads((ws / "ui_reference.json").read_text(encoding="utf-8")) if (ws / "ui_reference.json").exists() else {}
