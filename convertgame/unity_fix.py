"""Make an AssetRipper Unity project open cleanly.

Problem: for IL2CPP games AssetRipper exports every Unity *package* (URP, uGUI, TextMeshPro, 2D Animation,
Burst, Purchasing…) as an empty stub DLL in Assets/Plugins. Rendering breaks (pink), and installing the
real package would duplicate types. Prefabs/scenes reference package scripts as {fileID: hash, guid: <stub dll>}.

Fix (offline part, here):
  1. move the stub package DLLs out of Assets/ (kept in _convertgame_removed/)
  2. add the real packages to Packages/manifest.json, versions picked from packages.unity.com for the target editor
  3. move package shaders exported as broken copies out of Assets/, remember guid → shader name
  4. map every {fileID, stub dll guid} used by the project → "Namespace.Class" (Unity's MD4 fileID rule)
  5. drop an Editor script (Assets/ConvertGame/Editor) that, inside Unity once packages are imported,
     rewrites those references to the package scripts and re-assigns shaders by name.
"""

from __future__ import annotations

import json
import re
import shutil
import urllib.request
from functools import lru_cache
from pathlib import Path

from .md4 import unity_script_file_id

# stub DLL name (regex) → package id; None = drop (provided by a package dependency / engine)
DLL_PACKAGES: list[tuple[str, str | None]] = [
    (r"^Unity\.RenderPipelines?\.Universal\..*", "com.unity.render-pipelines.universal"),
    (r"^Unity\.RenderPipelines\.Core\..*", "com.unity.render-pipelines.core"),
    (r"^Unity\.RenderPipelines\.HighDefinition\..*", "com.unity.render-pipelines.high-definition"),
    (r"^UnityEngine\.UI$", "com.unity.ugui"),
    (r"^Unity\.TextMeshPro$", "com.unity.textmeshpro"),
    (r"^Unity\.2D\.Animation\..*", "com.unity.2d.animation"),
    (r"^Unity\.2D\.SpriteShape\..*", "com.unity.2d.spriteshape"),
    (r"^Unity\.2D\.Tilemap\.Extras.*", "com.unity.2d.tilemap.extras"),
    (r"^Unity\.2D\.PixelPerfect.*", "com.unity.2d.pixel-perfect"),
    (r"^Unity\.InternalAPIEngineBridge\..*", "com.unity.2d.common"),
    (r"^Unity\.2D\.Common\..*", "com.unity.2d.common"),
    (r"^Unity\.Burst(\..*)?$", "com.unity.burst"),
    (r"^Unity\.Collections(\..*)?$", "com.unity.collections"),
    (r"^Unity\.Mathematics(\..*)?$", "com.unity.mathematics"),
    (r"^Unity\.Jobs(\..*)?$", "com.unity.jobs"),
    (r"^Unity\.Timeline$", "com.unity.timeline"),
    (r"^Cinemachine$|^Unity\.Cinemachine$", "com.unity.cinemachine"),
    (r"^Unity\.InputSystem(\..*)?$", "com.unity.inputsystem"),
    (r"^Unity\.Addressables(\..*)?$|^Unity\.ResourceManager$", "com.unity.addressables"),
    (r"^Unity\.Services\.Core(\..*)?$", "com.unity.services.core"),
    (r"^Unity\.Services\.Analytics(\..*)?$", "com.unity.services.analytics"),
    (r"^UnityEngine\.Purchasing(\..*)?$|^Purchasing\.Common$", "com.unity.purchasing"),
    (r"^UnityEngine\.Advertisements$", "com.unity.ads"),
    (r"^Unity\.Postprocessing\.Runtime$", "com.unity.postprocessing"),
    (r"^Unity\.VisualEffectGraph\.Runtime$", "com.unity.visualeffectgraph"),
    (r"^Unity\.AI\.Navigation$", "com.unity.ai.navigation"),
    (r"^Newtonsoft\.Json$", "com.unity.nuget.newtonsoft-json"),
    (r"^System\.Runtime\.CompilerServices\.Unsafe$", None),  # ships with burst/collections
    (r"^__Generated$", None),  # IL2CPP generated helpers, not real code
]

