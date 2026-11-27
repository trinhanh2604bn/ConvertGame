"""Run Unity checks on the build project: compile, [StudioTest] tests, scripted Play Mode run with screenshots.

Two ways, chosen automatically:
- live:  the project is OPEN in the Unity Editor → talk to the StudioBridge editor script through files in
         Temp/cg_bridge (the user watches the game run in their Editor);
- batch: Unity is not open → start Unity in batch mode (compile + tests, then a second run for Play Mode).
Used by the studio orchestrator and by the MCP tool `unity_check` (so the dev/tester agents can test their own work).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

HARNESS_DIR = "Assets/Editor/ConvertGameStudio"
CORE_DIR = HARNESS_DIR + "/Core"
TEST_DIR = HARNESS_DIR + "/Tests"
SRC = Path(__file__).parent / "unity" / "studio"


def install_harness(project: Path) -> None:
    """Editor scripts (own asmdef, so they compile even when game code has errors) + Tests folder."""
    core = project / CORE_DIR
    core.mkdir(parents=True, exist_ok=True)
    (project / TEST_DIR).mkdir(parents=True, exist_ok=True)
    for src in SRC.iterdir():
        dst = core / src.name
        text = src.read_text(encoding="utf-8")
        if not dst.exists() or dst.read_text(encoding="utf-8") != text:
            dst.write_text(text, encoding="utf-8")
    for old in ("StudioTestHarness.cs", "StudioPlaySmoke.cs"):  # layout before the asmdef
        for f in (project / HARNESS_DIR / old, project / HARNESS_DIR / (old + ".meta")):
            f.unlink(missing_ok=True)


def find_unity(project: Path, fallback: Path | None = None) -> Path | None:
    ver = None
    for base in (project, fallback):
        try:
            ver = re.search(r"m_EditorVersion: (\S+)", (base / "ProjectSettings" / "ProjectVersion.txt")
                            .read_text(encoding="utf-8")).group(1)
            break
        except (OSError, AttributeError, TypeError):
            continue
    if not ver:
        return None
    from .unity_fix import find_editor
    ed = find_editor(ver)
    if not ed:
        return None
    exe = ed / "Unity.exe" if (ed / "Unity.exe").exists() else ed / "MacOS" / "Unity"
    return exe if exe.exists() else None


def editor_open(project: Path) -> bool:
    """True when a Unity Editor holds the project (its lock file cannot be removed). A stale lock is cleaned up."""
    lock = project / "Temp" / "UnityLockfile"
    if not lock.exists():
        return False
    try:
        lock.unlink()
        return False
    except OSError:
        return True


def bridge_alive(project: Path, max_age: float = 8.0) -> bool:
    f = project / "Temp" / "cg_bridge" / "alive"
    try:
        return time.time() - f.stat().st_mtime < max_age
    except OSError:
        return False


def _reference_aspect(ws: Path) -> tuple[int, int] | None:
    """Pixel size of the first reference screen extracted from the uploaded gameplay video (the real device aspect,
    e.g. 720x1568 on a tall phone). Comparing with a 9:16 capture would misplace every anchored element."""
    try:
        refs = json.loads((ws / "ui_reference.json").read_text(encoding="utf-8")).get("screens") or []
        from PIL import Image
        for r in refs:
            f = ws / "videos" / r["video_dir"] / r["file"]
            if f.exists():
                with Image.open(f) as im:
                    return im.size
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def shot_size(ws: Path) -> str:
    """Screenshot size with the reference video's aspect when there is one, else the game's (longest side 960)."""
    ref = _reference_aspect(ws)
    if ref:
        w, h = ref
        return f"{round(w * 960 / max(w, h))}x{round(h * 960 / max(w, h))}"
    try:
        kit = json.loads((ws / "kit.json").read_text(encoding="utf-8"))
        res = ((kit.get("ui") or {}).get("reference_resolutions") or [[None]])[0][0]
        w, h = (int(x) for x in res.split("x")) if res else (1080, 1920)
        if "andscape" in str((kit.get("app") or {}).get("orientation") or "") and h > w:
            w, h = h, w
        return f"{round(w * 960 / max(w, h))}x{round(h * 960 / max(w, h))}"
    except (OSError, ValueError, AttributeError, TypeError):
        return "540x960"


def scenario_for(project: Path, task_id: int | None) -> Path | None:
    """Play Mode scenario written by the Tester: this task's, else the latest earlier one."""
    best = None
    for f in (project / TEST_DIR).glob("Task*Scenario.json"):
        m = re.fullmatch(r"Task(\d+)Scenario\.json", f.name)
        if m and (task_id is None or int(m.group(1)) <= task_id) and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), f)
    return best[1] if best else None


