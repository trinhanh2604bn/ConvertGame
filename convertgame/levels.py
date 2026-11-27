"""Export level data from AssetRipper prefabs/scenes to plain JSON a new game can load.

For every prefab in a "level-like" group (≥5 prefabs that share the same set of game scripts, e.g.
Level 1..30) we write levels/<name>.json:
  {"name", "objects": [{"name", "path", "position", "active", "components": {Script: {field: value}}}]}
Only GameObjects carrying a game script are kept; object references become the referenced object's
name/path so the file is readable without Unity.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import yaml

DOC = re.compile(r"^--- !u!(\d+) &(-?\d+)(?: stripped)?\s*$", re.M)


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):  # libyaml: ~10× faster on big prefabs
    pass


# Unity writes custom tags like !u!1 only in the doc header (stripped below); be lenient with anything else
_Loader.add_multi_constructor("", lambda loader, suffix, node: None)


def load_unity_yaml(path: Path) -> dict[int, tuple[int, dict]]:
    """{fileID: (classID, body)} for every object in a .prefab/.unity file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    parts = DOC.split(text)
    out: dict[int, tuple[int, dict]] = {}
    for i in range(1, len(parts) - 2, 3):
        cls, fid, body = int(parts[i]), int(parts[i + 1]), parts[i + 2]
        try:
            data = yaml.load(body, Loader=_Loader) or {}
        except yaml.YAMLError:
            continue
        if isinstance(data, dict) and len(data) == 1:
            out[fid] = (cls, next(iter(data.values())) or {})
    return out


def _vec(v) -> list | None:
    if isinstance(v, dict) and "x" in v:
        return [round(float(v.get(k, 0)), 4) for k in ("x", "y", "z") if k in v]
    return None


def export_prefab(path: Path, guid_map: dict[str, str]) -> dict:
    objs = load_unity_yaml(path)
    go_name, comp_owner, transforms = {}, {}, {}
    for fid, (cls, d) in objs.items():
        if cls == 1:
            go_name[fid] = d.get("m_Name", "")
        go = (d.get("m_GameObject") or {}).get("fileID") if isinstance(d, dict) else None
        if go:
            comp_owner[fid] = go
        if cls in (4, 224):
            transforms[go] = d

    path_cache: dict[int, str] = {}

    def go_path(go: int) -> str:
        if go in path_cache:
            return path_cache[go]
        start = go
        names, seen = [], set()
        while go and go not in seen:
            seen.add(go)
            names.append(go_name.get(go, "?"))
            father = ((transforms.get(go) or {}).get("m_Father") or {}).get("fileID")
            go = comp_owner.get(father) if father else None
        path_cache[start] = "/".join(reversed(names))
        return path_cache[start]

    def resolve(v):
        if isinstance(v, dict):
            if set(v) >= {"fileID"} and len(v) <= 3:
                fid = v.get("fileID")
                if not fid:
                    return None
                if "guid" in v:
                    return {"asset_guid": v["guid"]}
                target = fid if fid in go_name else comp_owner.get(fid)
                return go_path(target) if target else {"fileID": fid}
            return {k: resolve(x) for k, x in v.items() if not str(k).startswith("m_")}
        if isinstance(v, list):
            return [resolve(x) for x in v]
        return v

    result: dict[int, dict] = {}
    for fid, (cls, d) in objs.items():
        if cls != 114:
            continue
        guid = ((d.get("m_Script") or {}).get("guid"))
        script = guid_map.get(guid)
        if not script:
            continue
        go = (d.get("m_GameObject") or {}).get("fileID")
        entry = result.setdefault(go, {
            "name": go_name.get(go, "?"), "path": go_path(go),
            "position": _vec((transforms.get(go) or {}).get("m_LocalPosition")),
            "components": {}})
        fields = {k: resolve(v) for k, v in d.items() if not str(k).startswith("m_")}
        key = script
        n = 2
        while key in entry["components"]:
            key = f"{script}#{n}"
            n += 1
        entry["components"][key] = fields
    return {"name": path.stem, "objects": sorted(result.values(), key=lambda o: o["path"])}


def export_levels(workspace: Path, log=print) -> dict:
    from .digest import script_guid_map

    ws = Path(workspace)
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return {"skipped": "no AssetRipper project"}
    gmap = script_guid_map(project)
    prefabs = sorted((project / "Assets").rglob("*.prefab"))
    sig = {}
    for p in prefabs:
        text = p.read_text(encoding="utf-8", errors="replace")
        sig[p] = frozenset(gmap[g] for g in re.findall(r"m_Script: \{fileID: -?\d+, guid: ([0-9a-f]{32})", text)
                           if g in gmap)
    counts = Counter(s for s in sig.values() if len(s) >= 3)
    group = [p for p in prefabs if counts.get(sig[p], 0) >= 5]
    if not group:
        return {"levels": 0}

    def natural(p):
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.stem)]
    out_dir = ws / "output" / "levels"
    out_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for p in sorted(group, key=natural):
        data = export_prefab(p, gmap)
        f = out_dir / f"{p.stem}.json"
        f.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        per_script = Counter(k.split("#")[0] for o in data["objects"] for k in o["components"])
        index.append({"name": p.stem, "file": f"levels/{f.name}", "objects": len(data["objects"]),
                      "components": dict(per_script.most_common())})
    (out_dir / "_index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"      levels: exported {len(index)} level prefab(s) to output/levels/")
    return {"levels": len(index)}
