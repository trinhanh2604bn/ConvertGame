"""IL2CPP code dump with Il2CppDumper → dump.cs (+RVA), string literals, Ghidra/IDA scripts,
and a compact "code map" of the game's own classes.

Lookup: $IL2CPPDUMPER_DLL, tools/il2cppdumper/Il2CppDumper.dll, /opt/il2cppdumper/Il2CppDumper.dll.
Needs the `dotnet` runtime (6.0+).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from bisect import bisect_right
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Assemblies that are engine / SDK code, not the game. Anything else is treated as game code.
THIRD_PARTY = re.compile(
    r"^(mscorlib|netstandard|System|Mono\.|Unity|UnityEngine|DOTween|DG\.|Newtonsoft|I2|Firebase|Google|"
    r"AppsFlyer|Facebook|Sirenix|Cinemachine|Spine|Lofelt|Coffee|com\.|Applovin|AppLovin|MaxSdk|IronSource|"
    r"Adjust|GameAnalytics|Bugsnag|Sentry|Zenject|UniRx|UniTask|Cysharp|MessagePack|protobuf|Google\.Protobuf|"
    r"PlayFab|Photon|Mirror|TextMeshPro|Purchasing|Tenjin|Singular|OneSignal|Amazon|Microsoft|__Generated)",
    re.I)

CLASS_RE = re.compile(
    r"^(?P<mods>(?:\w+ )*)(?P<kind>class|struct|enum|interface) (?P<name>[^\s:]+)"
    r"(?: : (?P<bases>[^/]+?))? // TypeDefIndex: (?P<idx>\d+)")
FIELD_RE = re.compile(r"^\t(?P<decl>[^(){};]+?) (?P<name>[\w<>$`]+)(?: = [^;]+)?; // (?:0x[0-9A-Fa-f]+|Metadata offset)")
METHOD_RE = re.compile(r"^\t(?P<sig>[^/{]+?\((?P<params>[^)]*)\))\s*\{ \}")
RVA_RE = re.compile(r"// RVA: (0x[0-9A-Fa-f]+)")
IMAGE_RE = re.compile(r"^// Image \d+: (?P<name>\S+) - (?P<start>\d+)")


def find_il2cppdumper() -> Path | None:
    env = os.environ.get("IL2CPPDUMPER_DLL")
    if env and Path(env).is_file():
        return Path(env)
    for base in (PROJECT_ROOT / "tools" / "il2cppdumper", Path("/opt/il2cppdumper")):
        if (base / "Il2CppDumper.dll").is_file():
            return base / "Il2CppDumper.dll"
    return None


def find_inputs(root: Path) -> tuple[Path, Path] | None:
    metas = list(root.rglob("global-metadata.dat"))
    libs = list(root.rglob("libil2cpp.so"))
    if not metas or not libs:
        return None
    libs.sort(key=lambda p: (0 if "arm64" in p.as_posix() else 1 if "armeabi" in p.as_posix() else 2))
    return libs[0], metas[0]


def _ensure_config(dll: Path) -> None:
    cfg = dll.parent / "config.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    want = {"RequireAnyKey": False, "GenerateDummyDll": False}
    if any(data.get(k) != v for k, v in want.items()):
        data.update(want)
        cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")


def run_dump(root: Path, out_dir: Path, log=print) -> Path | None:
    dll = find_il2cppdumper()
    dotnet = shutil.which("dotnet")
    inputs = find_inputs(root)
    if not (dll and dotnet and inputs):
        log(f"      il2cpp dump skipped (dumper={'ok' if dll else 'missing'}, dotnet={'ok' if dotnet else 'missing'}, "
            f"inputs={'ok' if inputs else 'missing'})")
        return None
    _ensure_config(dll)
    out_dir.mkdir(parents=True, exist_ok=True)
    so, meta = inputs
    proc = subprocess.run([dotnet, str(dll), str(so), str(meta), str(out_dir)], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    (out_dir / "il2cppdumper.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    dump = out_dir / "dump.cs"
    if not dump.exists():
        log("      ! il2cpp dump failed (see code/il2cppdumper.log): metadata may be encrypted")
        return None
    return dump


def parse_dump(dump: Path) -> dict:
    """Parse dump.cs into {assemblies: [...], classes: [...]} with assembly ownership per type."""
    images: list[tuple[int, str]] = []
    classes: list[dict] = []
    cur: dict | None = None
    section = None
    pending_rva = None
    namespace = ""
    with dump.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("// Image "):
                m = IMAGE_RE.match(line)
                if m:
                    images.append((int(m.group("start")), m.group("name")))
                continue
            if line.startswith("// Namespace:"):
                namespace = line.split(":", 1)[1].strip()
                continue
            m = CLASS_RE.match(line)
            if m:
                cur = {"name": m.group("name"), "namespace": namespace, "kind": m.group("kind"),
                       "bases": [b.strip() for b in (m.group("bases") or "").split(",") if b.strip()],
                       "idx": int(m.group("idx")), "fields": [], "methods": []}
                classes.append(cur)
                section = None
                continue
            if cur is None:
                continue
            s = line.strip()
            if s == "}":
                cur = None
                continue
            if s.startswith("// Fields"):
                section = "fields"
                continue
            if s.startswith("// Methods"):
                section = "methods"
                continue
            if s.startswith("// Properties"):
                section = "props"
                continue
            if section == "fields":
                fm = FIELD_RE.match(line)
                if fm:
                    decl = fm.group("decl").split()
                    ftype = decl[-1] if decl else "?"
                    cur["fields"].append({"name": fm.group("name"), "type": ftype,
                                          "static": "static" in decl, "const": "const" in decl})
            elif section == "methods":
                rm = RVA_RE.search(line)
                if rm:
                    pending_rva = rm.group(1)
                    continue
                mm = METHOD_RE.match(line)
                if mm:
                    sig = mm.group("sig").strip()
                    name = sig.split("(")[0].split()[-1]
                    cur["methods"].append({"name": name, "sig": sig, "rva": pending_rva})
                    pending_rva = None
    images.sort()
    starts = [s for s, _ in images]
    for c in classes:
        i = bisect_right(starts, c["idx"]) - 1
        c["assembly"] = images[i][1] if i >= 0 else "?"
    return {"assemblies": [n for _, n in images], "classes": classes}


def is_game_assembly(name: str) -> bool:
    stem = name.rsplit(".", 1)[0]
    if stem.startswith("Assembly-CSharp"):
        return stem == "Assembly-CSharp" or stem == "Assembly-CSharp-firstpass"
    return not THIRD_PARTY.match(stem)


def human_strings(stringliteral: Path, limit: int = 4000) -> list[str]:
    """String literals that look like player-facing text / keys worth reading (not identifiers or URLs)."""
    try:
        data = json.loads(stringliteral.read_text(encoding="utf-8"))
    except Exception:
        return []
    out, seen = [], set()
    for item in data:
        v = (item.get("value") if isinstance(item, dict) else str(item)) or ""
        v = v.strip()
        if not (3 <= len(v) <= 200) or v in seen:
            continue
        if re.match(r"^[\w.\-/:]+$", v) and " " not in v:
            continue  # identifiers, paths, keys
        if re.search(r"https?://|\{0\}.*\{1\}.*\{2\}|^[\W\d_]+$", v):
            continue
        seen.add(v)
        out.append(v)
        if len(out) >= limit:
            break
    return out


def extract_code(root: Path, workspace: Path, log=print) -> dict:
    """Run the dump and write code/code_map.json, code/code_map.md, code/strings_text.txt."""
    code_dir = workspace / "code"
    dump = run_dump(root, code_dir, log=log)
    if not dump:
        return {"skipped": True}
    parsed = parse_dump(dump)
    game = [c for c in parsed["classes"] if is_game_assembly(c["assembly"])
            and not c["name"].startswith("<") and "<" not in c["name"]]
    third = sorted({a.rsplit(".", 1)[0] for a in parsed["assemblies"] if not is_game_assembly(a)})
    from ..digest import game_vocabulary
    others = [c["name"] for c in parsed["classes"] if not is_game_assembly(c["assembly"])]
    vocab = sorted(game_vocabulary({"game_classes": game}, others))
    (code_dir / "code_map.json").write_text(json.dumps({"game_classes": game, "third_party_assemblies": third,
                                                        "vocabulary": vocab}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    md = ["# Code map (game assemblies)", "",
          f"{len(game)} game types · third-party assemblies: {', '.join(third)}", ""]
    for c in sorted(game, key=lambda c: (c["namespace"], c["name"])):
        bases = f" : {', '.join(c['bases'])}" if c["bases"] else ""
        md.append(f"## {c['kind']} {(c['namespace'] + '.') if c['namespace'] else ''}{c['name']}{bases}  ({c['assembly']})")
        if c["fields"]:
            md.append("Fields: " + ", ".join(f"{f['name']}: {f['type']}" for f in c["fields"][:60]))
        if c["methods"]:
            md.append("Methods: " + ", ".join(f"{m['name']}" + (f" @{m['rva']}" if m["rva"] else "")
                                              for m in c["methods"][:80]))
        md.append("")
    (code_dir / "code_map.md").write_text("\n".join(md), encoding="utf-8")
    strings = human_strings(code_dir / "stringliteral.json")
    (code_dir / "strings_text.txt").write_text("\n".join(strings), encoding="utf-8")
    stats = {"game_types": len(game), "all_types": len(parsed["classes"]), "third_party": third,
             "strings": len(strings), "dump_mb": round(dump.stat().st_size / 1e6, 1)}
    log(f"      il2cpp: {stats['game_types']} game types / {stats['all_types']} total, {stats['strings']} text strings")
    return stats
