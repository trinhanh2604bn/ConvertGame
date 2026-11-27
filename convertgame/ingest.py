"""Unpack APK / XAPK / APKS / APKM (+ OBB) into one merged file tree."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from dataclasses import dataclass, field, asdict
from pathlib import Path, PurePosixPath

CONTAINER_EXTS = {".xapk", ".apks", ".apkm"}
APK_EXTS = {".apk"}
OBB_EXTS = {".obb"}


@dataclass
class IngestResult:
    source: str
    root: str  # merged extracted tree
    package: str | None = None
    parts: list[str] = field(default_factory=list)
    file_count: int = 0
    sha256: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


SPLIT_SKIP = {"AndroidManifest.xml", "resources.arsc"}


def _safe_extract(zf: zipfile.ZipFile, dest: Path, keep_existing: bool = False) -> int:
    """Extract a zip without allowing paths to escape `dest` (zip-slip).
    keep_existing: split APK → don't overwrite the base APK's manifest / resource table."""
    dest = dest.resolve()
    count = 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        name = PurePosixPath(info.filename.replace("\\", "/"))
        if name.is_absolute() or ".." in name.parts:
            continue
        if keep_existing and (str(name) in SPLIT_SKIP or name.parts[0] == "META-INF")                 and (dest / Path(*name.parts)).exists():
            continue
        target = (dest / Path(*name.parts)).resolve()
        if dest not in target.parents:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, target.open("wb") as out:
            shutil.copyfileobj(src, out)
        count += 1
    return count


def _read_package_from_manifest_json(container: zipfile.ZipFile) -> str | None:
    # XAPK ships a plain-text manifest.json with the package name.
    try:
        data = json.loads(container.read("manifest.json"))
        return data.get("package_name") or data.get("package")
    except Exception:
        return None


def ingest(input_path: str | Path, workspace: str | Path) -> IngestResult:
    """Unpack `input_path` into `<workspace>/extracted` and return a summary."""
    src = Path(input_path)
    ws = Path(workspace)
    root = ws / "extracted"
    root.mkdir(parents=True, exist_ok=True)
    result = IngestResult(source=str(src), root=str(root), sha256=sha256_file(src))

    ext = src.suffix.lower()
    if ext in OBB_EXTS:
        _ingest_obb(src, root, result)
    elif ext in CONTAINER_EXTS:
        staging = ws / "_parts"
        with zipfile.ZipFile(src) as zf:
            result.package = _read_package_from_manifest_json(zf)
            _safe_extract(zf, staging)
        # base APK first: split APKs (config.arm64_v8a.apk…) carry their own AndroidManifest.xml, which must
        # not overwrite the base one
        parts = sorted(staging.rglob("*"), key=lambda p: ("config." in p.name.lower() or "split" in p.name.lower(), p.name))
        for part in parts:
            if part.suffix.lower() in APK_EXTS:
                with zipfile.ZipFile(part) as zf:
                    result.file_count += _safe_extract(zf, root, keep_existing=bool(result.parts))
                result.parts.append(part.name)
            elif part.suffix.lower() in OBB_EXTS:
                _ingest_obb(part, root, result)
        shutil.rmtree(staging, ignore_errors=True)
    elif ext in APK_EXTS or zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as zf:
            result.file_count += _safe_extract(zf, root)
        result.parts.append(src.name)
    else:
        raise ValueError(f"Unsupported input: {src}")

    (ws / "ingest.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    return result


def _ingest_obb(obb: Path, root: Path, result: IngestResult) -> None:
    # Most OBBs are plain zips (Unity split binary uses assets/bin/Data inside).
    if zipfile.is_zipfile(obb):
        with zipfile.ZipFile(obb) as zf:
            result.file_count += _safe_extract(zf, root)
    else:
        dest = root / "obb" / obb.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(obb, dest)
        result.file_count += 1
    result.parts.append(obb.name)
