"""Game digest: one markdown file that summarises everything we know about the game
(assets, code map, scenes/prefabs with their game-script components, text) so a human
or an LLM can write a GDD from it. Size-capped so it fits comfortably in one prompt.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

MAX_CHARS = 110_000  # ≈ 30k tokens: fits any current model's context with room for the answer
DOC_SPLIT = re.compile(r"^--- !u!(\d+) &(-?\d+).*$", re.M)
SCRIPT_REF = re.compile(r"m_Script: \{fileID: (-?\d+), guid: ([0-9a-f]{32})")
CAMEL = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
STOP_TOKENS = {"manager", "controller", "base", "data", "button", "event", "events", "screen", "view", "item",
               "info", "type", "handler", "helper", "utils", "util", "settings", "config", "list", "state",
               "callback", "action", "panel", "popup", "test", "debug", "editor", "component", "system", "value"}


def _camel_tokens(name: str) -> list[str]:
    return [t.lower() for t in CAMEL.findall(name) if len(t) >= 4]


def game_vocabulary(code_map: dict, all_class_names: list[str] | None = None) -> set[str]:
    """Words that are characteristic of this game's own code (e.g. 'kitty', 'booster', 'level')."""
    game = Counter(t for c in code_map.get("game_classes", []) for t in _camel_tokens(c["name"]))
    other = Counter(t for n in (all_class_names or []) for t in _camel_tokens(n))
    vocab = set()
    for tok, n in game.items():
        if tok in STOP_TOKENS or n < 2:
            continue  # need to appear in at least two game types
        if other.get(tok, 0) <= n:  # more typical of the game than of engine/SDK code
            vocab.add(tok)
    return vocab


