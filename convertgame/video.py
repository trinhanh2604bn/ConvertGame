"""Gameplay video analysis: rules and feel observed while playing.

1. ffmpeg (deterministic): duration, scene changes (with thumbnails) and sound onsets → an event timeline
   and pacing numbers (cuts/min, sound events/min, typical gap between events).
2. AI: Gemini watches the (down-scaled) video itself; without Gemini, Claude looks at the key frames.
   It returns JSON: observed rules with timestamps, player actions, feel moments (what feedback, how long),
   UI flow, and answers to the open questions of rules_spec.json / GDD when the video shows them.
Output: videos/<name>/analysis.json + analysis.md (+ frames/).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .audio import ffmpeg_exe

INLINE_LIMIT = 18 * 1024 * 1024  # Gemini inline request limit is ~20 MB

SYSTEM = """You analyse a gameplay recording of a mobile game the user's studio owns, to document its rules
and game feel for a remake. Return JSON only:
{
 "summary": str,
 "observed_rules": [{"rule": str, "timestamp": "mm:ss", "evidence": str, "confidence": 0..1}],
 "player_actions": [{"action": str, "timestamp": "mm:ss", "result": str}],
 "feel_moments": [{"timestamp": "mm:ss", "event": str, "visual": str, "audio": str, "approx_duration_ms": int}],
 "ui_flow": [{"timestamp": "mm:ss", "screen": str}],
 "win_or_lose_seen": [{"timestamp": "mm:ss", "what": str}],
 "answers_to_open_questions": [{"question": str, "answer": str, "timestamp": "mm:ss"}],
 "new_questions": [str]
}
Only state what is visible/audible; give timestamps; mark guesses with confidence < 0.6."""


def _run(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def probe_duration(exe: str, video: Path) -> float:
    r = _run([exe, "-i", str(video)], timeout=60)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def scene_changes(exe: str, video: Path, frames_dir: Path, threshold: float = 0.3, max_frames: int = 40) -> list[dict]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    r = _run([exe, "-hide_banner", "-i", str(video), "-vf", f"select='gt(scene,{threshold})',showinfo,scale=360:-2",
              "-fps_mode", "vfr", "-frames:v", str(max_frames), str(frames_dir / "scene_%03d.jpg"), "-y"])
    if "Unrecognized option 'fps_mode'" in r.stderr:  # ffmpeg < 5.1
        r = _run([exe, "-hide_banner", "-i", str(video), "-vf", f"select='gt(scene,{threshold})',showinfo,scale=360:-2",
                  "-vsync", "vfr", "-frames:v", str(max_frames), str(frames_dir / "scene_%03d.jpg"), "-y"])
    times = [float(t) for t in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    return [{"t": round(t, 2), "frame": f"frames/scene_{i + 1:03d}.jpg"} for i, t in enumerate(times)
            if (frames_dir / f"scene_{i + 1:03d}.jpg").exists()]


def sound_onsets(exe: str, video: Path, noise_db: int = -35, min_silence: float = 0.12) -> list[float]:
    r = _run([exe, "-hide_banner", "-i", str(video), "-vn", "-af",
              f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"])
    return [round(float(t), 2) for t in re.findall(r"silence_end: ([\d.]+)", r.stderr)]


def shrink(exe: str, video: Path, dest: Path) -> Path:
    """480p, 15 fps, small bitrate: enough for a model that samples ~1 fps, small enough to send inline."""
    for crf, height, seconds in ((30, 480, None), (34, 360, None), (36, 360, 180)):
        args = [exe, "-hide_banner", "-y", "-i", str(video)]
        if seconds:
            args += ["-t", str(seconds)]
        args += ["-vf", f"scale=-2:{height}", "-r", "15", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                 "-c:a", "aac", "-b:a", "48k", "-ac", "1", str(dest)]
        _run(args, timeout=1800)
        if dest.exists() and dest.stat().st_size <= INLINE_LIMIT:
            return dest
    raise RuntimeError("Video quá dài để gửi cho AI; hãy cắt còn ≤ 3 phút")


def _mmss(t: float) -> str:
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def analyse_video(workspace: Path, video: Path, provider: str | None = None, log=print) -> Path:
    from .gdd import available_providers, claude_with_images, gemini_text

    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("Cần ffmpeg để phân tích video")
    ws = Path(workspace)
    out = ws / "videos" / (re.sub(r"[^A-Za-z0-9_\-]+", "_", video.stem).strip("_")[:60] or "video")
    out.mkdir(parents=True, exist_ok=True)

    dur = probe_duration(exe, video)
    scenes = scene_changes(exe, video, out / "frames")
    onsets = sound_onsets(exe, video)
    gaps = [b - a for a, b in zip(onsets, onsets[1:])]
    pacing = {
        "duration_sec": round(dur, 1),
        "scene_changes": len(scenes),
        "scene_changes_per_min": round(len(scenes) / (dur / 60), 1) if dur else None,
        "sound_events": len(onsets),
        "sound_events_per_min": round(len(onsets) / (dur / 60), 1) if dur else None,
        "median_gap_between_sounds_sec": round(sorted(gaps)[len(gaps) // 2], 2) if gaps else None,
    }
    log(f"video: {dur:.0f}s, {len(scenes)} scene changes, {len(onsets)} sound events")

    # open questions from the rule spec / GDD so the model can answer them from the footage
    questions = []
    spec = ws / "rules_spec.json"
    if spec.exists():
        questions = [q.get("question") for q in json.loads(spec.read_text(encoding="utf-8")).get("open_questions", [])]
    context = ""
    if (ws / "rules_spec.md").exists():
        context = (ws / "rules_spec.md").read_text(encoding="utf-8")[:8000]
    elif (ws / "gdd.md").exists():
        context = (ws / "gdd.md").read_text(encoding="utf-8")[:8000]
    user = (f"Known so far about this game (may be wrong):\n{context}\n\n"
            f"Open questions to answer if the video shows it:\n" + "\n".join(f"- {q}" for q in questions) +
            f"\n\nMeasured: {json.dumps(pacing)}. Sound onsets (s): {onsets[:120]}.\nReturn the JSON.")

    providers = available_providers()
    use = provider or ("gemini" if "gemini" in providers else "claude" if "claude" in providers else None)
    if not use:
        raise RuntimeError("Chưa có AI: điền GEMINI_API_KEYS trong .env (xem được video) hoặc ANTHROPIC_API_KEY (xem khung hình)")
    if use == "gemini":
        small = shrink(exe, video, out / "for_ai.mp4")
        text, used = gemini_text(SYSTEM, user, json_mode=True, inline=[(small.read_bytes(), "video/mp4")])
    else:
        frames = [(out / s["frame"]).read_bytes() for s in scenes[:20]]
        if not frames:
            raise RuntimeError("Không tách được khung hình nào từ video")
        labels = ", ".join(f"frame {i + 1} = {_mmss(s['t'])}" for i, s in enumerate(scenes[:20]))
        text, used = claude_with_images(SYSTEM, f"Key frames in order ({labels}).\n\n{user}",
                                        [(b, "image/jpeg") for b in frames])
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    data.update(_generated_by=used, video=video.name, pacing=pacing, scenes=scenes, sound_onsets=onsets)
    (out / "analysis.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "analysis.md").write_text(to_markdown(data), encoding="utf-8")
    return out / "analysis.json"


def to_markdown(d: dict) -> str:
    p = d.get("pacing", {})
    md = [f"# Phân tích video: {d.get('video')}", "", d.get("summary", ""), "",
          f"_Tạo bởi {d.get('_generated_by')}. Dài {p.get('duration_sec')}s; {p.get('scene_changes_per_min')} lần chuyển cảnh/phút; "
          f"{p.get('sound_events_per_min')} sự kiện âm thanh/phút; khoảng cách âm thanh trung vị {p.get('median_gap_between_sounds_sec')}s._", ""]
    md += ["## Luật quan sát được", ""] + [f"- [{r.get('timestamp')}] {r.get('rule')} (tin cậy {r.get('confidence')})"
                                          for r in d.get("observed_rules", [])]
    md += ["", "## Khoảnh khắc 'feel'", ""] + [f"- [{f.get('timestamp')}] {f.get('event')}: {f.get('visual')} / "
                                              f"{f.get('audio')} (~{f.get('approx_duration_ms')}ms)" for f in d.get("feel_moments", [])]
    md += ["", "## Trả lời câu hỏi mở", ""] + [f"- **{a.get('question')}** → {a.get('answer')} [{a.get('timestamp')}]"
                                              for a in d.get("answers_to_open_questions", [])]
    md += ["", "## Luồng màn hình", ""] + [f"- [{u.get('timestamp')}] {u.get('screen')}" for u in d.get("ui_flow", [])]
    md += ["", "## Câu hỏi mới", ""] + [f"- {q}" for q in d.get("new_questions", [])]
    return "\n".join(md) + "\n"
