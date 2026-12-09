"""Local web UI + API: `convertgame ui` → http://127.0.0.1:7860

Jobs live in <workspace_root>/<job_id>/ (same layout as the CLI). Any folder there
that already has a manifest.json (e.g. from an earlier CLI run) shows up as a job.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile

mimetypes.add_type("model/gltf-binary", ".glb")  # assembled 3D models open in the browser viewer
from fastapi.responses import FileResponse, HTMLResponse
from starlette.background import BackgroundTask

from . import __version__
from .pack import asset_file, build_ingredients_zip, build_unity_project_zip, build_zip, category, load_manifest

WEB_DIR = Path(__file__).parent / "web"
ALLOWED = {".apk", ".xapk", ".apks", ".apkm", ".obb"}
JOB_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
STAGES = {"[1/5]": 5, "[2/5]": 15, "[3/5]": 25, "unity:": 35, "assetripper: loaded": 60,
          "assetripper: exported": 85, "[4/5]": 90, "[5/5]": 95}


CODE_README = """CodePack, made by ConvertGame
============================

game_digest.md      tóm tắt mọi thứ tool biết về game (scene, prefab + dữ liệu component, code map, asset)
gdd.md              tài liệu thiết kế do AI viết từ game_digest.md (nếu đã tạo)
il2cpp/dump.cs      toàn bộ class/field/method kèm RVA (địa chỉ hàm trong libil2cpp.so)
il2cpp/code_map.md  chỉ code của game (bỏ engine/SDK), dễ đọc
il2cpp/script.json + il2cpp.h + ghidra_ida_scripts/
                    nạp vào Ghidra (ghidra_with_struct.py) hoặc IDA để có tên hàm khi đọc mã máy
il2cpp/stringliteral.json, strings_text.txt   chuỗi chữ trong code (lẫn cả engine/SDK)
csharp_stubs/       script C# do AssetRipper dựng: đủ tên class/field/method, thân hàm rỗng (IL2CPP)