# shaders that come from packages/engine: drop the broken exported copy, re-assign by name in Unity
PACKAGE_SHADER = re.compile(r"^(Hidden/Universal Render Pipeline|Hidden/Universal/|Hidden/Core/|Universal Render Pipeline/"
                            r"|Hidden/TextMeshPro|TextMeshPro/|Hidden/HDRP|HDRP/|Sprites/Default|UI/Default$|Hidden/Internal)")
SHADER_NAME = re.compile(r'^\s*Shader\s+"([^"]+)"', re.M)
GUID = re.compile(r"^guid: ([0-9a-f]{32})", re.M)
REF = re.compile(r"\{fileID: (-?\d+), guid: ([0-9a-f]{32}), type: 3\}")
TEXT_EXT = {".unity", ".prefab", ".asset", ".mat", ".controller", ".anim", ".overrideController", ".playable",
            ".spriteatlas", ".mask", ".physicsMaterial2D", ".lighting"}

EDITOR_SCRIPT = Path(__file__).parent / "unity" / "ConvertGameFixer.cs"


def _vkey(v: str) -> tuple:
    nums = re.findall(r"\d+", v.split("-")[0])
    return tuple(int(n) for n in nums[:4])


@lru_cache(maxsize=128)
def _registry(package: str) -> dict:
    with urllib.request.urlopen(f"https://packages.unity.com/{package}", timeout=30) as r:
        return json.loads(r.read())


import os

# Core packages ship with the editor (not resolvable from the public registry). Used when the exact editor
# is not installed locally; versions are the ones the LTS editors lock.
CORE_FALLBACK = {
    (2022, 3): {"com.unity.render-pipelines.universal": "14.0.11", "com.unity.render-pipelines.core": "14.0.11",
                "com.unity.shadergraph": "14.0.11", "com.unity.ugui": "1.0.0"},
    (2021, 3): {"com.unity.render-pipelines.universal": "12.1.15", "com.unity.render-pipelines.core": "12.1.15",
                "com.unity.shadergraph": "12.1.15", "com.unity.ugui": "1.0.0"},
}


def find_editor(unity_version: str) -> Path | None:
    """Locate an installed Unity Editor folder (…/Editor) for exactly this version."""
    candidates = []
    if os.environ.get("UNITY_EDITOR_PATH"):
        candidates.append(Path(os.environ["UNITY_EDITOR_PATH"]))
    for base in (Path("C:/Program Files/Unity/Hub/Editor"), Path("/Applications/Unity/Hub/Editor"),
                 Path.home() / "Unity" / "Hub" / "Editor"):
        candidates.append(base / unity_version / "Editor")
        candidates.append(base / unity_version)
    for c in candidates:
        if (c / "Data" / "Resources" / "PackageManager").is_dir():
            return c
        if (c / "Unity.app" / "Contents" / "Resources" / "PackageManager").is_dir():
            return c / "Unity.app" / "Contents"
    return None


def editor_package_versions(editor: Path) -> dict[str, str]:
    """Versions the editor ships: built-in (locked) packages + bundled tarballs."""
    pm = editor / "Data" / "Resources" / "PackageManager"
    if not pm.is_dir():
        pm = editor / "Resources" / "PackageManager"
    out: dict[str, str] = {}
    for pj in (pm / "BuiltInPackages").glob("*/package.json"):
        try:
            d = json.loads(pj.read_text(encoding="utf-8"))
            out[d["name"]] = d["version"]
        except (OSError, ValueError, KeyError):
            pass
    for tgz in (pm / "Editor").glob("*.tgz"):
        m = re.match(r"^(.+)-(\d+\.\d+\.\d+.*)\.tgz$", tgz.name)
        if m and m.group(1) not in out:
            out[m.group(1)] = m.group(2)
    return out


def resolve_version(package: str, unity_version: str, editor_versions: dict[str, str]) -> tuple[str | None, str]:
    """(version, source) – installed editor first, then LTS table, then the public registry."""
    if package in editor_versions:
        return editor_versions[package], "editor"
    core = CORE_FALLBACK.get(_vkey(unity_version)[:2], {})
    if package in core:
        return core[package], "lts-table"
    v = pick_version(package, unity_version)
    return v, "registry" if v else "missing"


