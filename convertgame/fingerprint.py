"""Detect which engine built the game, its version and obvious encryption."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

UNITYFS_MAGIC = b"UnityFS\x00"
IL2CPP_METADATA_MAGIC = bytes.fromhex("AF1BB1FA")


@dataclass
class Fingerprint:
    engine: str = "unknown"
    variant: str | None = None  # e.g. il2cpp / mono / js / lua
    version: str | None = None
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    abis: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _rel(paths: list[Path], root: Path) -> list[str]:
    return [p.relative_to(root).as_posix() for p in paths]


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def _unity_version_from_bundle(path: Path) -> str | None:
    try:
        with path.open("rb") as f:
            head = f.read(64)
    except OSError:
        return None
    if not head.startswith(UNITYFS_MAGIC):
        return None
    # UnityFS\0 <u32 format> <player ver\0> <engine ver\0>
    parts = head[12:].split(b"\x00")
    return parts[1].decode("ascii", "replace") if len(parts) > 1 and parts[1] else None


def _unity_version_from_globalgamemanagers(data_dir: Path) -> str | None:
    for name in ("globalgamemanagers", "mainData", "data.unity3d"):
        p = data_dir / name
        if p.exists():
            with p.open("rb") as f:
                head = f.read(4096)
            m = re.search(rb"(20\d\d|[56])\.\d+\.\d+[abfpx]\d+", head)
            if m:
                return m.group(0).decode()
    return None


def fingerprint(root: str | Path) -> Fingerprint:
    root = Path(root)
    fp = Fingerprint()
    files = [p for p in root.rglob("*") if p.is_file()]
    names = {p.name.lower() for p in files}
    lib_dir = root / "lib"
    if lib_dir.exists():
        fp.abis = sorted(d.name for d in lib_dir.iterdir() if d.is_dir())

    def has(name: str) -> bool:
        return name.lower() in names

    def glob(pattern: str) -> list[Path]:
        return [p for p in root.rglob(pattern) if p.is_file()]

    # ---- Unity ----
    data_dir = root / "assets" / "bin" / "Data"
    metadata = data_dir / "Managed" / "Metadata" / "global-metadata.dat"
    if has("libunity.so") or data_dir.exists():
        fp.engine = "unity"
        if has("libil2cpp.so"):
            fp.variant = "il2cpp"
            fp.evidence.append("lib/*/libil2cpp.so")
            if metadata.exists():
                with metadata.open("rb") as f:
                    if f.read(4) != IL2CPP_METADATA_MAGIC:
                        fp.warnings.append("global-metadata.dat has a non-standard header (likely encrypted)")
            else:
                fp.warnings.append("global-metadata.dat not found (maybe renamed/embedded/encrypted)")
        elif (data_dir / "Managed" / "Assembly-CSharp.dll").exists():
            fp.variant = "mono"
            fp.evidence.append("assets/bin/Data/Managed/Assembly-CSharp.dll")
        if has("libunity.so"):
            fp.evidence.append("lib/*/libunity.so")
        fp.version = _unity_version_from_globalgamemanagers(data_dir)
        bundles = 0
        odd = 0
        for p in glob("*"):
            if p.stat().st_size < 64:
                continue
            ver = _unity_version_from_bundle(p)
            if ver:
                bundles += 1
                fp.version = fp.version or ver
            elif p.suffix.lower() in {".bundle", ".ab", ".unity3d", ".assetbundle"}:
                odd += 1
        if bundles:
            fp.evidence.append(f"{bundles} UnityFS bundle(s)")
        if odd:
            fp.warnings.append(f"{odd} bundle-like file(s) without UnityFS header (likely encrypted)")
        if glob("catalog*.json"):
            fp.evidence.append("Addressables catalog present")
        return fp

    # ---- Other engines (detection only in MVP) ----
    rules: list[tuple[str, str | None, list[str]]] = [
        ("unreal", None, ["libue4.so", "libunreal.so"]),
        ("cocos", "js", ["libcocos2djs.so", "libcocos.so"]),
        ("cocos", "lua", ["libcocos2dlua.so"]),
        ("godot", None, ["libgodot_android.so"]),
        ("flutter", None, ["libflutter.so"]),
        ("gamemaker", None, ["game.droid", "libyoyo.so"]),
        ("defold", None, ["game.arcd", "libdmengine.so"]),
        ("libgdx", None, ["libgdx.so"]),
    ]
    for engine, variant, markers in rules:
        hit = [m for m in markers if has(m)]
        if hit:
            fp.engine, fp.variant = engine, variant
            fp.evidence.extend(hit)
            break

    if fp.engine == "unknown":
        if glob("*.pak") or glob("*.utoc"):
            fp.engine, fp.evidence = "unreal", ["*.pak/*.utoc"]
        elif glob("*.pck"):
            fp.engine, fp.evidence = "godot", ["*.pck"]
        elif glob("*.jsc"):
            fp.engine, fp.variant, fp.evidence = "cocos", "js", ["*.jsc"]
        elif (root / "assets" / "flutter_assets").exists():
            fp.engine, fp.evidence = "flutter", ["assets/flutter_assets"]

    if fp.engine == "cocos" and glob("*.jsc"):
        fp.warnings.append(".jsc scripts are XXTEA-encrypted; key must be recovered from the native lib")
    if fp.engine == "unreal":
        fp.warnings.append("Unreal .pak is usually AES-encrypted; extraction needs the AES key (not in MVP)")
    return fp


def save(fp: Fingerprint, workspace: str | Path) -> None:
    Path(workspace, "fingerprint.json").write_text(json.dumps(fp.to_dict(), indent=2), encoding="utf-8")
