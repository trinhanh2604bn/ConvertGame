"""Full material capture and layer decomposition for ripped Unity materials.

What a 3D asset looks like in game is not in the mesh or a single texture: the shader mixes several inputs (albedo,
tint, a two-tone shading ramp, rim light, matcap, emission, normal map, outline pass…). Each of those is a *shader
property* on the material, switched on by a keyword or a toggle property. This module records all of it so another
tool can rebuild the look and switch each layer on and off:

  read_material()        every texture slot (+ tiling/offset), float, int, colour, keyword, render queue, tags
  parse_shader()         ShaderLab Properties block: display name, type, default, range, attributes, toggle keyword,
                         enum options, HDR; whether the shader body is only an AssetRipper placeholder
  classify()             properties grouped into semantic layers with on/off state and a confidence
  gltf_material()        the subset glTF/FBX can carry natively (base, normal, occlusion, emission, alpha, unlit)

Only facts read from files are recorded. When a property cannot be placed in a layer it goes to "unknown" so a person
can decide; nothing is guessed silently.
"""

from __future__ import annotations

import re
from pathlib import Path

# Unity package shaders that unity_fix moves out of Assets (their GUIDs are fixed across projects).
PACKAGE_SHADERS = {
    "933532a4fcc9baf4fa0491de14d08ed7": "Universal Render Pipeline/Lit",
    "8d2bb70cbf9db8d4da26e15b26e74248": "Universal Render Pipeline/Simple Lit",
    "650dd9526735d5b46b79224bc6e94025": "Universal Render Pipeline/Unlit",
    "0406db5a14f94604a8c57ccfbc9f3b46": "Universal Render Pipeline/Particles/Unlit",
    "b7839dad95683814aa64166edc107ae2": "Universal Render Pipeline/Particles/Lit",
}
BUILTIN_SHADER_GUIDS = ("0000000000000000f000000000000000", "0000000000000000e000000000000000")
BUILTIN_SHADERS = {46: "Standard", 45: "Standard (Specular setup)"}  # others are reported as builtin:<fileID>

STUB_MARK = "DummyShaderTextExporter"


# ------------------------------------------------------------------ shader index + ShaderLab properties
def shader_index(project: Path) -> dict[str, Path]:
    """GUID → .shader file, including package shaders unity_fix moved to _convertgame_removed/."""
    from .models import _guid
    out: dict[str, Path] = {}
    roots = [project / "Assets", project.parent / "_convertgame_removed", project / "_convertgame_removed"]
    for root in roots:
        if not root.is_dir():
            continue
        for meta in root.rglob("*.shader.meta"):
            g = _guid(meta)
            if g and g not in out:
                out[g] = meta.with_suffix("")
    return out


_PROP = re.compile(
    r"^\s*(?P<attrs>(?:\[[^\]]*\]\s*)*)(?P<name>_?\w+)\s*\(\s*\"(?P<display>[^\"]*)\"\s*,\s*(?P<type>[^)]*?\([^)]*\)|[A-Za-z0-9]+)\s*\)"
    r"\s*=\s*(?P<default>.+?)\s*$", re.M)


def _attr_list(s: str) -> list[str]:
    return [a.strip() for a in re.findall(r"\[([^\]]*)\]", s)]


def _keyword_of(attrs: list[str], name: str) -> dict:
    """Keyword(s) a property switches: [Toggle(KW)], [TCP2HeaderToggle(KW)], [ToggleOff(KW)], [KeywordEnum(A,B)],
    vendor enums like [TCP2MaterialKeywordEnumNoPrefix(Label,KW,Label,KW)]."""
    for a in attrs:
        m = re.match(r"(\w*Toggle\w*)\s*(?:\((\w*)\))?$", a)
        if m:
            kind, kw = m.group(1), m.group(2)
            if "NoKeyword" in kind:
                return {"toggle": True}
            if kind.startswith("ToggleOff"):
                return {"toggle": True, "keyword": kw or f"{name.upper()}_OFF", "inverted": True}
            return {"toggle": True, "keyword": kw or (f"{name.upper()}_ON" if kind == "Toggle" else None)}
        m = re.match(r"KeywordEnum\((.*)\)$", a)
        if m:
            opts = [o.strip() for o in m.group(1).split(",")]
            return {"enum": [{"label": o, "keyword": f"{name.upper()}_{o.upper()}"} for o in opts]}
        m = re.match(r"\w*KeywordEnum\w*\((.*)\)$", a)
        if m:
            items = [o.strip() for o in m.group(1).split(",")]
            pairs = [{"label": items[i], "keyword": None if items[i + 1] == "_" else items[i + 1]}
                     for i in range(0, len(items) - 1, 2)]
            return {"enum": pairs}
        m = re.match(r"(?:TCP2)?Enum\((.*)\)$", a)
        if m and "," in m.group(1):
            items = [o.strip() for o in m.group(1).split(",")]
            try:
                return {"enum": [{"label": items[i], "value": float(items[i + 1])} for i in range(0, len(items) - 1, 2)]}
            except ValueError:
                return {}
    return {}