Logic gameplay của game IL2CPP không khôi phục tự động được; dùng GDD + code map để viết lại,
và đọc hàm cụ thể trong Ghidra theo RVA khi cần chi tiết.
Chỉ dùng cho game mà công ty bạn sở hữu quyền.
"""


def create_app(workspace_root: str | Path = "workspace", public_url: str = "http://127.0.0.1:7860") -> FastAPI:
    root = Path(workspace_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    uploads = root / "_uploads"
    running: dict[str, dict] = {}
    lock = threading.Lock()
    app = FastAPI(title="ConvertGame", version=__version__)

    # ---------- helpers ----------
    def ws_of(job_id: str) -> Path:
        if not JOB_ID.match(job_id):
            raise HTTPException(400, "bad job id")
        ws = root / job_id
        if not ws.is_dir():
            raise HTTPException(404, "job not found")
        return ws

    def read_job(ws: Path) -> dict:
        if ws.name in running:
            return dict(running[ws.name])
        job_file = ws / "job.json"
        if not job_file.exists() and (ws / "manifest.json").exists():
            # folder made by the CLI: create job.json once so the list shows name/summary/time
            m = load_manifest(ws)
            save_job({"id": ws.name, "name": Path(m.get("ingest", {}).get("source", ws.name)).name,
                      "state": "done", "progress": 100, "summary": m.get("summary"),
                      "created": (ws / "manifest.json").stat().st_mtime})
        job = json.loads(job_file.read_text(encoding="utf-8")) if job_file.exists() else {}
        mf = ws / "manifest.json"
        if job.get("state") == "done" and mf.exists() and job_file.exists() \
                and mf.stat().st_mtime > job_file.stat().st_mtime + 1:
            job["summary"] = load_manifest(ws).get("summary")  # re-run from the CLI: refresh the counts
            save_job(job)
        job.setdefault("id", ws.name)
        job.setdefault("name", ws.name)
        if "state" not in job:
            job["state"] = "done" if (ws / "manifest.json").exists() else "unknown"
        job.setdefault("progress", 100 if job["state"] == "done" else 0)
        job.setdefault("created", ws.stat().st_mtime)
        return job

    def save_job(job: dict) -> None:
        ws = root / job["id"]
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")

    def start_job(src: Path, display_name: str, cleanup: Path | None = None) -> dict:
        stem = re.sub(r"[^A-Za-z0-9]+", "-", Path(display_name).stem).strip("-").lower()[:30] or "game"
        job_id = f"{stem}-{uuid.uuid4().hex[:6]}"
        job = {"id": job_id, "name": display_name, "state": "running", "progress": 1,
               "stage": "Đang chuẩn bị", "log": [], "created": time.time(), "input": str(src)}
        with lock:
            running[job_id] = job
        save_job(job)

        def log(msg: str) -> None:
            msg = str(msg)
            with lock:
                job["log"].append(msg)
                job["log"] = job["log"][-300:]
                for key, pct in STAGES.items():
                    if msg.strip().startswith(key):
                        job["progress"] = max(job["progress"], pct)
                        job["stage"] = msg.strip()

        def work() -> None:
            from .pipeline import run
            try:
                result = run(src, root / job_id, log=log)
                job.update(state="done", progress=100, stage="Xong", summary=result["summary"])
            except Exception as e:
                job.update(state="error", stage="Lỗi", error=f"{e}")
                job["log"].append(traceback.format_exc())
            finally:
                keep_source(Path(src), root / job_id)
                save_job(job)
                with lock:
                    running.pop(job_id, None)
                if cleanup:
                    shutil.rmtree(cleanup, ignore_errors=True)

        threading.Thread(target=work, daemon=True).start()
        return job

    def keep_source(src: Path, ws: Path) -> None:
        """Keep the uploaded APK/XAPK in the project (source/): re-analysis, app icon and identity need it later.
        The upload folder itself is deleted after the run."""
        try:
            if not src.is_file() or not ws.is_dir():
                return
            dest = ws / "source" / src.name
            dest.parent.mkdir(exist_ok=True)
            if not dest.exists():
                shutil.copyfile(src, dest)
            ing = ws / "ingest.json"
            if ing.exists():
                data = json.loads(ing.read_text(encoding="utf-8"))
                data["source"] = str(dest)
                ing.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError):
            pass

    def project_card(ws: Path) -> dict:
        """Small facts for the home page cards: icon, engine, which stage the project is in."""
        def rj(name):
            try:
                return json.loads((ws / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        fp, ing, brief, st = rj("fingerprint.json"), rj("ingest.json"), rj("brief.json"), rj("build/studio.json")
        app_name = None
        if (ws / "kit.json").exists():
            m = re.search(r'"app_name":\s*"([^"]+)"', (ws / "kit.json").read_text(encoding="utf-8")[:4000])
            app_name = m.group(1) if m else None
        plan = st.get("plan") or []
        stage = "build" if st.get("status", "new") != "new" else "overview" if brief.get("accepted") else \
            "prepare" if (ws / "manifest.json").exists() else "analyze"
        from .refresh import needs_refresh
        same = []  # another project made from the very same package (same SHA-256): no new version was uploaded
        if ing.get("sha256"):
            for other in root.iterdir():
                if other != ws and (other / "ingest.json").is_file():
                    try:
                        if json.loads((other / "ingest.json").read_text(encoding="utf-8")).get("sha256") == ing["sha256"]:
                            same.append(other.name)
                    except (OSError, ValueError):
                        pass
        return {"needs_refresh": needs_refresh(ws), "same_package_as": same, "version": rj("kit.json").get("project", {}).get("bundle_version"),
                "icon": (ws / "output" / "kit" / "app_icon.png").exists(), "engine": fp.get("engine"), "app_name": app_name,
                "engine_version": fp.get("version"), "package": ing.get("package"), "accepted": bool(brief.get("accepted")),
                "stage": stage, "build": {"status": st.get("status", "new"),
                                          "done": sum(t.get("status") in ("done", "skipped") for t in plan),
                                          "total": len(plan)}}

    # ---------- pages ----------
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (WEB_DIR / "index.html").read_text(encoding="utf-8")

    # ---------- jobs ----------
    @app.get("/media/loading-cat.{ext}")
    def loading_cat(ext: str):
        if ext not in {"mp4", "png"}:
            raise HTTPException(status_code=404)
        return FileResponse(WEB_DIR / "media" / f"loading-cat.{ext}",
                            media_type="video/mp4" if ext == "mp4" else "image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/jobs")
    def list_jobs():
        jobs = []
        for ws in root.iterdir():
            if ws.is_dir() and not ws.name.startswith("_") and JOB_ID.match(ws.name) and (
                    (ws / "job.json").exists() or (ws / "manifest.json").exists() or ws.name in running):
                j = read_job(ws)
                j.pop("log", None)
                j.update(project_card(ws))
                jobs.append(j)
        return sorted(jobs, key=lambda j: j.get("created", 0), reverse=True)

    @app.post("/api/jobs")
    async def upload_job(file: UploadFile):
        name = Path(file.filename or "game.apk").name
        if Path(name).suffix.lower() not in ALLOWED:
            raise HTTPException(400, f"Chỉ nhận {', '.join(sorted(ALLOWED))}")
        tmp = uploads / uuid.uuid4().hex
        tmp.mkdir(parents=True, exist_ok=True)
        dest = tmp / name
        with dest.open("wb") as out:
            shutil.copyfileobj(file.file, out, length=1 << 20)
        return start_job(dest, name, cleanup=tmp)

    @app.post("/api/jobs/from-path")
    def path_job(path: str = Body(..., embed=True)):
        src = Path(path.strip().strip('"'))
        if not src.is_file() or src.suffix.lower() not in ALLOWED:
            raise HTTPException(400, "Không tìm thấy file .apk/.xapk/.apks/.apkm/.obb ở đường dẫn này")
        return start_job(src, src.name)

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        ws = ws_of(job_id)
        job = read_job(ws)
        if (ws / "manifest.json").exists() and job["state"] == "done":
            m = load_manifest(ws)
            job.update(summary=m.get("summary"), fingerprint=m.get("fingerprint"),
                       stats=m.get("stats"), errors=m.get("errors", [])[:50],
                       has_unity_project=(ws / "unity_project" / "ExportedProject").is_dir())
        job.update(project_card(ws))
        return job

    @app.get("/api/jobs/{job_id}/assets")
    def job_assets(job_id: str):
        ws = ws_of(job_id)
        if not (ws / "manifest.json").exists():
            return []
        out = []
        for a in load_manifest(ws)["assets"]:
            f = asset_file(ws, a)
            if not f:
                continue
            meta = a.get("meta") or {}
            out.append({
                "id": a["id"], "type": a["type"], "subtype": a.get("subtype"), "origin": a.get("origin"),
                "category": category(a), "name": f.name, "ext": f.suffix.lower(),
                "size": f.stat().st_size, "w": meta.get("w"), "h": meta.get("h"),
                "duration": meta.get("duration"), "container": meta.get("container"),
                "source": a["source"], "path": str(f),
                **{k: meta.get(k) for k in ("pivot", "border", "ppu", "atlas", "texture", "ogg_size", "thumb", "tris",
                                            "materials", "textures",
                                            "ai_description", "label_by", "label_confidence", "frames", "fps")
                   if meta.get(k) is not None},
            })
        return out

    # ---------- labels & AI ----------
    manifest_lock = threading.Lock()
    ai_tasks: dict[str, dict] = {}

    def update_manifest(ws: Path, fn) -> None:
        with manifest_lock:
            data = load_manifest(ws)
            fn(data)
            counts: dict[str, int] = {}
            for a in data["assets"]:
                k = a["type"] if not a.get("subtype") else f"{a['type']}/{a['subtype']}"
                counts[k] = counts.get(k, 0) + 1
            data.setdefault("summary", {})["by_type"] = dict(sorted(counts.items()))
            tmp = ws / "manifest.json.tmp"
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(ws / "manifest.json")

    @app.get("/api/config")
    def config():
        import os

        from .ai import gemini_available
        from .audio import ffmpeg_exe
        from .keys import status
        st = status()
        return {"gemini": gemini_available(), "gemini_model": " → ".join(st["models"]),
                "gemini_keys": st["keys"], "gemini_resting": st["resting"],
                "ffmpeg": bool(ffmpeg_exe()), "version": __version__}

    @app.post("/api/jobs/{job_id}/assets/{asset_id}/label")
    def set_label(job_id: str, asset_id: str, label: str = Body(..., embed=True)):
        if label not in ("bgm", "sfx", "voice", "ui"):
            raise HTTPException(400, "label phải là bgm/sfx/voice/ui")
        ws = ws_of(job_id)
        found = []

        def apply(data):
            for a in data["assets"]:
                if a["id"] == asset_id and a["type"] == "audio":
                    a["subtype"] = label
                    a.setdefault("meta", {}).update(label_by="user", label_confidence=1.0)
                    found.append(a)
        update_manifest(ws, apply)
        if not found:
            raise HTTPException(404, "audio asset not found")
        return {"id": asset_id, "label": label, "category": category(found[0])}

    @app.post("/api/jobs/{job_id}/ai/label-audio")
    def ai_label(job_id: str, overwrite_user: bool = Body(False, embed=True)):
        from .ai import gemini_available, label_audio
        ws = ws_of(job_id)
        if not gemini_available():
            raise HTTPException(400, "Chưa có key Gemini: điền GEMINI_API_KEYS trong .env rồi chạy lại `convertgame ui`")
        if ai_tasks.get(job_id, {}).get("state") == "running":
            return ai_tasks[job_id]
        todo = [a for a in load_manifest(ws)["assets"]
                if a["type"] == "audio" and a.get("subtype") != "middleware" and asset_file(ws, a)
                and (overwrite_user or (a.get("meta") or {}).get("label_by") != "user")]
        task = {"state": "running", "done": 0, "total": len(todo), "changed": 0, "errors": []}
        ai_tasks[job_id] = task

        def work():
            for a in todo:
                meta = a.get("meta") or {}
                src = asset_file(ws, {"path": meta["ogg"]}) if meta.get("ogg") else None
                src = src or asset_file(ws, a)
                try:
                    res = label_audio(src, Path(a["path"]).name, meta.get("duration"))

                    def apply(data, aid=a["id"], res=res):
                        for b in data["assets"]:
                            if b["id"] == aid:
                                if b.get("subtype") != res["label"]:
                                    task["changed"] += 1
                                b["subtype"] = res["label"]
                                b.setdefault("meta", {}).update(
                                    label_by=f"gemini:{res['model']}", label_confidence=res["confidence"],
                                    ai_description=res["description"])
                    update_manifest(ws, apply)
                except Exception as e:
                    from .keys import AllKeysExhausted
                    task["errors"].append(f"{Path(a['path']).name}: {e}")
                    if isinstance(e, AllKeysExhausted) or "HTTP 4" in str(e):
                        break  # every key out of quota, or a request error: stop instead of failing every file
                task["done"] += 1
            task["state"] = "done"

        threading.Thread(target=work, daemon=True).start()
        return task

    # ---------- code & GDD ----------
    gdd_tasks: dict[str, dict] = {}
    DOCS = {"game_digest": "game_digest.md", "gdd": "gdd.md", "code_map": "code/code_map.md",
            "feel": "feel.md", "rules_spec": "rules_spec.md", "kit": "kit.md", "physics": "physics.md", "motion": "motion.md", "audio_feel": "audio_feel.md", "audit": "audit.md"}

    @app.get("/api/jobs/{job_id}/code")
    def code_info(job_id: str):
        from .gdd import available_providers
        ws = ws_of(job_id)
        m = load_manifest(ws) if (ws / "manifest.json").exists() else {}
        gdd = ws / "gdd.md"
        gdd_by = None
        if gdd.exists():
            first = gdd.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
            mm = re.search(r"with (\S+)", first[0]) if first else None
            gdd_by = mm.group(1) if mm else None
        return {
            "code": (m.get("stats") or {}).get("code"),
            "has_dump": (ws / "code" / "dump.cs").exists(),
            "docs": {k: (ws / v).exists() for k, v in DOCS.items()},
            "gdd_by": gdd_by,
            "providers": available_providers(),
            "gdd_task": gdd_tasks.get(job_id, {"state": "idle"}),
        }

    @app.get("/api/jobs/{job_id}/doc/{name}")
    def get_doc(job_id: str, name: str, download: bool = False):
        ws = ws_of(job_id)
        if name not in DOCS or not (ws / DOCS[name]).exists():
            raise HTTPException(404, "document not found")
        f = ws / DOCS[name]
        return FileResponse(f, media_type="text/markdown; charset=utf-8",
                            filename=f"{job_id}_{f.name}" if download else None,
                            content_disposition_type="attachment" if download else "inline")

    @app.post("/api/jobs/{job_id}/digest")
    def rebuild_digest(job_id: str):
        from .digest import build_digest
        p = build_digest(ws_of(job_id))
        return {"size": p.stat().st_size}

    @app.post("/api/jobs/{job_id}/gdd")
    def make_gdd(job_id: str, provider: str | None = Body(None, embed=True)):
        from .gdd import available_providers, write_gdd
        ws = ws_of(job_id)
        if not available_providers():
            raise HTTPException(400, "Chưa có AI: điền GEMINI_API_KEYS hoặc ANTHROPIC_API_KEY trong .env rồi mở lại giao diện")
        if gdd_tasks.get(job_id, {}).get("state") == "running":
            return gdd_tasks[job_id]
        task = {"state": "running", "started": time.time()}
        gdd_tasks[job_id] = task

        def work():
            try:
                write_gdd(ws, provider)
                task.update(state="done")
            except Exception as e:
                task.update(state="error", error=str(e)[:500])
        threading.Thread(target=work, daemon=True).start()
        return task

    @app.get("/api/jobs/{job_id}/code-pack")
    def code_pack(job_id: str):
        ws = ws_of(job_id)
        from .extractors.il2cpp import find_il2cppdumper

        def build(dest: Path):
            import zipfile
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for name in ("game_digest.md", "gdd.md"):
                    if (ws / name).exists():
                        z.write(ws / name, f"CodePack/{name}")
                code = ws / "code"
                if code.is_dir():
                    for f in code.iterdir():
                        if f.is_file():
                            z.write(f, f"CodePack/il2cpp/{f.name}")
                dumper = find_il2cppdumper()
                if dumper:  # Ghidra / IDA import scripts that read script.json + il2cpp.h
                    for f in dumper.parent.glob("*.py"):
                        z.write(f, f"CodePack/il2cpp/ghidra_ida_scripts/{f.name}")
                scripts = ws / "unity_project" / "ExportedProject" / "Assets" / "Scripts"
                if scripts.is_dir():
                    for f in scripts.rglob("*.cs"):
                        z.write(f, f"CodePack/csharp_stubs/{f.relative_to(scripts).as_posix()}")
                z.writestr("CodePack/README.txt", CODE_README)
        stamp = int(max((ws / n).stat().st_mtime for n in ("manifest.json", "gdd.md", "game_digest.md")
                        if (ws / n).exists()))
        dest = cached(ws, f"CodePack_{stamp}.zip", build)
        return FileResponse(dest, filename=f"{job_id}_CodePack.zip")

    # ---------- Rule & Feel ----------
    rf_tasks: dict[str, dict] = {}

    def _json(f: Path):
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    @app.get("/api/jobs/{job_id}/rules")
    def rules_info(job_id: str):
        from .gdd import available_providers
        ws = ws_of(job_id)
        feel = _json(ws / "feel_profile.json")
        if feel:  # keep the payload small for the UI
            for c in feel.get("curves", []):
                c.pop("samples", None)
            for clip in feel.get("clips", []):
                for t in clip.get("tracks", []):
                    t.pop("samples", None)
        videos = []
        for a in sorted((ws / "videos").glob("*/analysis.json")) if (ws / "videos").is_dir() else []:
            d = _json(a)
            videos.append({"dir": a.parent.name, "video": d.get("video"), "summary": d.get("summary"),
                           "pacing": d.get("pacing"), "by": d.get("_generated_by")})
        phys = _json(ws / "physics.json")
        if phys:
            phys = {"settings": phys.get("settings"), "materials": phys.get("materials"), "counts": phys.get("counts"),
                    "profiles": [p for p in phys.get("profiles", []) if p["kind"] != "collider"][:24],
                    "colliders": sum(1 for p in phys.get("profiles", []) if p["kind"] == "collider"),
                    "script_params": phys.get("script_params", [])[:30], "code_fields": phys.get("code_fields", [])[:40],
                    "derived": phys.get("derived")}
        motion = []
        for mf in sorted((ws / "videos").glob("*/motion/motion.json")) if (ws / "videos").is_dir() else []:
            mo = _json(mf) or {}
            motion.append({"dir": mf.parent.parent.name, "meta": mo.get("meta"), "px_per_unit": mo.get("px_per_unit"),
                           "moves": len(mo.get("moves", [])), "patterns": mo.get("patterns", [])[:24]})
        af = _json(ws / "audio_feel.json")
        return {"feel": feel, "physics": phys, "motion": motion, "audio": af,
                "difficulty": _json(ws / "difficulty.json"), "spec": _json(ws / "rules_spec.json"),
                "videos": videos, "providers": available_providers(), "task": rf_tasks.get(job_id, {"state": "idle"}),
                "has_project": (ws / "unity_project" / "ExportedProject").is_dir()}

    @app.post("/api/jobs/{job_id}/rules/rebuild")
    def rules_rebuild(job_id: str):
        from .digest import build_digest
        from .feel import build_feel_profile
        from .levels import export_levels
        from .rules import difficulty_curve
        ws = ws_of(job_id)
        if not (ws / "output" / "levels" / "_index.json").exists():
            export_levels(ws, log=lambda *_: None)
        res = {"feel": build_feel_profile(ws, log=lambda *_: None),
               "difficulty": difficulty_curve(ws, log=lambda *_: None)}
        from .motion import process_videos as motion_videos
        res["motion"] = len(motion_videos(ws, log=lambda *_: None))
        from .audio_feel import build_audio_feel
        res["audio"] = build_audio_feel(ws, log=lambda *_: None)
        build_digest(ws)
        return res

    def _rf_start(job_id: str, label: str, fn):
        if rf_tasks.get(job_id, {}).get("state") == "running":
            raise HTTPException(409, "Đang có một tác vụ AI chạy cho game này")
        task = {"state": "running", "what": label, "started": time.time()}
        rf_tasks[job_id] = task

        def work():
            try:
                fn()
                task["state"] = "done"
            except Exception as e:
                task.update(state="error", error=str(e)[:500])
        threading.Thread(target=work, daemon=True).start()
        return task

    @app.post("/api/jobs/{job_id}/refresh")
    def ingredients_refresh(job_id: str):
        """Run every ingredient step of the current pipeline on an already-extracted project (no APK needed)."""
        from .refresh import refresh_workspace
        ws = ws_of(job_id)
        return _rf_start(job_id, "bổ sung nguyên liệu theo quy trình mới", lambda: refresh_workspace(ws, log=lambda *_: None))

    @app.post("/api/jobs/{job_id}/layerpack")
    def layerpack_run(job_id: str, fbx: bool = Body(True, embed=True)):
        """3D objects as GLB + FBX + per-layer material/lighting data for the layer editor project (layerpack.py)."""
        from .layerpack import build_layerpack
        ws = ws_of(job_id)
        if not (ws / "unity_project" / "ExportedProject").is_dir():
            raise HTTPException(404, "Job này không có Unity project")
        return _rf_start(job_id, "gói lớp reskin (3D GLB + FBX, VFX, 2D/UI, rig)", lambda: build_layerpack(ws, log=lambda *_: None, fbx=fbx))

    @app.get("/api/jobs/{job_id}/layerpack")
    def layerpack_get(job_id: str, download: bool = False):
        ws = ws_of(job_id)
        if download:
            z = ws / "output" / "LayerPack.zip"
            if not z.exists():
                raise HTTPException(404, "Chưa tạo gói lớp")
            return FileResponse(z, filename=f"{job_id}_LayerPack.zip")
        idx = _json(ws / "layerpack" / "index.json")
        from .blender import find_blender
        return {"index": idx, "blender": bool(find_blender()), "task": rf_tasks.get(job_id, {"state": "idle"})}

    @app.post("/api/jobs/{job_id}/layerpack/validate")
    async def layerpack_validate(job_id: str, file: UploadFile = File(...)):
        """Upload a reskinned copy of the layer pack (zip, same layout) → pass/warn/fail report (constraints.py)."""
        import zipfile

        from .constraints import to_markdown, validate
        ws = ws_of(job_id)
        if not (ws / "layerpack" / "index.json").exists():
            raise HTTPException(404, "Chưa tạo gói lớp 3D cho game này")
        tmp = ws / "_reskin_check" / uuid.uuid4().hex[:10]
        tmp.mkdir(parents=True)
        try:
            zf_path = tmp / "upload.zip"
            with zf_path.open("wb") as out:
                shutil.copyfileobj(file.file, out, length=1 << 20)
            dest = tmp / "pack"
            try:
                with zipfile.ZipFile(zf_path) as zf:
                    for n in zf.namelist():
                        target = (dest / n).resolve()
                        if not str(target).startswith(str(dest.resolve())):
                            raise HTTPException(400, "zip chứa đường dẫn không hợp lệ")
                    zf.extractall(dest)
            except zipfile.BadZipFile:
                raise HTTPException(400, "Không phải file zip")
            root = next((p.parent for p in dest.rglob("objects") if p.is_dir()), dest)
            rep = validate(ws / "layerpack", root)
            (ws / "output").mkdir(exist_ok=True)
            (ws / "output" / "reskin_check.md").write_text(to_markdown(rep), encoding="utf-8")
            return rep
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @app.post("/api/jobs/{job_id}/rules/spec")
    def rules_spec_run(job_id: str, provider: str | None = Body(None, embed=True)):
        from .rules import rule_spec
        ws = ws_of(job_id)
        return _rf_start(job_id, "rule spec", lambda: rule_spec(ws, provider))

    @app.post("/api/jobs/{job_id}/video")
    async def video_run(job_id: str, file: UploadFile = File(...), provider: str = Form("")):
        from .video import analyse_video
        ws = ws_of(job_id)
        name = Path(file.filename or "gameplay.mp4").name
        if Path(name).suffix.lower() not in (".mp4", ".mov", ".webm", ".mkv", ".avi"):
            raise HTTPException(400, "Chỉ nhận video mp4/mov/webm/mkv/avi")
        dest = ws / "videos" / "_uploads" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as out:
            shutil.copyfileobj(file.file, out, length=1 << 20)
        def work():
            from .screens import build_ui_reference, extract_screens, label_screens, locate_elements
            analyse_video(ws, dest, provider or None, log=lambda *_: None)
            vdir = ws / "videos" / dest.stem  # reference screens for the build team (UI must match the original)
            extract_screens(dest, vdir, log=lambda *_: None)
            label_screens(ws, vdir, provider or None, log=lambda *_: None)
            build_ui_reference(ws)
            locate_elements(ws, log=lambda *_: None)
            from .motion import process_videos as motion_videos
            motion_videos(ws, log=lambda *_: None)
        return _rf_start(job_id, f"video {name}", work)

    @app.get("/api/jobs/{job_id}/screens")
    def screens_get(job_id: str):
        return _json(ws_of(job_id) / "ui_reference.json") or {"screens": []}

    @app.post("/api/jobs/{job_id}/screens/rebuild")
    def screens_rebuild(job_id: str):
        from .screens import process_videos
        ws = ws_of(job_id)
        return _rf_start(job_id, "tách màn hình từ video", lambda: process_videos(ws, log=lambda *_: None))

    @app.get("/api/jobs/{job_id}/video/{vdir}/doc")
    def video_doc(job_id: str, vdir: str):
        ws = ws_of(job_id)
        if not JOB_ID.match(vdir):
            raise HTTPException(400, "bad name")
        f = ws / "videos" / vdir / "analysis.md"
        if not f.exists():
            raise HTTPException(404, "not found")
        return FileResponse(f, media_type="text/markdown; charset=utf-8")

    @app.get("/api/jobs/{job_id}/out/{path:path}")
    def out_file(job_id: str, path: str):
        """Files under output/ (feel plots, difficulty chart) or videos/ (frames)."""
        ws = ws_of(job_id)
        for base in (ws / "output", ws / "videos"):
            target = (base / path).resolve()
            if base.resolve() in target.parents and target.is_file():
                return FileResponse(target)
        raise HTTPException(404, "not found")

    # ---------- Game kit (what else a remake needs + what is missing) ----------
    @app.get("/api/jobs/{job_id}/kit")
    def kit_info(job_id: str):
        ws = ws_of(job_id)
        if not (ws / "kit.json").exists():
            from .kit import build_kit
            build_kit(ws, log=lambda *_: None)
        kit = _json(ws / "kit.json")
        from .kit import live_checklist
        kit["checklist"] = live_checklist(ws, kit)  # rule spec, video, GDD… made after the kit count now
        if kit.get("localization"):
            kit["localization"].pop("table", None)  # big; the CSV is downloadable
        return kit

    @app.post("/api/jobs/{job_id}/kit/rebuild")
    def kit_rebuild(job_id: str):
        from .digest import build_digest
        from .kit import build_kit
        ws = ws_of(job_id)
        res = build_kit(ws, log=lambda *_: None)
        build_digest(ws)
        return res

    @app.post("/api/pick-folder")
    def pick_folder(start: str = Body("", embed=True)):
        """Native 'choose folder' dialog on this machine (the UI runs locally)."""
        import subprocess
        import sys
        code = ("import sys, tkinter\nfrom tkinter import filedialog\nr = tkinter.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
                "p = filedialog.askdirectory(initialdir=sys.argv[1] or None, title='Chọn thư mục chứa project Unity')\n"
                "sys.stdout.buffer.write(p.encode('utf-8'))")
        start_dir = start if start and Path(start).is_dir() else ""
        try:
            out = subprocess.run([sys.executable, "-c", code, start_dir], capture_output=True, timeout=600)
        except Exception as e:
            raise HTTPException(500, f"Không mở được hộp chọn thư mục: {e}")
        path = out.stdout.decode("utf-8", "replace").strip()
        return {"path": str(Path(path)) if path else ""}

    # ---------- Overview + producer brief (stage 2 → 3) ----------
    @app.get("/api/jobs/{job_id}/overview")
    def overview_get(job_id: str):
        from .brief import overview
        return overview(ws_of(job_id))

    @app.post("/api/jobs/{job_id}/brief")
    def brief_save(job_id: str, brief: dict = Body(..., embed=True), gdd: str | None = Body(None, embed=True)):
        from .brief import save_brief, save_gdd
        ws = ws_of(job_id)
        if gdd is not None:
            save_gdd(ws, gdd)
        return save_brief(ws, brief)

    @app.post("/api/jobs/{job_id}/brief/accept")
    def brief_accept(job_id: str, brief: dict = Body(..., embed=True), gdd: str | None = Body(None, embed=True),
                     project_dir: str | None = Body(None, embed=True)):
        from .brief import save_brief, save_gdd, write_brief_md
        from .studio import StudioError
        ws = ws_of(job_id)
        if project_dir and project_dir.strip():  # where the Unity project will live (validated before anything is saved)
            try:
                studio_of(job_id).set_project_dir(project_dir)
            except StudioError as e:
                raise HTTPException(409, str(e))
        if gdd is not None:
            save_gdd(ws, gdd)
        b = save_brief(ws, {**brief, "accepted": True, "accepted_at": time.time()})
        write_brief_md(ws, b)
        s = studio_of(job_id)
        started = False
        if s.state.get("status") == "new" and not (s.thread and s.thread.is_alive()):
            try:
                s.start(b.get("goal", ""))
                started = True
            except StudioError as e:
                raise HTTPException(409, str(e))
        else:
            s.message("Producer vừa cập nhật brief (Docs/ConvertGame/brief.md): đọc lại và làm theo bản mới.")
            if s.project.is_dir():
                s._sync_docs()
        return {"ok": True, "started": started}

    # ---------- Game Studio: Claude Code (dev) + ChatGPT (PM/reviewer) + human (producer) ----------
    def studio_of(job_id: str):
        from .studio import get_studio
        return get_studio(ws_of(job_id))

    def studio_call(fn):
        from .studio import StudioError
        try:
            fn()
        except StudioError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/jobs/{job_id}/studio")
    def studio_get(job_id: str, since: int = 0):
        return studio_of(job_id).snapshot(since)

    @app.post("/api/jobs/{job_id}/studio/start")
    def studio_start(job_id: str, goal: str = Body("", embed=True), settings: dict = Body(None, embed=True)):
        s = studio_of(job_id)
        studio_call(lambda: s.start(goal, settings))
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/studio/{action}")
    def studio_action(job_id: str, action: str, text: str = Body("", embed=True), decision_id: str = Body("", embed=True),
                      choice: str = Body("", embed=True), settings: dict = Body(None, embed=True)):
        s = studio_of(job_id)
        if action == "location":
            from .studio import StudioError
            try:
                return {"ok": True, "project_dir": str(s.set_project_dir(text))}
            except StudioError as e:
                raise HTTPException(409, str(e))
        if action == "build":
            from .studio import StudioError
            try:
                s.build_game(text)
                return {"ok": True}
            except StudioError as e:
                raise HTTPException(409, str(e))
        if action == "open-unity":
            from .studio import StudioError
            try:
                return {"ok": True, "message": s.open_in_unity()}
            except StudioError as e:
                raise HTTPException(409, str(e))
        acts = {"resume": s.resume, "pause": s.pause, "stop": s.stop, "reset": s.reset,
                "visual-reconstruction": s.queue_visual_reconstruction,
                "batch-remaining": s.batch_remaining_tasks,
                "retry-assets": s.retry_failed_assets,
                "message": lambda: s.message(text), "answer": lambda: s.answer(decision_id, choice, text)}
        if action == "settings":
            s.state["settings"].update({k: v for k, v in (settings or {}).items() if k in s.state["settings"]})
            s._save()
            return {"ok": True}
        if action not in acts:
            raise HTTPException(404, "unknown action")
        if action == "message" and not text.strip():
            raise HTTPException(400, "empty message")
        studio_call(acts[action])
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/shot/{name}")
    def studio_shot(job_id: str, name: str):
        """Screenshot taken by the Play Mode smoke run (build/shots/)."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]+\.png", name):
            raise HTTPException(400, "bad name")
        f = ws_of(job_id) / "build" / "shots" / name
        if not f.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(f)

    @app.post("/api/jobs/{job_id}/studio-open")
    def studio_open(job_id: str):
        import os
        p = studio_of(job_id).project
        if not p.is_dir():
            raise HTTPException(404, "Project chưa được tạo")
        if hasattr(os, "startfile"):
            os.startfile(str(p))
        return {"path": str(p)}

    # ---------- NodeCanvas (image → clean game assets) ----------
    nc_state: dict = {"bridge": None, "login_error": None}
    nc_tasks: dict[str, dict] = {}

    def bridge():
        if nc_state["bridge"] is None:
            from .nodecanvas import NodeCanvasBridge
            from .nodecanvas import get_bridge
            nc_state["bridge"] = get_bridge(callback_url=f"{public_url.rstrip('/')}/nodecanvas/callback")
        return nc_state["bridge"]

    def nc_available() -> bool:
        import importlib.util
        return importlib.util.find_spec("mcp") is not None

    @app.get("/api/nodecanvas/status")
    def nc_status():
        if not nc_available():
            return {"available": False}
        from .nodecanvas import AUTH_FILE, SERVER
        b = bridge()
        return {"available": True, "server": SERVER, "signed_in": AUTH_FILE.exists() and bool(
            json.loads(AUTH_FILE.read_text(encoding="utf-8") or "{}").get("tokens")),
                "auth_url": b.auth_url if b else None, "login_error": nc_state["login_error"],
                "user": nc_state.get("user")}

    @app.post("/api/nodecanvas/login")
    def nc_login():
        if not nc_available():
            raise HTTPException(400, "Thiếu gói mcp: chạy `uv sync --extra nodecanvas`")
        b = bridge()
        nc_state["login_error"] = None

        def work():
            try:
                nc_state["user"] = b.call("whoami", {}, timeout=60)
            except Exception as e:
                nc_state["login_error"] = str(e)[:300]
        threading.Thread(target=work, daemon=True).start()
        for _ in range(40):  # give the OAuth handshake a moment to produce the sign-in URL
            if b.auth_url or nc_state.get("user") or nc_state["login_error"]:
                break
            time.sleep(0.25)
        return {"auth_url": b.auth_url, "user": nc_state.get("user"), "error": nc_state["login_error"]}

    @app.get("/nodecanvas/callback", response_class=HTMLResponse)
    def nc_callback(code: str = "", state: str | None = None, error: str | None = None):
        if error or not code:
            msg, ok = f"Đăng nhập thất bại: {error or 'không có mã'}", False
        else:
            ok = bridge().complete_auth(code, state)
            msg = "Đăng nhập NodeCanvas xong. Bạn có thể đóng tab này và quay lại ConvertGame." if ok \
                else "Phiên đăng nhập đã hết hạn, hãy bấm Đăng nhập lại trong ConvertGame."
        return f"""<!doctype html><meta charset="utf-8"><title>ConvertGame · NodeCanvas</title>
<body style="font:16px system-ui;display:flex;align-items:center;justify-content:center;height:90vh;background:#fff7fb">
<div style="text-align:center"><div style="font-size:64px">{'🐱✨' if ok else '😿'}</div><p>{msg}</p></div>
<script>setTimeout(()=>window.close(),2500)</script></body>"""

    @app.post("/api/nodecanvas/logout")
    def nc_logout():
        if nc_available():
            from .nodecanvas import AUTH_FILE
            AUTH_FILE.unlink(missing_ok=True)
        nc_state.update(user=None, login_error=None)
        return {"signed_in": False}

    @app.get("/api/jobs/{job_id}/nodecanvas")
    def nc_job(job_id: str):
        ws = ws_of(job_id)
        f = ws / "nodecanvas.json"
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"runs": []}
        data["task"] = nc_tasks.get(job_id, {"state": "idle"})
        return data

    @app.post("/api/jobs/{job_id}/nodecanvas")
    async def nc_run(job_id: str, file: UploadFile | None = File(None), asset_id: str = Form(""),
                     hint: str = Form(""), detail: str = Form("whole"), provider: str = Form("codex"),
                     generate: bool = Form(True)):
        """Start image → asset for an uploaded screenshot (`file`) or an extracted texture/sprite (`asset_id`)."""
        ws = ws_of(job_id)
        if nc_tasks.get(job_id, {}).get("state") == "running":
            raise HTTPException(409, "Đang có một lượt NodeCanvas chạy cho game này")
        if detail not in ("whole", "pieces", "parts"):
            raise HTTPException(400, "detail phải là whole/pieces/parts")
        if file is not None and file.filename:
            name = Path(file.filename).name
            if Path(name).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                raise HTTPException(400, "Chỉ nhận ảnh PNG/JPG/WebP")
            src = ws / "screenshots" / name
            src.parent.mkdir(parents=True, exist_ok=True)
            with src.open("wb") as out:
                shutil.copyfileobj(file.file, out)
        elif asset_id:
            src = find_asset(ws, asset_id)
        else:
            raise HTTPException(400, "Chọn một ảnh hoặc tải ảnh chụp màn hình lên")
        if src.stat().st_size > 25 * 1024 * 1024:
            raise HTTPException(400, "Ảnh lớn hơn 25 MB")
        b = bridge()
        task = {"state": "running", "image": src.name, "log": [], "started": time.time()}
        nc_tasks[job_id] = task

        def work():
            from .nodecanvas import regenerate_from_image
            try:
                regenerate_from_image(b, ws, src, hint=hint, detail=detail, provider=provider, generate=generate,
                                      log=lambda m: task["log"].append(str(m)))
                task["state"] = "done"
            except Exception as e:
                task.update(state="error", error=str(e)[:500])
        threading.Thread(target=work, daemon=True).start()
        return task

    @app.get("/api/jobs/{job_id}/ai/status")
    def ai_status(job_id: str):
        ws_of(job_id)
        return ai_tasks.get(job_id, {"state": "idle"})

    def find_asset(ws: Path, asset_id: str) -> Path:
        for a in load_manifest(ws)["assets"]:
            if a["id"] == asset_id:
                f = asset_file(ws, a)
                if f:
                    return f
        raise HTTPException(404, "asset not found")

    @app.get("/api/jobs/{job_id}/file/{asset_id}")
    def get_file(job_id: str, asset_id: str, download: bool = False):
        f = find_asset(ws_of(job_id), asset_id)
        return FileResponse(f, filename=f.name if download else None,
                            content_disposition_type="attachment" if download else "inline")

    # ---------- downloads ----------
    build_locks: dict[str, threading.Lock] = {}

    def cached(ws: Path, name: str, builder) -> Path:
        """Build a zip once; concurrent requests wait, and readers never see a half-written file."""
        dest = ws / "_downloads" / name
        with lock:
            blk = build_locks.setdefault(str(dest), threading.Lock())
        with blk:
            src_mtime = (ws / "manifest.json").stat().st_mtime
            if not dest.exists() or dest.stat().st_mtime < src_mtime:
                tmp = dest.with_suffix(f".{uuid.uuid4().hex[:6]}.part")
                try:
                    builder(tmp)
                    tmp.replace(dest)
                finally:
                    tmp.unlink(missing_ok=True)
        return dest

    def audio_fmt(value: str | None) -> str:
        return "wav" if (value or "").lower() == "wav" else "ogg"

    @app.get("/api/jobs/{job_id}/pack")
    def download_pack(job_id: str, categories: str | None = None, audio: str | None = None):
        ws = ws_of(job_id)
        fmt = audio_fmt(audio)
        cats = set(categories.split(",")) if categories else None
        tag = "all" if not cats else "-".join(sorted(cats))
        dest = cached(ws, f"GamePack_{tag}_{fmt}.zip",
                      lambda d: build_zip(ws, d, categories=cats, audio_format=fmt))
        return FileResponse(dest, filename=f"{job_id}_GamePack_{tag}.zip")

    @app.get("/api/jobs/{job_id}/ingredients-pack")
    def download_ingredients(job_id: str):
        ws = ws_of(job_id)
        dest = ws / "_downloads" / f"ingredients_{uuid.uuid4().hex}.zip"
        try:
            build_ingredients_zip(ws, dest)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        return FileResponse(dest, media_type="application/zip",
                            filename=f"{job_id}_Ingredients.zip",
                            background=BackgroundTask(dest.unlink, missing_ok=True))

    @app.post("/api/jobs/{job_id}/zip")
    def download_selected(job_id: str, ids: list[str] = Body(..., embed=True),
                          audio: str = Body("ogg", embed=True)):
        ws = ws_of(job_id)
        if not ids:
            raise HTTPException(400, "Chưa chọn asset nào")
        fmt = audio_fmt(audio)
        key = hashlib.sha1((",".join(sorted(ids)) + fmt).encode()).hexdigest()[:10]
        dest = cached(ws, f"selected_{key}.zip", lambda d: build_zip(ws, d, ids=set(ids), audio_format=fmt))
        return FileResponse(dest, filename=f"{job_id}_selected_{len(ids)}.zip")

    @app.get("/api/jobs/{job_id}/unity-project")
    def download_unity(job_id: str):
        ws = ws_of(job_id)
        if not (ws / "unity_project" / "ExportedProject").is_dir():
            raise HTTPException(404, "Job này không có Unity project")
        dest = cached(ws, "UnityProject.zip", lambda d: build_unity_project_zip(ws, d))
        return FileResponse(dest, filename=f"{job_id}_UnityProject.zip")

    @app.get("/api/jobs/{job_id}/manifest")
    def download_manifest(job_id: str):
        ws = ws_of(job_id)
        return FileResponse(ws / "manifest.json", filename=f"{job_id}_manifest.json")

    @app.post("/api/jobs/{job_id}/open-folder")
    def open_folder(job_id: str, what: str = Body("output", embed=True)):
        """Open the output folder in the OS file manager (local use only)."""
        import os
        import subprocess
        import sys
        ws = ws_of(job_id)
        target = {"output": ws / "output", "unity": ws / "unity_project" / "ExportedProject",
                  "build": ws / "build" / "out", "workspace": ws}.get(what, ws)
        if not target.exists():
            raise HTTPException(404, "folder not found")
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606 (local desktop helper)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"opened": str(target)}

    return app