def _smoke_result(res: dict | None, tmp: Path) -> dict:
    if not res:
        return {"entered": False, "errors": [], "shots": [], "steps": [],
                "summary": "⚠️ Không chạy thử được Play Mode (không có kết quả)."}
    shots = [str(tmp / n) for n in res.get("shots", []) if (tmp / n).is_file()]
    errors, steps = res.get("errors", []), res.get("steps", [])
    bad = [s for s in steps if not s.get("ok")]
    if not res.get("entered"):
        summary = f"⚠️ Không vào được Play Mode: {res.get('note') or 'không rõ lý do'}"
    else:
        summary = (f"▶️ Chạy thử {res.get('seconds')} s ({Path(res.get('scene') or '').name}"
                   + (f" → {res['end_scene']}" if res.get("end_scene") and res["end_scene"] not in (res.get("scene") or "") else "")
                   + "): " + ("không có lỗi runtime" if not errors else f"{len(errors)} loại lỗi runtime")
                   + (f" · kịch bản {len(steps) - len(bad)}/{len(steps)} bước đạt" if steps else "")
                   + f" · {len(shots)} ảnh chụp"
                   + (f" · ~{res['perf'].get('avg_fps')} fps trong Editor (tham khảo), khung chậm nhất {res['perf'].get('worst_frame_ms')} ms, "
                      f"{res['perf'].get('peak_mem_mb')} MB" if res.get("perf") else ""))
    return {"entered": bool(res.get("entered")), "errors": errors, "shots": shots, "steps": steps, "summary": summary,
            "note": res.get("note"), "seen": res.get("seen") or {}, "perf": res.get("perf") or {}}


def _summary(ok: bool, errors: list, tests: dict | None, extra: str = "") -> str:
    s = "✅ Unity compile: không lỗi" if ok else f"❌ Unity compile: {len(errors)} lỗi{extra}"
    if tests is not None:
        s += f" · 🧪 test: {tests.get('passed', 0)} đạt, {tests.get('failed', 0)} lỗi"
    return s


def _wait(proc: subprocess.Popen, timeout: float, holder) -> int:
    if holder is not None:
        holder.proc = proc
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        return -9
    finally:
        if holder is not None:
            holder.proc = None