def parse_shader(path: Path | None, text: str | None = None) -> dict:
    """ShaderLab file → {name, properties[], stub, fallback, tags}. Works on AssetRipper's placeholder files too: they keep
    the Properties block, only the program code is replaced."""
    if text is None:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace") if path else ""
        except OSError:
            text = ""
    name = re.search(r'Shader\s+"([^"]+)"', text)
    body = re.search(r"Properties\s*\{(.*?)\n\s*\}\s*\n", text, re.S)
    props = []
    for m in _PROP.finditer(body.group(1) if body else ""):
        attrs = _attr_list(m.group("attrs"))
        typ = m.group("type").strip()
        rng = re.match(r"Range\(\s*([-\d.e]+)\s*,\s*([-\d.e]+)\s*\)", typ)
        kind = ("Range" if rng else typ.split("(")[0]).strip()
        kind = {"Vector": "Vector", "Color": "Color", "2D": "Texture", "3D": "Texture3D", "Cube": "Cubemap",
                "Float": "Float", "Int": "Int", "Integer": "Int"}.get(kind, kind)
        if any(a.startswith(("TCP2ColorNoAlpha", "HDR")) for a in attrs) or "Color" in m.group("display"):
            if kind == "Vector":
                kind = "Color"
        p = {"name": m.group("name"), "display": m.group("display"), "type": kind,
             "default": m.group("default").strip().rstrip(";"), "attributes": attrs}
        if rng:
            p["range"] = [float(rng.group(1)), float(rng.group(2))]
        if any(a.startswith("HDR") or "(HDR)" in a for a in attrs):
            p["hdr"] = True
        if any(a.startswith("HideInInspector") for a in attrs):
            p["hidden"] = True
        p.update(_keyword_of(attrs, m.group("name")))
        props.append(p)
    tags = dict(re.findall(r'"(\w+)"\s*=\s*"([^"]*)"', (re.search(r"Tags\s*\{([^}]*)\}", text) or [None, ""])[1] or ""))
    fb = re.search(r'Fallback\s+"([^"]+)"', text, re.I)
    return {"name": name.group(1) if name else (Path(path).stem if path else None), "properties": props,
            "stub": STUB_MARK in text or "//DummyShader" in text, "fallback": fb.group(1) if fb else None, "tags": tags}


# ------------------------------------------------------------------ material
def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() and abs(f) < 1e9 else round(f, 6)


def read_material(path: Path, tex_index: dict, shaders: dict | None = None) -> dict:
    """.mat (AssetRipper/Unity YAML) → complete record. Texture paths are absolute; the pack rewrites them."""
    from .models import _g
    from .physics import _load
    body = next((b for t, _, b in _load(path) if t == "Material"), {})
    sp = body.get("m_SavedProperties") or {}

    def entries(key):
        """Unity writes either a map ("_MainTex:") or a list of one-key maps ("- _MainTex:")."""
        v = sp.get(key) or []
        if isinstance(v, dict):
            yield from v.items()
            return
        for e in v:
            if isinstance(e, dict):
                yield from e.items()

    textures = {}
    for slot, v in entries("m_TexEnvs"):
        v = v or {}
        ref = v.get("m_Texture") or {}
        g = _g(ref.get("guid"))
        sc, of = v.get("m_Scale") or {}, v.get("m_Offset") or {}
        textures[slot] = {"guid": g, "file": str(tex_index[g]) if g in tex_index else None,
                          "missing": bool(g) and g not in tex_index,
                          "st": [_num(sc.get("x", 1)), _num(sc.get("y", 1)), _num(of.get("x", 0)), _num(of.get("y", 0))]}
    floats = {k: _num(v) for k, v in entries("m_Floats")}
    ints = {k: _num(v) for k, v in entries("m_Ints")}
    colors = {k: [_num((v or {}).get(c, 0)) for c in "rgba"] for k, v in entries("m_Colors")}
    valid = list(body.get("m_ValidKeywords") or [])
    invalid = list(body.get("m_InvalidKeywords") or [])
    legacy = body.get("m_ShaderKeywords")
    if isinstance(legacy, str) and legacy.strip():
        valid += [k for k in legacy.split() if k not in valid]
    sref = body.get("m_Shader") or {}
    sg, sfid = _g(sref.get("guid")), sref.get("fileID")
    shader = {"guid": sg, "fileID": sfid, "file": None, "name": None, "stub": None, "source": "missing"}
    if shaders and sg in shaders:
        info = parse_shader(shaders[sg])
        shader.update(file=str(shaders[sg]), name=info["name"], stub=info["stub"],
                      source="placeholder (Properties only)" if info["stub"] else "shaderlab")
    elif sg in PACKAGE_SHADERS:
        shader.update(name=PACKAGE_SHADERS[sg], source="unity package")
    elif sg in BUILTIN_SHADER_GUIDS:
        shader.update(name=BUILTIN_SHADERS.get(int(sfid or 0), f"builtin:{sfid}"), source="unity built-in")
    return {"name": body.get("m_Name") or path.stem, "file": str(path), "shader": shader, "textures": textures,
            "floats": floats, "ints": ints, "colors": colors, "keywords": valid, "keywords_inactive": invalid,
            "render_queue": _num(body.get("m_CustomRenderQueue", -1)),
            "tags": body.get("stringTagMap") or {}, "disabled_passes": body.get("disabledShaderPasses") or []}


