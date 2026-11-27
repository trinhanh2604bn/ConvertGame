"""Rebuild a Unity project (scenes, prefabs, animations, script stubs) with AssetRipper.

AssetRipper 2.x has no CLI exporter; it runs a local web server. We start it
headless on a free port, drive its HTTP API (Reset → LoadFolder → Export/UnityProject),
then shut it down.

Executable lookup order: $ASSETRIPPER_EXE, tools/assetripper/AssetRipper.GUI.Free[.exe],
/opt/assetripper/AssetRipper.GUI.Free (Modal image), PATH.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from ..manifest import Asset, Manifest

EXE_NAMES = ("AssetRipper.GUI.Free.exe", "AssetRipper.GUI.Free")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def find_assetripper() -> Path | None:
    env = os.environ.get("ASSETRIPPER_EXE")
    if env and Path(env).is_file():
        return Path(env)
    for base in (PROJECT_ROOT / "tools" / "assetripper", Path("/opt/assetripper")):
        for name in EXE_NAMES:
            if (base / name).is_file():
                return base / name
    for name in EXE_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # AssetRipper answers POSTs with 302 → treat as done
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _post(base: str, path: str, form: dict | None = None, timeout: float = 3600) -> int:
    data = urllib.parse.urlencode(form or {}).encode()
    req = urllib.request.Request(base + path, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:  # 302 surfaces here because redirects are disabled
        if e.code in (301, 302, 303):
            return e.code
        raise


def _wait_ready(base: str, proc: subprocess.Popen, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"AssetRipper exited early (code {proc.returncode})")
        try:
            with urllib.request.urlopen(base + "/", timeout=2):
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    raise TimeoutError("AssetRipper did not start in time")


def export_unity_project(input_dir: Path, out_dir: Path, exe: Path | None = None, log=print) -> Path:
    """Run AssetRipper on `input_dir` and write the project to `out_dir`. Returns ExportedProject dir."""
    exe = exe or find_assetripper()
    if not exe:
        raise FileNotFoundError("AssetRipper not found (set ASSETRIPPER_EXE or put it in tools/assetripper)")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    log_file = out_dir.parent / "assetripper.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("w", encoding="utf-8", errors="replace") as lf:
        proc = subprocess.Popen([str(exe), "--headless", "--port", str(port)], cwd=exe.parent,
                                stdout=lf, stderr=subprocess.STDOUT)
        try:
            _wait_ready(base, proc)
            _post(base, "/Reset")
            t = time.time()
            _post(base, "/LoadFolder", {"Path": str(input_dir.resolve())})
            log(f"assetripper: loaded in {time.time() - t:.0f}s")
            t = time.time()
            _post(base, "/Export/UnityProject", {"Path": str(out_dir.resolve())})
            log(f"assetripper: exported in {time.time() - t:.0f}s")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
    project = out_dir / "ExportedProject"
    if not (project / "Assets").is_dir():
        raise RuntimeError(f"AssetRipper produced no project; see {log_file}")
    return project


def extract_with_assetripper(root: Path, manifest: Manifest, log=print) -> dict:
    exe = find_assetripper()
    if not exe:
        log("assetripper: not installed, skipping scene/prefab rebuild")
        return {"skipped": "not installed"}
    out_dir = manifest.workspace / "unity_project"
    project = export_unity_project(root, out_dir, exe, log=log)
    assets_dir = project / "Assets"

    ext_counts = Counter(p.suffix.lower() for p in assets_dir.rglob("*") if p.is_file() and p.suffix != ".meta")
    # Record the structural pieces in the manifest (individual textures/audio are already listed by UnityPy)
    kinds = {".unity": ("scene", None), ".prefab": ("prefab", None), ".anim": ("animation", "unity_clip_yaml"),
             ".controller": ("animation", "animator_controller")}
    for p in sorted(assets_dir.rglob("*")):
        kind = kinds.get(p.suffix.lower())
        if kind:
            manifest.add(Asset(kind[0], p.relative_to(manifest.workspace).as_posix(), "assetripper",
                               subtype=kind[1], meta={"root": "workspace"}))
    stats = {
        "project": project.relative_to(manifest.workspace).as_posix(),
        "files_by_ext": dict(ext_counts.most_common()),
        "scenes": ext_counts.get(".unity", 0),
        "prefabs": ext_counts.get(".prefab", 0),
        "scripts": ext_counts.get(".cs", 0),
    }
    log(f"assetripper: {stats['scenes']} scenes, {stats['prefabs']} prefabs, {stats['scripts']} scripts")
    return stats
