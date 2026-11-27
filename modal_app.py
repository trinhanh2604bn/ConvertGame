"""Host ConvertGame on Modal.

Two ways to use it:

1. From your machine (best for big APKs):
       modal run modal_app.py --apk path/to/game.apk
   uploads the APK to a Modal Volume, runs the pipeline in the cloud and downloads
   the result zip into ./workspace/.

2. As a private web API (deployed with `modal deploy modal_app.py`), protected by
   Modal proxy auth: every request needs the headers
       Modal-Key: <token id>     Modal-Secret: <token secret>
   Endpoints:
       POST /jobs                 multipart upload field "file"  → {"job_id": ...}
       GET  /jobs/{id}            status + summary
       GET  /jobs/{id}/download   result zip
       GET  /jobs/{id}/view/report.html   HTML report (open in a browser that sends the headers)
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import modal

APP_NAME = "convertgame"
DATA = Path("/data")

app = modal.App(APP_NAME)
volume = modal.Volume.from_name("convertgame-data", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("wget", "ca-certificates", "xz-utils", "libicu-dev", "ffmpeg", "unzip")
    # .NET 6 runtime + Il2CppDumper 6.7.46 (IL2CPP code dump)
    .run_commands(
        "wget -q https://dot.net/v1/dotnet-install.sh -O /tmp/dotnet-install.sh "
        "&& bash /tmp/dotnet-install.sh --runtime dotnet --channel 6.0 --install-dir /usr/share/dotnet "
        "&& ln -sf /usr/share/dotnet/dotnet /usr/local/bin/dotnet",
        "mkdir -p /opt/il2cppdumper && cd /opt/il2cppdumper "
        "&& wget -q https://github.com/Perfare/Il2CppDumper/releases/download/v6.7.46/Il2CppDumper-net6-v6.7.46.zip "
        "&& unzip -q Il2CppDumper-net6-v6.7.46.zip && rm Il2CppDumper-net6-v6.7.46.zip",
    )
    .env({"IL2CPPDUMPER_DLL": "/opt/il2cppdumper/Il2CppDumper.dll", "DOTNET_ROOT": "/usr/share/dotnet"})
    # AssetRipper 2.0.0 (headless web server, driven by convertgame.extractors.assetripper)
    .run_commands(
        "mkdir -p /opt/assetripper && cd /opt/assetripper && "
        "wget -q https://github.com/AssetRipper/AssetRipper/releases/download/2.0.0/AssetRipper_linux_x64.tar.xz "
        "&& tar xJf AssetRipper_linux_x64.tar.xz && rm AssetRipper_linux_x64.tar.xz "
        "&& chmod +x /opt/assetripper/AssetRipper.GUI.Free"
    )
    .env({"ASSETRIPPER_EXE": "/opt/assetripper/AssetRipper.GUI.Free"})
    # vgmstream for Wwise/FMOD/CRI audio; optional, the pipeline works without it
    .run_commands(
        "mkdir -p /opt/vgmstream && cd /opt/vgmstream && "
        "(wget -q https://github.com/vgmstream/vgmstream/releases/latest/download/vgmstream-linux-cli.tar.gz "
        "&& tar xzf vgmstream-linux-cli.tar.gz && chmod +x vgmstream-cli "
        "&& ln -sf /opt/vgmstream/vgmstream-cli /usr/local/bin/vgmstream-cli) || echo 'vgmstream skipped'"
    )
    .pip_install("UnityPy>=1.20", "Pillow>=10", "fastapi[standard]>=0.110", "anthropic>=1.0", "mcp>=1.10")
    .add_local_python_source("convertgame")
)


def _job_dir(job_id: str) -> Path:
    return DATA / "jobs" / job_id


def _write_status(job_id: str, **fields) -> None:
    d = _job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "status.json"
    status = json.loads(path.read_text()) if path.exists() else {}
    status.update(fields, updated=time.time())
    path.write_text(json.dumps(status, ensure_ascii=False, indent=2))
    volume.commit()


@app.function(image=image, volumes={str(DATA): volume}, cpu=4, memory=8192, timeout=60 * 60)
def convert(job_id: str, filename: str) -> dict:
    from convertgame.pipeline import run

    volume.reload()
    src = DATA / "uploads" / job_id / filename
    _write_status(job_id, state="running", input=filename)
    lines: list[str] = []
    try:
        result = run(src, _job_dir(job_id) / "result", make_zip=True,
                     log=lambda m: (lines.append(str(m)), print(m)))
        _write_status(job_id, state="done", summary=result["summary"], log=lines[-200:])
        return {"job_id": job_id, "summary": result["summary"]}
    except Exception as e:
        _write_status(job_id, state="error", error=repr(e), log=lines[-200:])
        raise


@app.function(image=image, volumes={str(DATA): volume}, timeout=15 * 60)
@modal.asgi_app(requires_proxy_auth=True)
def web():
    import shutil

    from fastapi import FastAPI, HTTPException, UploadFile
    from fastapi.responses import FileResponse

    api = FastAPI(title="ConvertGame")
    allowed = {".apk", ".xapk", ".apks", ".apkm", ".obb"}

    @api.post("/jobs")
    async def create_job(file: UploadFile):
        name = Path(file.filename or "input.apk").name
        if Path(name).suffix.lower() not in allowed:
            raise HTTPException(400, f"unsupported file type: {name}")
        job_id = uuid.uuid4().hex[:12]
        dest = DATA / "uploads" / job_id / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as out:
            shutil.copyfileobj(file.file, out, length=1 << 20)
        _write_status(job_id, state="queued", input=name)
        convert.spawn(job_id, name)
        return {"job_id": job_id}

    @api.get("/jobs/{job_id}")
    def job_status(job_id: str):
        volume.reload()
        path = _job_dir(_clean(job_id)) / "status.json"
        if not path.exists():
            raise HTTPException(404, "job not found")
        return json.loads(path.read_text())

    @api.get("/jobs/{job_id}/download")
    def download(job_id: str):
        volume.reload()
        z = _job_dir(_clean(job_id)) / "result.zip"
        if not z.exists():
            raise HTTPException(404, "result not ready")
        return FileResponse(z, filename=f"convertgame_{job_id}.zip")

    @api.get("/jobs/{job_id}/view/{path:path}")
    def view(job_id: str, path: str):
        volume.reload()
        base = (_job_dir(_clean(job_id)) / "result").resolve()
        target = (base / path).resolve()
        if base not in target.parents or not target.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(target)

    def _clean(job_id: str) -> str:
        if not job_id.isalnum():
            raise HTTPException(400, "bad job id")
        return job_id

    return api


@app.local_entrypoint()
def main(apk: str, out: str = "workspace"):
    src = Path(apk)
    job_id = uuid.uuid4().hex[:12]
    print(f"uploading {src.name} ({src.stat().st_size / 1e6:.1f} MB) as job {job_id}")
    with volume.batch_upload() as batch:
        batch.put_file(str(src), f"/uploads/{job_id}/{src.name}")
    result = convert.remote(job_id, src.name)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    local_zip = Path(out) / f"{src.stem}_{job_id}.zip"
    local_zip.parent.mkdir(parents=True, exist_ok=True)
    with local_zip.open("wb") as f:
        for chunk in volume.read_file(f"jobs/{job_id}/result.zip"):
            f.write(chunk)
    print(f"saved {local_zip}")