# ------------------------------------------------------------------ layers
# (layer id, label, how it combines, regex on property name). Order matters: first match wins.
LAYER_RULES = [
    ("outline", "Outline (viền ngoài)", "extra pass: inverted hull drawn behind the mesh", r"outline|normalssource|normalsuvtype"),
    ("reflection", "Reflection / environment", "add: environment reflection × fresnel × mask", r"reflect|fresnel"),
    ("rim", "Rim light (viền sáng)", "add: colour × fresnel(view, normal) [× light mask]", r"rim"),
    ("matcap", "MatCap", "add or replace: texture sampled by view-space normal, × mask", r"matcap"),
    ("emission", "Emission (phát sáng)", "add: emission colour × emission map channel", r"emiss|glow"),
    ("normal", "Normal map", "perturb shading normal", r"bump|normal(?!s?source)|_nrm"),
    ("occlusion", "Ambient occlusion", "multiply indirect light", r"occlusion|^_ao"),
    ("specular", "Specular / gloss", "add: highlight from main light (GGX or toon size/smoothing)",
     r"spec|gloss|smooth|metal|rough"),
    ("shading", "Shading ramp / đổ màu (gradient sáng→tối)",
     "lighting: N·L remapped by ramp (threshold/smoothing/bands or ramp texture) → lerp(shadow colour, highlight colour)",
     r"ramp|shade|shadow(?!s?off)|_hcolor|_scolor|gradient|toon|band|_1st|_2nd|_light(?:color|attenuation)?$"),
    ("indirect", "Ambient / indirect light", "add: ambient (sky/equator/ground) × strength", r"indirect|ambient"),
    ("detail", "Detail map", "multiply/overlay detail albedo", r"detail"),
    ("vertex_color", "Vertex colour", "multiply albedo by mesh vertex colour", r"vertex|vcolor"),
    ("base", "Base / albedo + tint", "albedo texture × base colour", r"basemap|maintex|basecolor|^_color$|albedo|tint|maincolor|"
                                                                      r"_texture$|^_tex$|diffuse"),
    ("surface", "Surface (alpha, cull, blend)", "render state: cull, depth write, alpha clip, blend",
     r"cull|zwrite|ztest|cutoff|blend|surface|alphatest|^_alpha|queue|renderingmode|receiveshadow|mobilemode|stencil"),
]
LAYER_ORDER = [r[0] for r in LAYER_RULES]
ALWAYS_ON = {"base", "surface", "shading", "indirect"}


def _layer_for(name: str) -> str | None:
    n = name.lower()
    for lid, _, _, rx in LAYER_RULES:
        if re.search(rx, n):
            return lid
    return None


def _value(mat: dict, name: str):
    if name in mat["textures"]:
        return {"kind": "texture", **mat["textures"][name]}
    if name in mat["colors"]:
        return {"kind": "color", "value": mat["colors"][name]}
    if name in mat["floats"]:
        return {"kind": "float", "value": mat["floats"][name]}
    if name in mat["ints"]:
        return {"kind": "int", "value": mat["ints"][name]}
    return None