def run_check(project: Path, logs: Path, *, smoke: bool = True, scenario: Path | None = None, size: str = "540x960",
              exe: Path | None = None, holder=None, say=None) -> dict:
    """Compile + tests (+ Play Mode run). Returns {ran, mode, ok, errors, tests, summary, smoke}.
    holder: object whose .proc gets the running process (so a stop button can kill it) and .stop_flag (Event)."""
    say = say or (lambda *_: None)
    logs.mkdir(parents=True, exist_ok=True)
    install_harness(project)
    tmp = logs / "smoke"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    stopped = lambda: bool(holder is not None and getattr(holder, "stop_flag", None) and holder.stop_flag.is_set())

    if editor_open(project):
        return _live(project, tmp, smoke, scenario, size, say, stopped)

    exe = exe or find_unity(project)
    if not exe:
        return {"ran": False, "mode": "none", "ok": True, "errors": [], "tests": None, "smoke": None,
                "summary": "⚠️ Không tìm thấy Unity đúng phiên bản: bỏ qua compile / test."}
    say("🔧 Unity đang biên dịch và chạy test, chờ mình chút nhé (lần đầu có thể mất 5–15 phút)…")
    log, results = logs / "unity_compile.log", logs / "unity_tests.json"
    log.unlink(missing_ok=True)
    results.unlink(missing_ok=True)
    for attempt in (1, 2):
        proc = subprocess.Popen([str(exe), "-batchmode", "-nographics", "-quit", "-projectPath", str(project), "-logFile",
                                 str(log), "-executeMethod", "ConvertGameStudio.StudioTestHarness.RunAll"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, "CG_TEST_RESULTS": str(results)})
        code = _wait(proc, 45 * 60, holder)
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        # a script file was added/removed since Unity last saw the project: its first compile uses a stale file list
        if attempt == 1 and code != 0 and "error CS2001" in text and not stopped():
            continue
        break
    if "another unity instance is running" in text.lower() or "multiple unity instances" in text.lower():
        return {"ran": False, "mode": "none", "ok": True, "errors": [], "tests": None, "smoke": None,
                "summary": "⚠️ Project đang được một Unity khác mở: bỏ qua compile lần này."}
    # Windows logs use backslashes (Assets\Scripts\X.cs(10,5): error CS…)
    errors = sorted({m.strip() for m in re.findall(r"^(Assets[\\/].*?error CS\d+:.*)$", text, re.M)})
    tests = None
    try:
        tests = json.loads(results.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if tests is not None and code in (0, 2):
        # the harness only runs after a successful compile: errors still in the log come from an earlier pass that
        # Unity redid after refreshing changed files (stale Library cache), not from the final code
        errors = []
    ok = not errors and (code in (0, 2) if tests is not None else code == 0)  # exit 2 = some tests failed
    out = {"ran": True, "mode": "batch", "ok": ok, "errors": errors, "tests": tests, "smoke": None,
           "summary": _summary(ok, errors, tests, "" if errors else f" (exit {code}, xem logs/unity_compile.log)")}
    if ok and smoke and not stopped():
        say("▶️ Đang chơi thử game trong Unity và chụp màn hình…")
        slog = logs / "unity_smoke.log"
        slog.unlink(missing_ok=True)
        env = {**os.environ, "CG_SMOKE_OUT": str(tmp), "CG_SMOKE_SIZE": size}
        if scenario:
            env["CG_SMOKE_SCENARIO"] = str(scenario)
        proc = subprocess.Popen([str(exe), "-batchmode", "-projectPath", str(project), "-logFile", str(slog),
                                 "-executeMethod", "ConvertGameStudio.StudioPlaySmoke.Run"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        _wait(proc, 8 * 60, holder)
        try:
            res = json.loads((tmp / "smoke.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = None
        out["smoke"] = _smoke_result(res, tmp)
    return out


def _live(project: Path, tmp: Path, smoke: bool, scenario: Path | None, size: str, say, stopped) -> dict:
    skip = {"ran": False, "mode": "live", "ok": True, "errors": [], "tests": None, "smoke": None}
    t0 = time.time()
    while not bridge_alive(project):  # the bridge script may still be importing / compiling
        if time.time() - t0 > 90 or stopped():
            return {**skip, "summary": "⚠️ Unity Editor đang mở project nhưng chưa nối được (Editor đang bận, hoặc mở ở Safe Mode "
                                       "do lỗi compile). Bỏ qua kiểm tra lần này: xem Console trong Unity."}
        time.sleep(1)
    say("🔗 Đang test trong Unity Editor đang mở (compile, test, chạy thử)…")
    bdir = project / "Temp" / "cg_bridge"
    rid = uuid.uuid4().hex[:10]
    for old in bdir.glob("response_*.json"):
        old.unlink(missing_ok=True)
    req = {"id": rid, "smoke": bool(smoke), "out": str(tmp), "size": size, "scenario": str(scenario or "")}
    (bdir / "request.tmp").write_text(json.dumps(req), encoding="utf-8")
    (bdir / "request.tmp").replace(bdir / "request.json")
    resp_file = bdir / f"response_{rid}.json"
    t0 = time.time()
    while not resp_file.exists():
        if stopped():
            return {**skip, "summary": "⏹ Đã dừng khi đang test trong Unity Editor."}
        if time.time() - t0 > 20 * 60 or (time.time() - t0 > 60 and not editor_open(project)):
            return {**skip, "summary": "⚠️ Unity Editor không trả kết quả (đã đóng hoặc bị treo). Bỏ qua kiểm tra lần này."}
        time.sleep(0.5)
    time.sleep(0.2)
    resp = json.loads(resp_file.read_text(encoding="utf-8"))
    errors = resp.get("errors") or []
    ok = bool(resp.get("compile_ok"))
    if not ok and not errors:
        errors = ["Compile lỗi (xem Console trong Unity Editor)" + (f": {resp['note']}" if resp.get("note") else "")]
    tests = resp.get("tests")
    return {"ran": True, "mode": "live", "ok": ok, "errors": errors, "tests": tests,
            "summary": _summary(ok, errors, tests) + " · 🔗 trong Editor đang mở",
            "smoke": _smoke_result(resp.get("smoke"), tmp) if ok and smoke else None}


def open_editor(project: Path, exe: Path | None = None) -> str:
    """Open the project in the Unity Editor (detached). Returns a short status text."""
    if editor_open(project):
        return "Project đã mở sẵn trong Unity."
    exe = exe or find_unity(project)
    if not exe:
        raise RuntimeError("Không tìm thấy Unity đúng phiên bản của project")
    install_harness(project)
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(exe), "-projectPath", str(project)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    return "Đang mở Unity…"


def build_targets(exe: Path | None) -> dict:
    """Which players this Unity install can build (Android needs the Android Build Support module)."""
    if not exe:
        return {"windows": False, "android": False}
    engines = Path(exe).parent / "Data" / "PlaybackEngines"
    return {"windows": (engines / "windowsstandalonesupport").is_dir() or os.name == "nt",
            "android": (engines / "AndroidPlayer").is_dir()}


def build_player(project: Path, out_dir: Path, target: str = "windows", *, exe: Path | None = None, name: str = "",
                 package: str = "", version: str = "", holder=None, say=None) -> dict:
    """Build a playable game (Windows .exe or Android .apk) from the project with Unity in batch mode."""
    say = say or (lambda *_: None)
    exe = exe or find_unity(project)
    if not exe:
        return {"ok": False, "errors": ["Không tìm thấy Unity đúng phiên bản của project"]}
    if not build_targets(exe).get(target):
        return {"ok": False, "errors": [f"Unity chưa cài module build cho {target}: mở Unity Hub → Installs → "
                                        f"{Path(exe).parent.parent.name} → Add modules → "
                                        + ("Android Build Support (kèm OpenJDK và Android SDK & NDK)" if target == "android"
                                           else "Windows Build Support")]}
    if editor_open(project):
        return {"ok": False, "errors": ["Project đang mở trong Unity Editor: đóng Unity rồi build lại"]}
    install_harness(project)
    out_dir = Path(out_dir) / target
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9]+", "", name or project.name) or "Game"
    out = out_dir / (f"{safe}.apk" if target == "android" else f"{safe}.exe")
    result, log = out_dir / "build_result.json", out_dir / "unity_build.log"
    env = {**os.environ, "CG_BUILD_TARGET": target, "CG_BUILD_OUT": str(out), "CG_BUILD_RESULT": str(result),
           "CG_BUILD_NAME": name or "", "CG_BUILD_ID": package or "", "CG_BUILD_VERSION": version or ""}
    say(f"📦 Unity đang build bản chơi thử {target} (có thể mất 5–20 phút)…")
    proc = subprocess.Popen([str(exe), "-batchmode", "-quit", "-projectPath", str(project), "-logFile", str(log),
                             "-executeMethod", "ConvertGameStudio.StudioBuild.Run"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    code = _wait(proc, 90 * 60, holder)
    try:
        res = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        errs = sorted({m.strip() for m in re.findall(r"^(Assets[\\/].*?error CS\d+:.*)$", text, re.M)})[:30]
        res = {"ok": False, "errors": errs or [f"Unity thoát với mã {code}; xem {log}"]}
    res["dir"] = str(out_dir)
    res["log"] = str(log)
    return res