def pick_version(package: str, unity_version: str) -> str | None:
    """Highest released (non-preview) package version whose minimum Unity is <= the editor version."""
    target = _vkey(unity_version)[:2]
    try:
        versions = _registry(package).get("versions", {})
    except Exception:
        return None
    ok = []
    for v, meta in versions.items():
        if "-" in v:  # preview / pre / exp
            continue
        need = _vkey(meta.get("unity", "2017.1"))[:2]
        if need <= target:
            ok.append(v)
    return max(ok, key=_vkey) if ok else None


def _package_for(dll_stem: str) -> tuple[bool, str | None]:
    for pat, pkg in DLL_PACKAGES:
        if re.match(pat, dll_stem):
            return True, pkg
    return False, None


def _read_guid(meta: Path) -> str | None:
    try:
        m = GUID.search(meta.read_text(encoding="utf-8", errors="replace"))
        return m.group(1) if m else None
    except OSError:
        return None


def fix_project(project: Path, dump_cs: Path | None = None, unity_version: str | None = None,
                log=print) -> dict:
    project = Path(project)
    assets = project / "Assets"
    removed = project / "_convertgame_removed"
    if unity_version is None:
        pv = (project / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
        unity_version = re.search(r"m_EditorVersion: (\S+)", pv).group(1)
    major = _vkey(unity_version)[0]
    report: dict = {"unity_version": unity_version, "packages": {}, "removed_dlls": [], "kept_dlls": [],
                    "removed_shaders": {}, "script_refs": 0, "unresolved_refs": 0}

    # 1. stub package DLLs → out of Assets
    dll_guid_to_asm: dict[str, str] = {}
    packages: set[str] = set()
    for dll in sorted(assets.rglob("*.dll")):
        is_pkg, pkg = _package_for(dll.stem)
        if not is_pkg:
            report["kept_dlls"].append(dll.name)
            continue
        guid = _read_guid(dll.with_name(dll.name + ".meta"))
        if guid:
            dll_guid_to_asm[guid] = dll.stem
        dest = removed / dll.relative_to(project)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dll), dest)
        meta = dll.with_name(dll.name + ".meta")
        if meta.exists():
            shutil.move(str(meta), dest.with_name(dest.name + ".meta"))
        report["removed_dlls"].append(dll.name)
        if pkg:
            packages.add(pkg)
    if major >= 6000 and "com.unity.textmeshpro" in packages:  # TMP lives inside uGUI 2.x on Unity 6
        packages.discard("com.unity.textmeshpro")
        packages.add("com.unity.ugui")
    if "com.unity.render-pipelines.universal" in packages:
        packages.discard("com.unity.render-pipelines.core")  # URP pulls the matching Core version

    # 2. manifest.json
    manifest_file = project / "Packages" / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {"dependencies": {}}
    editor = find_editor(unity_version)
    editor_versions = editor_package_versions(editor) if editor else {}
    report["editor_found"] = str(editor) if editor else None
    for pkg in sorted(packages):
        ver, source = resolve_version(pkg, unity_version, editor_versions)
        if ver:
            manifest["dependencies"][pkg] = ver
            report["packages"][pkg] = f"{ver} ({source})"
        else:
            report["packages"][pkg] = "NOT FOUND (add manually)"
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log(f"unity-fix: {len(report['removed_dlls'])} stub package DLLs moved out, {len(report['packages'])} packages added")

    # 3. package shaders exported as broken copies
    for sh in sorted(assets.rglob("*.shader")):
        text = sh.read_text(encoding="utf-8", errors="replace")
        m = SHADER_NAME.search(text)
        if not m or not PACKAGE_SHADER.match(m.group(1)):
            continue
        guid = _read_guid(sh.with_name(sh.name + ".meta"))
        if guid:
            report["removed_shaders"][guid] = m.group(1)
        dest = removed / sh.relative_to(project)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sh), dest)
        if sh.with_name(sh.name + ".meta").exists():
            shutil.move(str(sh.with_name(sh.name + ".meta")), dest.with_name(dest.name + ".meta"))
    log(f"unity-fix: {len(report['removed_shaders'])} package shaders replaced by name")

    # 4. which script references point at removed DLLs, and what class each one is
    used: set[tuple[int, str]] = set()
    for f in assets.rglob("*"):
        if f.suffix in TEXT_EXT and f.is_file():
            for fid, guid in REF.findall(f.read_text(encoding="utf-8", errors="replace")):
                if guid in dll_guid_to_asm:
                    used.add((int(fid), guid))
    hash_to_class: dict[tuple[int, str], str] = {}
    if dump_cs and Path(dump_cs).exists():
        from .extractors.il2cpp import parse_dump
        for c in parse_dump(Path(dump_cs))["classes"]:
            asm = c["assembly"].rsplit(".", 1)[0]
            for guid, stem in dll_guid_to_asm.items():
                if stem == asm:
                    name = c["name"].split(".")[-1]
                    hash_to_class[(unity_script_file_id(c["namespace"], name), guid)] = \
                        f"{c['namespace']}.{name}" if c["namespace"] else name
    script_map = []
    for fid, guid in sorted(used):
        cls = hash_to_class.get((fid, guid))
        script_map.append({"fileID": fid, "guid": guid, "assembly": dll_guid_to_asm[guid], "class": cls})
        if not cls:
            report["unresolved_refs"] += 1
    report["script_refs"] = len(script_map)
    log(f"unity-fix: {len(script_map)} package script references to remap "
        f"({report['unresolved_refs']} without a class name)")

    # 5. editor fixer + data + readme
    cg = assets / "ConvertGame"
    (cg / "Editor").mkdir(parents=True, exist_ok=True)
    (cg / "convertgame_fix.json").write_text(json.dumps({
        "scripts": script_map,
        "shaders": [{"guid": g, "name": n} for g, n in report["removed_shaders"].items()],
    }, indent=1), encoding="utf-8")
    shutil.copy2(EDITOR_SCRIPT, cg / "Editor" / "ConvertGameFixer.cs")
    # own assembly: compiles even while the game's stub scripts still have errors
    (cg / "Editor" / "ConvertGame.Editor.asmdef").write_text(json.dumps({
        "name": "ConvertGame.Editor", "references": [], "includePlatforms": ["Editor"],
        "excludePlatforms": [], "allowUnsafeCode": False, "autoReferenced": False}, indent=2), encoding="utf-8")
    (project / "CONVERTGAME_README.md").write_text(README.format(**{
        "ver": unity_version,
        "pkgs": "\n".join(f"- {k} {v}" for k, v in sorted(report["packages"].items())),
        "kept": ", ".join(report["kept_dlls"]) or "(none)"}), encoding="utf-8")
    (project / "_convertgame_removed").mkdir(exist_ok=True)
    (project / "_convertgame_removed" / "fix_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


README = """# Project dựng lại bởi ConvertGame

Mở bằng **Unity {ver}** (Unity Hub → Add → chọn thư mục này).

ConvertGame đã:
- đưa các DLL khung rỗng của package Unity ra `_convertgame_removed/` và thêm package thật vào `Packages/manifest.json`:
{pkgs}
- bỏ bản shader hỏng của package (sẽ gán lại theo tên),
- thêm `Assets/ConvertGame/Editor/ConvertGameFixer.cs`: lần mở đầu tiên, sau khi package import xong, script tự
  trỏ lại mọi tham chiếu script (Image, Button, TextMeshPro, URP…) sang package thật và gán lại shader.
  Có thể chạy lại bằng menu **ConvertGame → Fix project references**. Báo cáo: `Assets/ConvertGame/fix_report.txt`.

Còn lại (cần làm tay):
- DLL bên thứ ba vẫn là bản khung rỗng (chỉ có tên hàm): {kept}.
  Thay bằng bản thật mà studio đã mua/tải (DOTween, Odin, Spine, NiceVibrations…) để chạy được.
- Script game (`Assets/Scripts`) chỉ có khung (IL2CPP): mở scene xem bố cục được, nhưng gameplay phải viết lại (xem GDD).
"""