def classify(mat: dict, shader: dict | None) -> dict:
    """Group every property of the material into layers. Each layer: id, label, blend, enabled, gate (what switches it),
    params [{name, display, type, value, default, range, keyword…}], textures, confidence."""
    shader = shader or {"properties": [], "stub": None}
    sprops = {p["name"]: p for p in shader.get("properties") or []}
    names = list(sprops) + [n for n in (*mat["textures"], *mat["colors"], *mat["floats"], *mat["ints"]) if n not in sprops]
    # m_InvalidKeywords are keywords switched on in the material that the (placeholder) shader does not declare:
    # they are still on, so both lists count as "set".
    kws = set(mat["keywords"]) | set(mat["keywords_inactive"])
    layers: dict[str, dict] = {}
    unknown = []
    for name in names:
        sp = sprops.get(name, {})
        val = _value(mat, name)
        entry = {"name": name, "display": sp.get("display"), "type": sp.get("type") or (val or {}).get("kind"),
                 "default": sp.get("default"), "in_material": val is not None}
        if val:
            entry.update({k: v for k, v in val.items() if k != "kind"})
        for k in ("range", "hdr", "hidden", "keyword", "enum", "toggle", "inverted"):
            if k in sp:
                entry[k] = sp[k]
        if "enum" in sp and val is not None and isinstance(val.get("value"), (int, float)):
            opts = sp["enum"]
            if opts and "value" in opts[0]:
                hit = next((o for o in opts if o.get("value") == val["value"]), None)
                entry["selected"] = hit["label"] if hit else None
            elif opts and 0 <= int(val["value"]) < len(opts):
                entry["selected"] = opts[int(val["value"])]["label"]
        lid = _layer_for(name)
        if lid is None and sp.get("display"):
            lid = _layer_for(sp["display"].replace(" ", ""))
        if lid is None:
            unknown.append(entry)
            continue
        lay = layers.setdefault(lid, {"id": lid, "params": [], "gates": []})
        lay["params"].append(entry)
        if entry.get("toggle") or (entry.get("keyword") and entry.get("type") in ("Float", "Range", "Int", None)):
            lay["gates"].append(entry)
    out = []
    for lid, label, blend, _ in LAYER_RULES:
        if lid not in layers:
            continue
        lay = layers[lid]

        def gate_state(g):
            kw, v = g.get("keyword"), g.get("value")
            if v is None:  # not saved in the material: the shader default applies
                try:
                    v = float(str(g.get("default")).split()[0])
                except (TypeError, ValueError, IndexError):
                    v = None
            if kw and kw in kws:
                return (not g.get("inverted")), f"keyword {kw} bật", "high"
            if v is not None and g.get("toggle"):
                on = float(v) != 0  # [ToggleOff(KW)]: value 1 = feature on, keyword absent
                why, conf = f"toggle {g['name']} = {v}", "high" if not kw else "medium"
                if kw and on and not g.get("inverted"):
                    why, conf = why + f" nhưng keyword {kw} không có trong material", "low"
                return on, why, conf
            if kw:
                return bool(g.get("inverted")), f"keyword {kw} không bật", "high"
            return None, None, None

        states = [(g["name"], *gate_state(g)) for g in lay["gates"]]
        features = [{"gate": n, "enabled": on, "why": w} for n, on, w, _ in states if on is not None]
        enabled, why, conf = None, None, "medium"
        if lid not in ALWAYS_ON and features:
            _, enabled, why, conf = next(s for s in states if s[1] is not None)
            features = features[1:]
        sname = ((mat.get("shader") or {}).get("name") or shader.get("name") or "").lower()
        if lid in ("shading", "indirect") and "unlit" in sname and "toony" not in sname:
            enabled, why, conf = False, "shader Unlit: không tính ánh sáng", "high"
        if enabled is None:
            texs = [p for p in lay["params"] if p.get("type") in ("Texture", "texture") and p.get("guid")]
            if lid in ALWAYS_ON:
                enabled, why = True, "lớp nền của shader (luôn chạy)"
            elif texs:
                enabled, why, conf = True, f"có texture {texs[0]['name']}", "medium"
            else:
                enabled, why, conf = False, "không có texture/toggle bật", "low"
        if lid == "normal" and enabled and not any(p.get("guid") for p in lay["params"] if p.get("type") in ("Texture", "texture")):
            why += " (không gán texture: không có tác dụng)"
        out.append({"id": lid, "label": label, "blend": blend, "enabled": enabled, "why": why, "confidence": conf,
                    "gate": [g["name"] for g in lay["gates"]], "features": features, "params": lay["params"]})
    return {"layers": out, "unknown": unknown, "keywords": mat["keywords"]}