def script_guid_map(project: Path) -> dict[str, str]:
    """guid → script class name for the game's own scripts exported by AssetRipper."""
    out = {}
    for meta in (project / "Assets" / "Scripts").rglob("*.cs.meta"):
        m = re.search(r"^guid: ([0-9a-f]{32})", meta.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            out[m.group(1)] = meta.name[:-len(".cs.meta")]
    return out


USED_SCRIPTS: set[str] = set()  # filled by summarise_yaml; scripts really attached in scenes/prefabs


def summarise_yaml(path: Path, guid_map: dict[str, str], max_components: int = 40, max_fields: int = 14,
                   max_names: int = 40) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    docs = DOC_SPLIT.split(text)
    names, comps = [], []
    # docs = [pre, classid, fileid, body, classid, fileid, body, ...]
    for i in range(1, len(docs) - 2, 3):
        cls, body = docs[i], docs[i + 2]
        if cls == "1":  # GameObject
            m = re.search(r"^  m_Name: (.*)$", body, re.M)
            if m and m.group(1).strip():
                names.append(m.group(1).strip())
        elif cls == "114":  # MonoBehaviour
            sm = SCRIPT_REF.search(body)
            if not sm or sm.group(2) not in guid_map:
                continue  # engine/UI/plugin component
            fields = _component_fields(body)
            USED_SCRIPTS.add(guid_map[sm.group(2)])
            comps.append((guid_map[sm.group(2)], fields))
    out = []
    uniq = list(dict.fromkeys(names))
    out.append(f"GameObjects ({len(names)}): " + ", ".join(uniq[:max_names]) + (" …" if len(uniq) > max_names else ""))
    if comps:
        # group by script: "Script ×N (fields of first instance) [+k variants: …]"
        by_script: dict[str, list[list[str]]] = {}
        for name, fields in comps:
            by_script.setdefault(name, []).append(fields)
        parts = []
        for name, insts in list(by_script.items())[:max_components]:
            variants = list(dict.fromkeys(", ".join(f[:max_fields]) for f in insts))
            s = f"{name}" + (f" ×{len(insts)}" if len(insts) > 1 else "") + f"({variants[0]})"
            if len(variants) > 1:
                s += " variants: " + " | ".join(f"({v})" for v in variants[1:4]) + (" …" if len(variants) > 4 else "")
            parts.append(s)
        out.append("Game components: " + "; ".join(parts))
    return "\n".join(out)


def prefab_components(path: Path, guid_map: dict[str, str]) -> list[tuple[str, list[str]]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    docs = DOC_SPLIT.split(text)
    out = []
    for i in range(1, len(docs) - 2, 3):
        if docs[i] == "114":
            sm = SCRIPT_REF.search(docs[i + 2])
            if sm and sm.group(2) in guid_map:
                USED_SCRIPTS.add(guid_map[sm.group(2)])
                out.append((guid_map[sm.group(2)], _component_fields(docs[i + 2])))
    return out


def compact_row(comps: list[tuple[str, list[str]]], max_leaf_values: int = 10) -> str:
    """'Script×N {key=value:count …}' – counts of components plus a histogram of their nested data."""
    counts = Counter(name for name, _ in comps)
    parts = []
    for name, n in counts.most_common():
        leaves = Counter()
        for cname, fields in comps:
            if cname != name:
                continue
            for f in fields:
                if "[" in f:
                    inner = f[f.index("[") + 1:].rstrip("]").replace(" …", "")
                    leaves.update(inner.split())
        hist = " ".join(f"{k}:{v}" for k, v in leaves.most_common(max_leaf_values))
        parts.append(f"{name}×{n}" + (f" {{{hist}}}" if hist else ""))
    return "; ".join(parts)


def _component_fields(body: str) -> list[str]:
    """Top-level serialized fields of a MonoBehaviour; nested lists/structs are flattened to key[a=1 b=2 …]."""
    fields: list[str] = []
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not (line.startswith("  ") and not line.startswith("   ") and ":" in line):
            continue
        key, _, val = line[2:].partition(":")
        if key.startswith(("m_", "serializedVersion", "<")):
            continue
        val = val.strip()
        if val.startswith("{fileID: 0}") or val == "[]":
            continue
        if not val and "curve" in key.lower():  # AnimationCurve keyframes: no design value, skip the block
            while i < len(lines) and (lines[i].startswith("   ") or lines[i].startswith("  -")):
                i += 1
            continue
        if not val:  # nested block: collect scalar leaves until indentation drops back
            leaves = []
            while i < len(lines) and (lines[i].startswith("   ") or lines[i].startswith("  -")):
                sub = lines[i].strip().lstrip("- ").strip()
                i += 1
                if "fileID" in sub or "guid:" in sub:
                    continue  # object references carry no design data
                k2, _, v2 = sub.partition(":")
                v2 = v2.strip()
                if v2 and not k2.startswith(("m_", "serializedVersion")):
                    leaves.append(f"{k2}={v2[:20]}")
            if leaves:
                shown = leaves[:12]
                fields.append(f"{key}[{' '.join(shown)}{' …' if len(leaves) > 12 else ''}]")
            continue
        if "fileID" in val:
            continue  # object references carry no design data
        fields.append(f"{key}={val[:60]}")
    return fields


def _used_scripts_preview(ws: Path) -> set[str]:
    """Script names referenced from scenes/prefabs (cheap scan, used to rank the code map)."""
    project = ws / "unity_project" / "ExportedProject"
    if not project.is_dir():
        return set()
    gmap = script_guid_map(project)
    used = set()
    for f in list((project / "Assets").rglob("*.unity")) + list((project / "Assets").rglob("*.prefab")):
        for m in SCRIPT_REF.finditer(f.read_text(encoding="utf-8", errors="replace")):
            if m.group(2) in gmap:
                used.add(gmap[m.group(2)])
    return used


def build_digest(workspace: Path) -> Path:
    ws = Path(workspace)
    m = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    fp, ing = m.get("fingerprint", {}), m.get("ingest", {})
    assets = m["assets"]
    parts: list[str] = []

    def add(title: str, body: str):
        parts.append(f"\n## {title}\n\n{body.strip()}\n")

    add("Overview", "\n".join([
        f"- Source file: {Path(ing.get('source', '')).name}",
        f"- Package: {ing.get('package') or '?'}",
        f"- Engine: {fp.get('engine')} {fp.get('variant') or ''} {fp.get('version') or ''}",
        f"- Asset counts: {json.dumps(m.get('summary', {}).get('by_type', {}))}",
    ]))

    kit_f = ws / "kit.json"
    if kit_f.exists():  # app identity, SDKs, monetization, UI copy, localization, project settings
        kit = json.loads(kit_f.read_text(encoding="utf-8"))
        app, pr, ui = kit.get("app", {}), kit.get("project", {}), kit.get("ui", {})
        lines = [f"- App: {app.get('app_name')} v{app.get('version_name')}, orientation {app.get('orientation')}, "
                 f"minSdk {app.get('min_sdk')}, targetSdk {app.get('target_sdk')}",
                 "- SDKs: " + ", ".join(f"{x['name']} ({x['category']})" for x in kit.get("sdks", [])),
                 "- Ad formats: " + ", ".join(kit.get("monetization", {}).get("ad_formats", [])),
                 f"- Canvas reference resolution: {ui.get('reference_resolutions')}; camera ortho size: {ui.get('ortho_sizes')}",
                 f"- Physics2D gravity {pr.get('gravity_2d')}, fixed timestep {pr.get('fixed_timestep')}, "
                 f"sorting layers {pr.get('sorting_layers')}, tags {pr.get('tags')}"]
        loc = kit.get("localization") or {}
        if loc.get("system"):
            lines.append(f"- Localization: {loc['system']} {loc.get('languages')} ({loc.get('terms')} terms): "
                         + ", ".join(f"{t.get('term')}={t.get('en', '')!r}" for t in (loc.get("table") or [])[:60]))
        texts = sorted({f"{t['file']}: {t['text'][:50]}" for t in ui.get("texts", [])})
        if texts:
            lines.append("- UI text labels: " + " | ".join(texts[:150]))
        ev = (kit.get("code") or {}).get("event_names") or []
        if ev:
            lines.append("- Analytics event name candidates: " + ", ".join(ev[:80]))
        add("Game kit", "\n".join(lines))

    # ---- audio & visuals ----
    aud = [a for a in assets if a["type"] == "audio" and a.get("subtype") != "middleware"]
    add("Audio", "\n".join(
        f"- {Path(a['path']).name} [{a.get('subtype')}] {round(a['meta'].get('duration') or 0, 1)}s"
        + (f" — {a['meta']['ai_description']}" if a["meta"].get("ai_description") else "") for a in aud[:120]))
    spr = sorted({Path(a["path"]).stem for a in assets if a["type"] == "sprite"})
    tex = sorted({Path(a["path"]).stem for a in assets if a["type"] == "image"})
    feel_f, diff_f = ws / "feel_profile.json", ws / "difficulty.json"
    if feel_f.exists():
        fp_ = json.loads(feel_f.read_text(encoding="utf-8"))
        rows = [f"- {r['param']} = {', '.join(f'{v:g}' for v in r['values'])}" for r in fp_.get("timing_params", [])]
        add("Game feel (measured)", "\n".join(f"- {s}" for s in fp_.get("summary", [])) + "\n\nTiming parameters:\n"
            + "\n".join(rows[:80]))
    if diff_f.exists():
        df = json.loads(diff_f.read_text(encoding="utf-8"))
        add("Difficulty curve (measured)", "Drivers: " + ", ".join(f"{d['feature']} (ρ={d['rho']})" for d in df["drivers"])
            + "\n" + "\n".join(f"- {r['level']}: {r['score']}{' ' + r['tag'] if r['tag'] else ''}" for r in df["levels"]))
    add("Sprite names", ", ".join(spr[:400]))
    add("Texture names", ", ".join(tex[:250]))
    anims = [a for a in assets if a["type"] == "animation"]
    add("Animations", ", ".join(sorted({(a["meta"].get("name") or Path(a["path"]).stem) for a in anims})))

    # ---- code ----
    code_map_file = ws / "code" / "code_map.json"
    vocab: set[str] = set()
    if code_map_file.exists():
        cm = json.loads(code_map_file.read_text(encoding="utf-8"))
        add("Third-party SDKs / libraries", ", ".join(cm.get("third_party_assemblies", [])))
        classes = cm.get("game_classes", [])
        project_used = _used_scripts_preview(ws)  # classes used by scenes/prefabs are listed first

        def rank(c):
            b = " ".join(c["bases"])
            used = 0 if c["name"] in project_used else 1
            return (used, 0 if "MonoBehaviour" in b else 1 if "ScriptableObject" in b else 2, c["name"])
        lines = []
        for c in sorted(classes, key=rank):
            if c["kind"] == "enum":
                vals = [f["name"] for f in c["fields"] if f["name"] != "value__"]
                lines.append(f"- enum {c['name']}: {', '.join(vals[:30])}")
                continue
            fields = [f"{f['name']}:{f['type']}" for f in c["fields"]
                      if not f["const"] and "k__BackingField" not in f["name"]][:15]
            methods = [x["name"] for x in c["methods"] if not x["name"].startswith((".", "<", "get_", "set_"))][:20]
            base = f" : {', '.join(c['bases'])}" if c["bases"] else ""
            lines.append(f"- {c['kind']} {c['name']}{base} | fields: {', '.join(fields)} | methods: {', '.join(methods)}")
        add(f"Game code map ({len(classes)} types; IL2CPP so method bodies are not available)",
            "\n".join(lines)[:32_000])

    # ---- scenes & prefabs ----
    project = ws / "unity_project" / "ExportedProject"
    USED_SCRIPTS.clear()
    if project.is_dir():
        gmap = script_guid_map(project)
        scenes = sorted((project / "Assets").rglob("*.unity"))
        prefabs = sorted((project / "Assets").rglob("*.prefab"))
        body = []
        for s in scenes:
            body.append(f"### Scene {s.stem}\n{summarise_yaml(s, gmap, max_components=80)}")
        add("Scenes (from AssetRipper)", "\n\n".join(body)[:20_000])
        # Prefabs that share the same set of game scripts (≥5, e.g. "Level 1..30") form a group:
        # one compact row each instead of a full summary.
        comp_cache = {p: prefab_components(p, gmap) for p in prefabs}
        signature = {p: frozenset(n for n, _ in c) for p, c in comp_cache.items()}
        sig_count = Counter(s for s in signature.values() if len(s) >= 3)
        grouped = {p for p, s in signature.items() if sig_count.get(s, 0) >= 5}
        if grouped:
            def natural(p):
                return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.stem)]
            rows = [f"- {p.stem}: {compact_row(comp_cache[p])}" for p in sorted(grouped, key=natural)]
            add(f"Level-like prefab group ({len(grouped)} prefabs with the same scripts; "
                "{key=value:count} = how often a nested value appears)", "\n".join(rows)[:25_000])
        body = [f"- **{p.stem}**: " + summarise_yaml(p, gmap, max_components=16, max_fields=8,
                                                       max_names=12).replace("\n", " | ")
                for p in prefabs if p not in grouped and not p.stem.startswith("DebugUI")]
        add(f"Prefabs ({len(prefabs) - len(grouped)} others)", "\n".join(body)[:25_000])

    # ---- text ----
    # Note: IL2CPP string literals (code/strings_text.txt) are not included: the metadata does not say which
    # assembly uses each string, so they are dominated by engine/SDK messages. Scene/prefab data is far better.
    if USED_SCRIPTS:
        add("Game scripts attached in scenes/prefabs", ", ".join(sorted(USED_SCRIPTS)))
    texts = [a for a in assets if a["type"] == "text"]
    if texts:
        lines = []
        for a in texts[:30]:
            f = ws / "output" / a["path"]
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:300].replace("\n", " ⏎ ")
            except OSError:
                head = ""
            lines.append(f"- {Path(a['path']).name}: {head}")
        add("Text assets (first 300 chars)", "\n".join(lines))

    # most useful sections first, so a size cut only loses the least important ones
    order = ["Overview", "Game kit", "Game feel", "Difficulty", "Scenes", "Level-like", "Prefabs", "Game scripts attached", "Audio",
             "Game code map", "Animations",
             "Sprite names", "Texture names", "Text assets", "Third-party"]
    parts.sort(key=lambda p: next((i for i, k in enumerate(order) if p.startswith(f"\n## {k}")), 99))
    doc = "# Game digest\n\nAuto-generated by ConvertGame from the APK. Facts only; nothing inferred.\n" + "".join(parts)
    if len(doc) > MAX_CHARS:
        doc = doc[:MAX_CHARS] + "\n\n…(truncated)\n"
    out = ws / "game_digest.md"
    out.write_text(doc, encoding="utf-8")
    return out
