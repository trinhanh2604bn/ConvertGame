"""Audio helpers: duration probe, heuristic voice/sfx/bgm labels, vgmstream decode."""

from __future__ import annotations

import re
import shutil
import subprocess
import wave
from pathlib import Path

BGM_HINTS = re.compile(r"(^|[_\-\s/])(bgm|music|theme|ost|loop|ambient|amb|track|song)", re.I)
VOICE_HINTS = re.compile(r"(^|[_\-\s/])(vo|voice|dialog(ue)?|line|speech|narrat|vox|cv)([_\-\s\d/]|$)", re.I)
UI_HINTS = re.compile(r"(^|[_\-\s/])(ui|click|button|btn|tap|menu|popup)", re.I)

MIDDLEWARE_EXTS = {".bnk", ".wem", ".fsb", ".bank", ".acb", ".awb", ".hca", ".adx"}


def wav_duration(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return None


def classify(name: str, duration: float | None) -> tuple[str, float]:
    """Return (label, confidence). Labels: voice | bgm | sfx | ui.

    Heuristic only; the AI pass (Gemini/Claude) refines low-confidence labels later.
    """
    if VOICE_HINTS.search(name):
        return "voice", 0.8
    if BGM_HINTS.search(name):
        return "bgm", 0.8
    if UI_HINTS.search(name):
        return "ui", 0.7
    if duration is not None:
        if duration >= 30:
            return "bgm", 0.6
        if duration <= 3:
            return "sfx", 0.6
        return "sfx", 0.4
    return "sfx", 0.3


def ffmpeg_exe() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:  # optional pip fallback
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def to_ogg(src: Path, dest: Path, quality: int = 5) -> bool:
    """WAV → OGG Vorbis (q5 ≈ 160 kbps stereo), the format Unity/Godot/Cocos all import natively."""
    exe = ffmpeg_exe()
    if not exe:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([exe, "-y", "-loglevel", "error", "-i", str(src), "-c:a", "libvorbis",
                        "-q:a", str(quality), str(dest)], check=True, capture_output=True, timeout=300)
    except (subprocess.SubprocessError, OSError):
        dest.unlink(missing_ok=True)
        return False
    return dest.exists() and dest.stat().st_size > 0


def vgmstream_available() -> str | None:
    return shutil.which("vgmstream-cli") or shutil.which("vgmstream")


def decode_with_vgmstream(src: Path, out_dir: Path) -> list[Path]:
    """Decode a middleware audio file (all subsongs) to WAV. Returns produced files."""
    exe = vgmstream_available()
    if not exe:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / f"{src.stem}_?s.wav")  # ?s = subsong index
    try:
        subprocess.run([exe, "-S", "0", "-o", pattern, str(src)], check=True,
                       capture_output=True, timeout=600)
    except (subprocess.SubprocessError, OSError):
        return []
    return sorted(out_dir.glob(f"{src.stem}_*.wav"))