# ------------------------------------------------------------------ shader family notes (formula hints for the hand-off)
FAMILY_NOTES = {
    "Toony Colors Pro 2": (
        "Toon shader thương mại (JMO Assets). Công thức chính theo tài liệu TCP2: ndl = dot(N, L); "
        "ramp = smoothstep(_RampThreshold - _RampSmoothing/2, _RampThreshold + _RampSmoothing/2, ndl*0.5+0.5) "
        "(hoặc bands/texture tuỳ _RampType); màu = albedo × lerp(_SColor, _HColor, ramp) × màu đèn; "
        "rim = _RimColor × smoothstep(_RimMin, _RimMax, 1 - dot(N, V)) [× ndl nếu Light-based Mask]; "
        "matcap cộng thêm (hoặc thay thế khi _MatCapType = 1) × mask; outline là pass vẽ lại mesh phình theo pháp tuyến, "
        "cull front. Bản xuất chỉ có Properties, phần code cần viết lại theo mô tả này."),
    "Universal Render Pipeline/Lit": "URP Lit PBR chuẩn: glTF metallic-roughness mô tả được gần đúng.",
    "Universal Render Pipeline/Simple Lit": "Blinn-Phong của URP: base × diffuse + specular (_SpecColor, smoothness).",
    "Universal Render Pipeline/Unlit": "Không chiếu sáng: màu = base map × base colour (KHR_materials_unlit).",
    "Shader Graphs": "Shader Graph đã biên dịch: chỉ còn Properties; đồ thị node gốc không có trong bản build.",
}


def family_note(shader_name: str | None) -> str | None:
    for k, v in FAMILY_NOTES.items():
        if shader_name and shader_name.startswith(k):
            return v
    return None


# ------------------------------------------------------------------ what glTF / FBX can carry
def _first_tex(mat: dict, *slots):
    for s in slots:
        t = mat["textures"].get(s)
        if t and t.get("file"):
            return s, t
    return None, None


def gltf_material(mat: dict, layers: dict) -> dict:
    """models.to_glb material dict from the captured record + layer states (only enabled layers are baked in)."""
    on = {lay["id"]: lay["enabled"] for lay in layers["layers"]}
    slot, base = _first_tex(mat, "_BaseMap", "_MainTex", "_MainTexture", "_BaseTexture", "_Albedo", "_AlbedoMap", "_Diffuse")
    color = next((mat["colors"][c] for c in ("_BaseColor", "_Color", "_MainColor", "_Tint", "_TintColor") if c in mat["colors"]),
                 [1.0, 1.0, 1.0, 1.0])
    out = {"name": mat["name"], "texture": Path(base["file"]) if base else None, "st": base["st"] if base else None,
           "color": [float(c) for c in color]}
    if on.get("normal"):
        _, n = _first_tex(mat, "_BumpMap", "_NormalMap", "_Normal")
        if n:
            out.update(normal=Path(n["file"]), normal_st=n["st"], normal_scale=mat["floats"].get("_BumpScale", 1))
    if on.get("occlusion"):
        _, o = _first_tex(mat, "_OcclusionMap")
        if o:
            out.update(occlusion=Path(o["file"]), occlusion_strength=mat["floats"].get("_OcclusionStrength", 1))
    if on.get("emission"):
        ec = mat["colors"].get("_EmissionColor")
        if ec:
            out["emissive"] = ec[:3]
            _, e = _first_tex(mat, "_EmissionMap")
            if e:
                out.update(emission=Path(e["file"]), emission_st=e["st"])
    sname = (mat["shader"].get("name") or "").lower()
    if "unlit" in sname and "toony" not in sname:
        out["unlit"] = True
    kws = set(mat["keywords"]) | set(mat["keywords_inactive"])
    surface = mat["floats"].get("_Surface", 0)
    if "_ALPHATEST_ON" in kws or mat["floats"].get("_AlphaClip") == 1:
        out.update(alpha_mode="MASK", alpha_cutoff=mat["floats"].get("_Cutoff", 0.5))
    elif surface == 1 or "_SURFACE_TYPE_TRANSPARENT" in kws or (isinstance(mat["render_queue"], int) and mat["render_queue"] >= 3000) \
            or "transparent" in sname:
        out["alpha_mode"] = "BLEND"
    cull = mat["floats"].get("_Cull")
    out["double_sided"] = cull == 0 if cull is not None else True
    uses_vc = on.get("vertex_color") or "vertex color" in sname or any("VERTEX" in k and "COLOR" in k for k in kws)
    out["vertex_colors"] = "COLOR_0" if uses_vc else "_UNITY_COLOR"
    return out
