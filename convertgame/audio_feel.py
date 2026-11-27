"""Audio feel: how every sound and music track of the original behaves, measured from the files and the scenes.

Per clip (ffmpeg decode, numpy):
  - duration, peak and RMS level (dBFS), loudness relative to the loudest clip (mix balance),
  - attack (time to 90 % of the peak envelope) and tail (peak → −40 dB), i.e. punchy hit vs soft swell,
  - brightness (spectral centroid, Hz),
  - music: tempo (BPM, onset-envelope autocorrelation, as librosa's beat tracker does), seamless loop check
    (end ↔ start level and spectrum), onset count.
From the Unity data:
  - every AudioSource configuration (clip, volume, pitch, loop, spatial blend, priority, mixer group), grouped,
  - AudioMixer assets, and audio middleware (FMOD .bank/.fsb, Wwise .bnk/.pck/.wem) which Unity's own AudioClip
    export does not cover: listed with the tool to extract them (vgmstream, python-fsb5, wwiser).
Writes audio_feel.json + audio_feel.md. Values are measurements to keep, not targets to tune.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np

SR = 22050
MIDDLEWARE = {".bank": "FMOD Studio bank (FModBankParser / vgmstream)", ".fsb": "FMOD sample bank (python-fsb5 / vgmstream)",
              ".bnk": "Wwise SoundBank (wwiser, bnkextr + vgmstream)", ".pck": "Wwise package (QuickBMS wwise_pck / vgmstream)",
              ".wem": "Wwise audio (vgmstream / ww2ogg)", ".acb": "CRI ADX2 (vgmstream)", ".awb": "CRI ADX2 (vgmstream)"}
MIDDLEWARE_CODE = re.compile(r"^(FMOD|FMODUnity|AK\.Wwise|AkSoundEngine|CriWare|CriAtom)", re.I)


def _decode(path: Path) -> np.ndarray | None:
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                             capture_output=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    x = np.frombuffer(raw, np.float32)
    return x if x.size else None


def _db(v: float) -> float:
    return round(20 * np.log10(max(v, 1e-9)), 1)


def _envelope(x: np.ndarray, hop: int = 256) -> np.ndarray:
    n = len(x) // hop
    return np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1)) if n else np.array([0.0])


def tempo(x: np.ndarray, hop: int = 512) -> tuple[float | None, float]:
    """BPM from the onset-strength envelope autocorrelation (60–200 BPM), with a confidence 0..1."""
    n = len(x) // hop
    if n < 64:
        return None, 0.0
    frames = x[: n * hop].reshape(n, hop) * np.hanning(hop)
    spec = np.abs(np.fft.rfft(frames, axis=1))
    flux = np.maximum(np.diff(np.log1p(spec), axis=0), 0).sum(axis=1)
    flux = flux - flux.mean()
    ac = np.correlate(flux, flux, mode="full")[len(flux) - 1:]
    fps = SR / hop
    lo, hi = int(fps * 60 / 200), int(fps * 60 / 60)
    if hi >= len(ac) or ac[0] <= 0:
        return None, 0.0
    lag = lo + int(np.argmax(ac[lo:hi]))
    return round(60 * fps / lag, 1), round(float(ac[lag] / ac[0]), 2)


def analyse_clip(path: Path, label: str | None = None) -> dict | None:
    x = _decode(path)
    if x is None:
        return None
    peak = float(np.abs(x).max())
    rms = float(np.sqrt((x ** 2).mean()))
    env = _envelope(x)
    hop_s = 256 / SR
    ip = int(np.argmax(env))
    attack = next((i for i, v in enumerate(env) if v >= 0.9 * env[ip]), ip) * hop_s
    floor = env[ip] * 10 ** (-40 / 20)
    tail_idx = next((i for i in range(ip, len(env)) if env[i] < floor), len(env) - 1)
    spec = np.abs(np.fft.rfft(x[: SR * 10] if len(x) > SR * 10 else x))
    freqs = np.fft.rfftfreq(len(x[: SR * 10]) if len(x) > SR * 10 else len(x), 1 / SR)
    centroid = float((spec * freqs).sum() / max(spec.sum(), 1e-9))
    out = {"file": path.name, "label": label, "duration_s": round(len(x) / SR, 3), "peak_db": _db(peak), "rms_db": _db(rms),
           "attack_ms": round(attack * 1000), "tail_ms": round((tail_idx - ip) * hop_s * 1000),
           "brightness_hz": round(centroid)}
    if (label == "bgm") or len(x) > SR * 20:
        bpm, conf = tempo(x)
        out.update({"bpm": bpm, "bpm_confidence": conf})
        a, b = x[: SR // 4], x[-SR // 4:]
        ra, rb = float(np.sqrt((a ** 2).mean())), float(np.sqrt((b ** 2).mean()))
        out["loop_level_jump_db"] = round(abs(_db(ra) - _db(rb)), 1)  # small = seamless loop
        out["loopable"] = bool(out["loop_level_jump_db"] <= 3 and min(ra, rb) > 1e-3)
    return out


def audio_sources(project: Path) -> list[dict]:
    """AudioSource configurations (grouped) from prefabs and scenes."""
    from .physics import _guid_names, _load
    clips = _guid_names(project, (".ogg", ".wav", ".mp3", ".aif", ".aiff"))
    mixers = _guid_names(project, (".mixer",))
    keep = ("m_audioClip", "m_PlayOnAwake", "m_Volume", "m_Pitch", "Loop", "Mute", "Spatialize", "Priority", "DopplerLevel",
            "MinDistance", "MaxDistance", "Pan2D", "rolloffMode", "BypassEffects", "OutputAudioMixerGroup", "panLevelCustomCurve")
    groups: dict[str, dict] = {}
    for f in sorted((project / "Assets").rglob("*.prefab")) + sorted((project / "Assets").rglob("*.unity")):
        try:
            if "\nAudioSource:" not in f.read_text(encoding="utf-8", errors="replace"):
                continue  # parse YAML only where there is an AudioSource
        except OSError:
            continue
        for t, _, b in _load(f):
            if t != "AudioSource":
                continue
            row = {}
            for k in keep:
                if k not in b:
                    continue
                v = b[k]
                if isinstance(v, dict) and "guid" in v:
                    v = clips.get(v["guid"]) or mixers.get(v["guid"]) or v["guid"][:8]
                elif isinstance(v, dict) and "fileID" in v:
                    v = None if not v["fileID"] else "mixer group"
                elif isinstance(v, dict) and "m_Curve" in v:
                    keys = v.get("m_Curve") or []
                    v = round(float(keys[0].get("value", 0)), 3) if keys else None  # spatial blend = pan level curve
                    k = "spatialBlend"
                row[k.removeprefix("m_")] = v
            key = json.dumps(row, sort_keys=True, default=str)
            g = groups.setdefault(key, {"config": row, "count": 0, "where": Counter()})
            g["count"] += 1
            g["where"][f.stem] += 1
    out = []
    for g in sorted(groups.values(), key=lambda g: -g["count"]):
        out.append({"config": g["config"], "count": g["count"], "where": [w for w, _ in g["where"].most_common(4)]})
    return out


def _enums(dump: str) -> dict[str, dict[int, str]]:
    out = {}
    for m in re.finditer(r"public enum (\w+) // TypeDefIndex: \d+\n\{(.*?)\n\}", dump, re.S):
        vals = {int(v): n for n, v in re.findall(r"public const \w+ (\w+) = (-?\d+);", m.group(2))}
        if vals:
            out[m.group(1)] = vals
    return out


def sound_events(ws: Path, project: Path) -> list[dict]:
    """Sound tables in ScriptableObjects/components (e.g. AudioData.entries[type=4] → Cannon.ogg): which clip plays
    for which game event. Enum keys are named from the IL2CPP dump (AudioType.CannonShoot = 4)."""
    from .physics import _guid_names, _load
    from .digest import script_guid_map
    clips = _guid_names(project, (".ogg", ".wav", ".mp3", ".aif", ".aiff"))
    if not clips:
        return []
    dump_f = ws / "code" / "dump.cs"
    dump = dump_f.read_text(encoding="utf-8", errors="replace") if dump_f.exists() else ""
    enums = _enums(dump) if dump else {}
    scripts = script_guid_map(project)
    clip_guids = list(clips)
    rows = []

    def refs(v):
        if isinstance(v, dict) and v.get("guid") in clips:
            return [clips[v["guid"]]]
        if isinstance(v, list):
            return [c for x in v for c in refs(x)]
        return []

    enum_cache: dict[tuple, dict | None] = {}

    def enum_for(script: str, key: str) -> dict[int, str] | None:
        if (script, key) not in enum_cache:
            enum_cache[(script, key)] = _enum_for(script, key)
        return enum_cache[(script, key)]

    def _enum_for(script: str, key: str) -> dict[int, str] | None:
        if not dump or not enums:
            return None
        cls = re.search(rf"public (?:class|struct) {re.escape(script)}\b", dump)
        best = None
        for m in re.finditer(rf"\b(\w+) {re.escape(key)}; //", dump):
            if m.group(1) in enums:
                d = abs(m.start() - cls.start()) if cls else 0
                if best is None or d < best[0]:
                    best = (d, m.group(1))
        return enums.get(best[1]) if best else None

    for f in (sorted((project / "Assets").rglob("*.asset")) + sorted((project / "Assets").rglob("*.prefab"))
              + sorted((project / "Assets").rglob("*.unity"))):
        try:  # only files that reference an audio clip (cheap text check before the YAML parse)
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not any(g in text for g in clip_guids):
            continue
        for t, _, b in _load(f):
            if t != "MonoBehaviour":
                continue
            script = scripts.get((b.get("m_Script") or {}).get("guid"), "") or "?"
            for field, val in b.items():
                if not isinstance(val, list) or not val or not isinstance(val[0], dict):
                    continue
                for item in val:
                    if not isinstance(item, dict):
                        continue
                    found = [c for v in item.values() for c in refs(v)]
                    if not found:
                        continue
                    key = next((k for k, v in item.items() if isinstance(v, int) and not isinstance(v, bool)), None)
                    name = None
                    if key is not None:
                        names = enum_for(script, key)
                        name = (names or {}).get(item[key])
                    label = next((str(v) for k, v in item.items() if isinstance(v, str) and v), None)
                    rows.append({"asset": f.stem, "script": script, "field": field, "key": key,
                                 "value": item.get(key) if key else None, "event": label or name,
                                 "clips": found})  # string ids win; the enum guess for other int fields is unreliable
            for field, val in b.items():  # single clip fields: SoundManager.clickClip etc.
                c = refs(val) if isinstance(val, dict) else []
                if c:
                    rows.append({"asset": f.stem, "script": script, "field": field, "event": field, "clips": c})
    return rows[:300]


def middleware(ws: Path, project: Path | None) -> dict:
    files = Counter()
    for root in [p for p in (project, ws / "output") if p and p.is_dir()]:
        for p in root.rglob("*"):
            if p.suffix.lower() in MIDDLEWARE:
                files[p.suffix.lower()] += 1
    code = []
    cm = ws / "code" / "code_map.json"
    if cm.exists():
        try:
            for c in json.loads(cm.read_text(encoding="utf-8")).get("game_classes", []):
                ns = c.get("namespace") or ""
                if MIDDLEWARE_CODE.match(ns) or MIDDLEWARE_CODE.match(c.get("name", "")):
                    code.append(ns or c["name"])
        except ValueError:
            pass
    code_ns = sorted(set(code))[:10]
    return {"files": dict(files), "code": code_ns,
            "tools": sorted({MIDDLEWARE[e] for e in files}),
            "note": ("Game dùng audio middleware: âm thanh trong bank KHÔNG nằm trong AudioClip của Unity, cần tách riêng."
                     if files or code_ns else "")}


def build_audio_feel(ws: Path, log=print) -> dict:
    ws = Path(ws)
    man = json.loads((ws / "manifest.json").read_text(encoding="utf-8")) if (ws / "manifest.json").exists() else {}
    clips = []
    for a in man.get("assets", []):
        if a.get("type") != "audio":
            continue
        r = analyse_clip(ws / "output" / a["path"], a.get("subtype"))
        if r:
            r["id"] = a.get("id")
            clips.append(r)
    if clips:
        loudest = max(c["rms_db"] for c in clips)
        for c in clips:
            c["relative_db"] = round(c["rms_db"] - loudest, 1)
    project = ws / "unity_project" / "ExportedProject"
    res = {"clips": sorted(clips, key=lambda c: (c.get("label") != "bgm", c["file"])),
           "sources": audio_sources(project) if project.is_dir() else [],
           "mixers": sorted(p.stem for p in (project / "Assets").rglob("*.mixer")) if project.is_dir() else [],
           "events": sound_events(ws, project) if project.is_dir() else [],
           "middleware": middleware(ws, project if project.is_dir() else None)}
    (ws / "audio_feel.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (ws / "audio_feel.md").write_text(to_markdown(res), encoding="utf-8")
    log(f"      audio feel: {len(clips)} clip, {len(res['sources'])} cấu hình AudioSource"
        + (f", middleware {res['middleware']['files'] or res['middleware']['code']}" if res["middleware"]["note"] else ""))
    return {"clips": len(clips), "sources": len(res["sources"])}


def _event_note(e: dict) -> str:
    if e.get("category"):
        return f" (nhóm {e['category']})"
    return f" ({e['key']}={e['value']})" if e.get("key") else ""


def to_markdown(r: dict) -> str:
    L = ["# Audio feel gốc (đo từ file âm thanh + AudioSource trong scene/prefab)", "",
         "Giữ đúng file, mức âm lượng tương đối, pitch, loop, spatial blend của từng nguồn. Không chuẩn hoá lại âm lượng,",
         "không cắt/đổi file. Nhạc nền phát lặp đúng như gốc; hiệu ứng phát đúng sự kiện (feel_checklist.md).", ""]
    mw = r.get("middleware") or {}
    if mw.get("note"):
        L += [f"> ⚠️ {mw['note']} File: {mw.get('files')}; code: {', '.join(mw.get('code') or [])}. "
              f"Công cụ: {'; '.join(mw.get('tools') or ['vgmstream'])}.", ""]
    music = [c for c in r.get("clips", []) if c.get("bpm") is not None or c.get("label") == "bgm"]
    if music:
        L += ["## Nhạc", "| File | Dài (s) | BPM (độ tin) | RMS dB | Lặp mượt | Độ sáng Hz |", "|---|---|---|---|---|---|"]
        L += [f"| `{c['file']}` | {c['duration_s']} | {c.get('bpm')} ({c.get('bpm_confidence')}) | {c['rms_db']} | "
              f"{'có' if c.get('loopable') else 'không'} (chênh {c.get('loop_level_jump_db')} dB) | {c['brightness_hz']} |" for c in music]
        L.append("")
    sfx = [c for c in r.get("clips", []) if c not in music]
    if sfx:
        L += ["## Hiệu ứng âm thanh", "| File | Loại | Dài (ms) | Attack (ms) | Tail (ms) | Peak dB | So với to nhất (dB) | Độ sáng Hz |",
              "|---|---|---|---|---|---|---|---|"]
        L += [f"| `{c['file']}` | {c.get('label') or ''} | {round(c['duration_s'] * 1000)} | {c['attack_ms']} | {c['tail_ms']} | "
              f"{c['peak_db']} | {c['relative_db']} | {c['brightness_hz']} |" for c in sfx]
        L.append("")
    if r.get("events"):
        L += ["## Sự kiện → âm thanh (bảng âm thanh của game, tên sự kiện lấy từ code)",
              "| Sự kiện | Clip | Ở đâu |", "|---|---|---|"]
        L += [f"| **{e.get('event') or e.get('value')}**{_event_note(e)} "
              f"| {', '.join(f'`{c}`' for c in e['clips'])} | {e['asset']}.{e['field']} |" for e in r["events"][:80]]
        L.append("")
    if r.get("sources"):
        L += ["## AudioSource (cấu hình giống nhau gộp lại)"]
        L += [f"- x{s['count']} ({', '.join(s['where'][:3])}): " + ", ".join(f"{k}={v}" for k, v in s["config"].items() if v is not None)
              for s in r["sources"][:30]]
        L.append("")
    if r.get("mixers"):
        L += ["## AudioMixer", ", ".join(f"`{m}`" for m in r["mixers"]), ""]
    return "\n".join(L)
