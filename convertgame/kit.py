"""Game-making kit: everything besides art/audio a team needs to rebuild the game, plus a readiness checklist.

Outputs (workspace/output/kit/ and workspace/kit.json, kit.md):
- app identity:   package, name, version, orientation, SDK levels, permissions, launcher icon (from the APK itself)
- sdk stack:      ads / mediation, analytics, attribution, IAP, crash, haptics, tween, localization… (with evidence)
- monetization:   ad formats, IAP products, publisher config files (TTP, Unity IAP catalog…)
- project setup:  reference resolution, camera size, orientation, color space, layers, sorting layers, physics, timestep
- ui text:        every text label in prefabs/scenes, font used, text colors; localization languages + terms (I2 / CSV)
- art style:      color palette of the sprites (palette.png + hex), text colors
- vfx:            particle systems (lifetime, speed, size, rate, max) per prefab
- events/keys:    candidate analytics event names and save keys from code string literals
- checklist:      have / partial / missing for each ingredient, with how to fill the gap
"""

from __future__ import annotations

import collections
import io
import json
import re
import zipfile
from pathlib import Path

from .axml import ORIENTATION, parse_arsc, parse_axml

# (name, category, substrings searched in APK paths, manifest components, assemblies and asset paths)
SDK_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("Google AdMob", "ads", ("com.google.android.gms.ads", "googlemobileads")),
    ("AppLovin MAX", "ads", ("com.applovin", "maxsdk")),
    ("ironSource / LevelPlay", "ads", ("com.ironsource", "com.unity3d.mediation", "levelplay")),
    ("Unity Ads", "ads", ("com.unity3d.ads", "unityengine.advertisements", "com.unity3d.services.ads")),
    ("Meta Audience Network", "ads", ("com.facebook.ads",)),
    ("Pangle (ByteDance)", "ads", ("com.bytedance.sdk", "buadsdk", "pangle")),
    ("Mintegral", "ads", ("com.mbridge",)),
    ("Liftoff / Vungle", "ads", ("com.vungle",)),
    ("InMobi", "ads", ("com.inmobi",)),
    ("Chartboost", "ads", ("com.chartboost",)),
    ("DT Exchange / Fyber", "ads", ("com.fyber",)),
    ("Moloco", "ads", ("com.moloco",)),
    ("BidMachine", "ads", ("io.bidmachine",)),
    ("Yandex Ads", "ads", ("com.yandex.mobile.ads",)),
    ("Amazon APS", "ads", ("com.amazon.device.ads",)),
    ("Google UMP (consent)", "privacy", ("com.google.android.ump",)),
    ("Firebase Analytics", "analytics", ("com.google.firebase.analytics", "firebase.analytics")),
    ("Firebase Crashlytics", "crash", ("crashlytics",)),
    ("Firebase Remote Config", "live-ops", ("firebase.remoteconfig", "firebase-remoteconfig")),
    ("Firebase Messaging", "live-ops", ("firebase.messaging", "firebase-messaging")),
    ("AppsFlyer", "attribution", ("com.appsflyer", "appsflyer")),
    ("Adjust", "attribution", ("com.adjust.sdk",)),
    ("Singular", "attribution", ("com.singular.sdk",)),
    ("Tenjin", "attribution", ("com.tenjin",)),
    ("GameAnalytics", "analytics", ("gameanalytics",)),
    ("Facebook SDK", "analytics", ("com.facebook.facebookactivity", "com.facebook.facebookcontentprovider",
                                   "facebook.unity", "com.facebook.sdk.applicationid")),
    ("Elephant (Rollic)", "analytics", ("elephant",)),
    ("TTP publishing SDK (CrazyLabs/TabTale)", "publisher", ("ttp/configurations", "com.tabtale")),
    ("Google Play Billing", "iap", ("com.android.billingclient", "com.android.vending.billing")),
    ("Unity IAP", "iap", ("unityengine.purchasing",)),
    ("Google Play Games", "platform", ("com.google.android.gms.games",)),
    ("Google Play In-App Review", "platform", ("play.core.review", "com.google.android.play.review")),
    ("Google Play Asset Delivery", "platform", ("com.google.android.play.core.assetpacks", "assetpacks")),
    ("Unity Gaming Services", "backend", ("unity.services.core",)),
    ("PlayFab", "backend", ("playfab",)),
    ("Photon", "backend", ("photon",)),
    ("Nice Vibrations (Lofelt)", "haptics", ("niceviberations", "nicevibrations")),
    ("DOTween", "tween", ("dotween",)),
    ("LeanTween", "tween", ("leantween",)),
    ("Feel / MoreMountains", "feel", ("moremountains",)),
    ("Spine runtime", "animation", ("spine-unity", "spine.unity")),
    ("Unity 2D Animation", "animation", ("unity.2d.animation",)),
    ("TextMeshPro", "ui", ("unity.textmeshpro",)),
    ("Unity UI Extensions", "ui", ("unityuiextensions",)),
    ("I2 Localization", "localization", ("i2languages", "i2.loc")),
    ("Unity Localization", "localization", ("unity.localization",)),
    ("Odin Inspector / Serializer", "tooling", ("sirenix",)),
    ("Newtonsoft Json", "tooling", ("newtonsoft.json",)),
    ("Addressables", "content", ("unity.resourcemanager", "unity.addressables")),
    ("URP", "render", ("unity.renderpipelines.universal",)),
    ("Cinemachine", "camera", ("cinemachine",)),
]
AD_FORMATS = {"banner": "Banner", "interstitial": "Interstitial", "rewardedinterstitial": "Rewarded interstitial",
              "rewarded": "Rewarded video", "openad": "App open", "appopen": "App open", "native": "Native",
              "mrec": "MREC"}
EVENT_WORDS = re.compile(r"(level|stage|ads?|rv|inter|banner|reward|purchase|iap|start|complete|fail|win|lose|"
                         r"tutorial|booster|coin|gem|shop|daily|spin|unlock|retry|revive|session|install|rate)",
                         re.I)
DOC = re.compile(r"^--- !u!(\d+) &(-?\d+)[^\n]*\n", re.M)


# ---------------------------------------------------------------- APK reading
def open_apks(source: Path) -> list[tuple[str, zipfile.ZipFile]]:
    """(name, ZipFile) for every APK in `source` (APK or XAPK/APKS/APKM container); base APK first."""
    source = Path(source)
    if not source.is_file() or not zipfile.is_zipfile(source):
        return []
    outer = zipfile.ZipFile(source)
    inner = [n for n in outer.namelist() if n.lower().endswith(".apk")]
    if not inner:
        return [(source.name, outer)]
    apks = [(n, zipfile.ZipFile(io.BytesIO(outer.read(n)))) for n in inner]
    # the base APK is the one with resources.arsc and no "split" attribute; config splits only hold libs/res
    apks.sort(key=lambda t: ("resources.arsc" not in t[1].namelist(), "config." in t[0].lower(), t[0]))
    return apks


def app_identity(source: Path, out_dir: Path) -> dict:
    apks = open_apks(source)
    if not apks:
        return {"error": f"không đọc được APK gốc ({source})"}
    name, base = apks[0]
    info: dict = {"apk": name, "split_apks": [n for n, _ in apks[1:]]}
    try:
        els = parse_axml(base.read("AndroidManifest.xml"))
    except (KeyError, ValueError) as e:
        return {"error": f"AndroidManifest.xml: {e}"}
    table = None
    try:
        table = parse_arsc(base.read("resources.arsc"))
    except (KeyError, ValueError):
        pass
    root = els[0].attrs if els else {}
    info.update(package=root.get("package"), version_name=str(root.get("versionName", "")),
                version_code=root.get("versionCode"))
    for e in els:
        if e.tag == "uses-sdk":
            info.update(min_sdk=e.attrs.get("minSdkVersion"), target_sdk=e.attrs.get("targetSdkVersion"))
    info["permissions"] = sorted({e.attrs.get("name") for e in els if e.tag.startswith("uses-permission")
                                  and e.attrs.get("name")})
    info["features"] = sorted({str(e.attrs.get("name") or f"glEs {e.attrs.get('glEsVersion')}")
                               for e in els if e.tag == "uses-feature"})
    app = next((e.attrs for e in els if e.tag == "application"), {})
    label = app.get("label")
    info["app_name"] = (table.string(label) if table else None) or label
    if table and isinstance(label, str) and label.startswith("@"):
        langs = sorted({v.language for v in table.resolve(label) if v.language})
        if langs:
            info["app_name_languages"] = {lg: table.string(label, lg) for lg in langs}
    acts = [e.attrs for e in els if e.tag in ("activity", "activity-alias") and "screenOrientation" in e.attrs]
    main = next((a for a in acts if "unity" in str(a.get("name", "")).lower()), acts[0] if acts else None)
    if main:
        o = main["screenOrientation"]
        info["orientation"] = ORIENTATION.get(o, o) if isinstance(o, int) else o
        info["main_activity"] = main.get("name")
    info["components"] = sorted({str(e.attrs.get("name")) for e in els
                                 if e.tag in ("activity", "service", "receiver", "provider", "meta-data")
                                 and e.attrs.get("name")})
    # launcher icon (+ adaptive layers)
    if table:
        icons = {}
        for key in ("icon", "roundIcon"):
            f = table.best_file(app.get(key))
            if f:
                icons[key] = f
        out_dir.mkdir(parents=True, exist_ok=True)
        saved = _save_icon(base, table, icons.get("icon"), out_dir / "app_icon.png")
        if saved:
            info["icon"] = "kit/app_icon.png"
        if icons.get("roundIcon") and icons.get("roundIcon") != icons.get("icon"):
            if _save_icon(base, table, icons["roundIcon"], out_dir / "app_icon_round.png"):
                info["icon_round"] = "kit/app_icon_round.png"
        info["icon_source"] = icons
    info["_all_names"] = sorted({n for _, z in apks for n in z.namelist()})
    return info


def _save_icon(apk: zipfile.ZipFile, table, path: str | None, dest: Path) -> bool:
    from PIL import Image

    if not path:
        return False
    try:
        data = apk.read(path)
    except KeyError:
        return False
    if path.endswith(".xml"):  # adaptive icon: <background>/<foreground> drawables
        layers = {}
        try:
            for e in parse_axml(data):
                if e.tag in ("background", "foreground") and e.attrs.get("drawable"):
                    layers[e.tag] = table.best_file(e.attrs["drawable"])
        except ValueError:
            return False
        img = None
        for tag in ("background", "foreground"):
            f = layers.get(tag)
            if not f or not f.endswith((".png", ".webp")):
                continue
            layer = Image.open(io.BytesIO(apk.read(f))).convert("RGBA").resize((432, 432))
            img = layer if img is None else Image.alpha_composite(img, layer)
        if img is None:
            return False
        img = img.crop((72, 72, 360, 360))  # adaptive icons show the centre 66 %
        img.save(dest)
        return True
    try:
        Image.open(io.BytesIO(data)).save(dest)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- SDKs / monetization
def sdk_stack(haystack: list[str]) -> list[dict]:
    low = [h.lower() for h in haystack]
    out = []
    for name, cat, pats in SDK_RULES:
        hit = next((h for h in low for p in pats if p in h), None)
        if hit:
            out.append({"name": name, "category": cat, "evidence": hit[:120]})
    return out


def _scalars(d, prefix="", out=None, limit=40):
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            if len(out) >= limit:
                break
            _scalars(v, f"{prefix}{k}.", out, limit)
    elif isinstance(d, list):
        if d and all(not isinstance(x, (dict, list)) for x in d):
            out[prefix[:-1]] = d[:8]
        else:
            for i, v in enumerate(d[:5]):
                _scalars(v, f"{prefix}{i}.", out, limit)
    elif len(out) < limit:
        key = prefix[:-1]
        if isinstance(d, str) and len(d) > 8 and SECRET.search(key.rsplit(".", 1)[-1]):
            d = d[:4] + "…(ẩn)"  # API keys / client ids stay in the original file, not in reports sent to AI
        out[key] = d if not isinstance(d, str) else d[:120]
    return out


SECRET = re.compile(r"(api_?key|secret|token|client_?id|password|devkey|app_?key|sdk_?key|key$)", re.I)


def missing_font_files(fonts_used: list, font_files: list[str]) -> list[str]:
    """Font families used by TMP assets (e.g. 'LilitaOne-Regular Outline 120 SDF') without a TTF/OTF in the build."""
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    have = {norm(Path(f).stem) for f in font_files}
    have |= {norm(re.sub(r"-?(regular|bold|medium|light|extrabold|black|italic)$", "", Path(f).stem, flags=re.I))
             for f in font_files}
    out = []
    for name, _n in fonts_used:
        fam = re.sub(r"\s*(outline.*|sdf.*|_extended.*)$", "", name, flags=re.I).strip()
        base = re.sub(r"-?(regular|bold|medium|light|extrabold|black|italic)$", "", fam, flags=re.I)
        if norm(fam) not in have and norm(base) not in have and fam not in out:
            out.append(fam)
    return out


def monetization(ws: Path, names: list[str], code_classes: list[str]) -> dict:
    loose = ws / "output" / "loose"
    configs = []
    for f in sorted(loose.rglob("*.json")) if loose.is_dir() else []:
        rel = f.relative_to(loose).as_posix()
        if "__macosx" in rel.lower() or "/templateconfig/" in rel.lower():
            continue
        if not re.search(r"ad|banner|interstitial|reward|billing|iap|purchas|ecpm|analytics|promotion|rateus|"
                         r"popup|remote|config", f.stem, re.I):
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            continue
        configs.append({"file": rel, "values": _scalars(data)})
    formats = set()
    for s in [c["file"] for c in configs] + code_classes:
        k = re.sub(r"[^a-z]", "", s.lower())
        for w, label in AD_FORMATS.items():
            if w in k and not (w == "rewarded" and "rewardedinterstitial" in k):
                formats.add(label)
    products = []
    cat = ws / "output" / "unity" / "text" / "IAPProductCatalog.json"
    if cat.exists():
        try:
            products = json.loads(cat.read_text(encoding="utf-8")).get("products") or []
        except ValueError:
            pass
    return {"ad_formats": sorted(formats), "iap_products": products, "configs": configs[:40]}


def code_candidates(ws: Path, package: str | None) -> dict:
    """Analytics event / save key / product id candidates from IL2CPP string literals."""
    f = ws / "code" / "stringliteral.json"
    if not f.exists():
        return {}
    try:
        lits = [x.get("value", "") for x in json.loads(f.read_text(encoding="utf-8"))]
    except ValueError:
        return {}
    events, keys, products = set(), set(), set()
    for s in lits:
        if not s or len(s) > 48 or not s.isascii():
            continue
        if package and s.startswith(package + ".") and re.fullmatch(r"[\w.]+", s):
            products.add(s)
        elif re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+){1,5}", s) and EVENT_WORDS.search(s):
            events.add(s)
        elif re.fullmatch(r"[A-Z][A-Za-z0-9]+(_[A-Za-z0-9]+)*", s) and re.search(
                r"(Level|Coin|Gem|Sound|Music|Vibrat|Haptic|Tutorial|Unlock|Best|Score|Save|Progress|Booster)", s) \
                and len(s) >= 6:
            keys.add(s)
    return {"event_names": sorted(events)[:300], "save_keys": sorted(keys)[:300], "product_ids": sorted(products)}


# ---------------------------------------------------------------- Unity project scan
def _yaml_field(text: str, name: str):
    m = re.search(rf"^\s*{re.escape(name)}: ?(.*)$", text, re.M)
    return m.group(1).strip() if m else None


def project_settings(project: Path) -> dict:
    ps = project / "ProjectSettings"
    out: dict = {}
    t = (ps / "ProjectSettings.asset").read_text("utf-8", "replace") if (ps / "ProjectSettings.asset").exists() else ""
    if t:
        orient = {"0": "portrait", "1": "portraitUpsideDown", "2": "landscapeRight", "3": "landscapeLeft",
                  "4": "autoRotation"}
        out.update(product_name=_yaml_field(t, "productName"), company_name=_yaml_field(t, "companyName"),
                   default_orientation=orient.get(_yaml_field(t, "defaultScreenOrientation") or "", None),
                   color_space={"0": "gamma", "1": "linear"}.get(_yaml_field(t, "m_ActiveColorSpace") or "", None),
                   unity_splash=_yaml_field(t, "m_ShowUnitySplashScreen"),
                   splash_background=_yaml_field(t, "m_SplashScreenBackgroundColor"),
                   bundle_version=_yaml_field(t, "bundleVersion"))
    tm = (ps / "TagManager.asset").read_text("utf-8", "replace") if (ps / "TagManager.asset").exists() else ""
    if tm:
        tags = re.search(r"tags:\n((?:\s+- .*\n)*)", tm)
        out["tags"] = [x.strip()[2:] for x in tags.group(1).splitlines()] if tags else []
        lay = re.search(r"layers:\n((?:\s+- .*\n)*)", tm)
        out["layers"] = [x.strip()[2:] for x in lay.group(1).splitlines() if x.strip() != "-"] if lay else []
        out["layers"] = [x for x in out["layers"] if x]
        out["sorting_layers"] = re.findall(r"- name: (.+)\n\s+uniqueID", tm)
    p2 = ps / "Physics2DSettings.asset"
    if p2.exists():
        g = re.search(r"m_Gravity: \{x: ([-\d.e]+), y: ([-\d.e]+)", p2.read_text("utf-8", "replace"))
        if g:
            out["gravity_2d"] = [float(g.group(1)), float(g.group(2))]
    tmgr = ps / "TimeManager.asset"
    if tmgr.exists():
        tt = tmgr.read_text("utf-8", "replace")
        m = re.search(r"Fixed Timestep: ([\d.e-]+)\s*$", tt, re.M)
        if m:
            out["fixed_timestep"] = float(m.group(1))
        else:
            c = re.search(r"Fixed Timestep:\s*\n\s*m_Count: (\d+)", tt)
            if c:  # 2022+: rational with 141120000 ticks per second
                out["fixed_timestep"] = round(int(c.group(1)) / 141120000, 5)
    return out


def scan_scenes(project: Path) -> dict:
    """UI texts, canvas reference resolutions, camera sizes, particle systems from prefabs and scenes."""
    assets = project / "Assets"
    guid_name = {}
    for meta in assets.rglob("*.meta"):
        try:
            head = meta.read_text("utf-8", "replace")[:300]
        except OSError:
            continue
        m = re.search(r"guid: ([0-9a-f]{32})", head)
        if m:
            guid_name[m.group(1)] = Path(meta.name[:-5]).stem
    texts, particles = [], []
    res, ortho, colors, fonts = (collections.Counter() for _ in range(4))
    files = sorted(list(assets.rglob("*.prefab")) + list(assets.rglob("*.unity")))
    for f in files:
        text = f.read_text("utf-8", "replace")
        docs = DOC.split(text)
        names = {}
        objs = []
        for i in range(1, len(docs) - 2, 3):
            cls, fid, body = docs[i], docs[i + 1], docs[i + 2]
            if cls == "1":
                n = _yaml_field(body, "m_Name")
                names[fid] = (n or "").strip("'\"")
            objs.append((cls, body))
        owner = lambda b: names.get((re.search(r"m_GameObject: \{fileID: (-?\d+)", b) or [None, ""])[1], "")
        for cls, body in objs:
            if cls == "114":
                m = re.search(r"^  m_text: (.*(?:\n    .*)*)", body, re.M)
                if m:
                    raw = m.group(1).strip()
                    try:
                        import yaml
                        val = yaml.safe_load(raw)
                    except Exception:
                        val = raw
                    val = str(val if val is not None else "").strip()
                    fg = re.search(r"m_fontAsset: \{fileID: -?\d+, guid: ([0-9a-f]{32})", body)
                    font = guid_name.get(fg.group(1)) if fg else None
                    col = re.search(r"m_fontColor: \{r: ([\d.]+), g: ([\d.]+), b: ([\d.]+), a: ([\d.]+)\}", body)
                    hexcol = "#%02X%02X%02X" % tuple(round(float(col.group(k)) * 255) for k in (1, 2, 3)) if col else None
                    size = _yaml_field(body, "m_fontSize")
                    if val:
                        texts.append({"file": f.stem, "object": owner(body), "text": val[:200], "font": font,
                                      "color": hexcol, "size": size})
                    if font:
                        fonts[font] += 1
                    if hexcol:
                        colors[hexcol] += 1
                r = re.search(r"m_ReferenceResolution: \{x: (\d+), y: (\d+)\}", body)
                if r and _yaml_field(body, "m_UiScaleMode") == "1":  # Scale With Screen Size
                    res[f"{r.group(1)}x{r.group(2)}"] += 1
            elif cls == "20":
                if _yaml_field(body, "orthographic") == "1":
                    ortho[_yaml_field(body, "orthographic size")] += 1
            elif cls == "198":
                particles.append({"file": f.stem, "object": owner(body), **_particle(body)})
    return {"texts": texts, "reference_resolutions": res.most_common(), "ortho_sizes": ortho.most_common(),
            "text_colors": colors.most_common(16), "fonts_used": fonts.most_common(), "particles": particles,
            "scanned_files": len(files)}


def _particle(body: str) -> dict:
    def scalar(module_key: str):
        m = re.search(rf"{module_key}:\s*\n\s+serializedVersion: \d+\s*\n\s+minMaxState: (\d+)\s*\n\s+scalar: ([-\d.e]+)"
                      rf"(?:\s*\n\s+minScalar: ([-\d.e]+))?", body)
        if not m:
            return None
        lo, hi = m.group(3), m.group(2)
        return f"{float(lo):g}–{float(hi):g}" if m.group(1) == "3" and lo else f"{float(hi):g}"
    out = {"duration": _yaml_field(body, "lengthInSec"), "loop": _yaml_field(body, "looping") == "1",
           "max_particles": _yaml_field(body, "maxNumParticles")}
    for k, key in (("lifetime", "startLifetime"), ("speed", "startSpeed"), ("size", "startSize"),
                   ("rate", "rateOverTime")):
        out[k] = scalar(key)
    bursts = re.findall(r"countCurve:\s*\n\s+serializedVersion: \d+\s*\n\s+minMaxState: \d+\s*\n\s+scalar: ([\d.]+)", body)
    if bursts:
        out["bursts"] = [float(b) for b in bursts[:4]]
    return out


def localization(project: Path, texts: list[dict]) -> dict:
    assets = project / "Assets"
    out: dict = {"system": None, "languages": [], "terms": 0, "sample": []}
    for f in assets.rglob("I2Languages.asset"):
        import yaml
        try:
            body = f.read_text("utf-8", "replace").split("MonoBehaviour:", 1)[1]
            data = yaml.load("MonoBehaviour:" + body, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
            src = data["MonoBehaviour"]["mSource"]
        except Exception:
            continue
        langs = [f"{x.get('Name')} ({x.get('Code')})" for x in src.get("mLanguages") or []]
        terms = src.get("mTerms") or []
        out.update(system="I2 Localization", languages=langs, terms=len(terms),
                   table=[{"term": t.get("Term"), **{(x.split("(")[-1].rstrip(")")): (v or "")
                                                     for x, v in zip(langs, t.get("Languages") or [])}}
                          for t in terms])
        break
    if not out["system"]:
        for f in list(assets.rglob("*.csv"))[:20]:
            head = f.read_text("utf-8", "replace").splitlines()[:1]
            if head and re.search(r"\b(en|english|key)\b", head[0], re.I) and head[0].count(",") >= 2:
                out.update(system=f"CSV ({f.name})", languages=head[0].split(",")[1:])
                break
    out["ui_strings"] = len({t["text"] for t in texts})
    return out


# ---------------------------------------------------------------- third-party libraries that are only stubs
STUB_LIBS = [
    ("dotween", "DOTween (Demigiant)", "Mọi tween/animation bằng code không chạy, callback OnComplete không gọi",
     "Miễn phí trên Unity Asset Store hoặc dotween.demigiant.com; import rồi xoá DOTween*.dll trong Assets/Plugins"),
    ("lofelt.nicevibrations", "Nice Vibrations (Lofelt)", "Không có rung (haptics)",
     "OpenUPM: com.github.lofelt.nicevibrations (kiểm tra giấy phép trước khi dùng)"),
    ("sirenix", "Odin Inspector / Serializer", "Dữ liệu do Odin serialize không đọc được; inspector tuỳ biến mất",
     "Trả phí: dùng license Odin của công ty (odininspector.com)"),
    ("spine-unity", "Spine runtime", "Animation Spine không chạy",
     "UPM git URL từ EsotericSoftware/spine-runtimes (cần giấy phép Spine của công ty)"),
    ("unityuiextensions", "Unity UI Extensions", "Một số control UI (scroll snap, gradient…) không hoạt động",
     "OpenUPM: com.unity.uiextensions (BSD-3) hoặc git https://github.com/Unity-UI-Extensions/com.unity.uiextensions.git"),
    ("navmeshcomponents", "NavMeshComponents", "NavMeshSurface không bake/chạy",
     "Package Unity com.unity.ai.navigation hoặc github Unity-Technologies/NavMeshComponents (MIT)"),
]


def stub_libraries(project: Path) -> list[dict]:
    """Third-party DLLs that AssetRipper exported as empty shells: the code compiles but calls do nothing."""
    plugins = project / "Assets" / "Plugins"
    dlls = [f.name for f in plugins.glob("*.dll")] if plugins.is_dir() else []
    out = []
    for key, name, effect, how in STUB_LIBS:
        hit = [d for d in dlls if d.lower().startswith(key)]
        if hit:
            out.append({"name": name, "dlls": hit, "effect": effect, "how": how})
    return out


# ---------------------------------------------------------------- palette
def palette(ws: Path, out_dir: Path, n: int = 12) -> list[dict]:
    from PIL import Image, ImageDraw

    man = json.loads((ws / "manifest.json").read_text(encoding="utf-8")) if (ws / "manifest.json").exists() else {}
    files = [ws / "output" / a["path"] for a in man.get("assets", []) if a.get("type") == "sprite"
             and (a.get("meta") or {}).get("root") != "workspace" and a.get("path", "").endswith(".png")]
    pixels = []
    for f in files[:400]:
        try:
            im = Image.open(f).convert("RGBA")
        except OSError:
            continue
        im.thumbnail((48, 48))
        data = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
        pixels += [p[:3] for p in data if p[3] > 200]
    if not pixels:
        return []
    side = int(len(pixels) ** 0.5) + 1
    canvas = Image.new("RGB", (side, side))
    canvas.putdata(pixels + [pixels[-1]] * (side * side - len(pixels)))
    q = canvas.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[: n * 3]
    counts = sorted(q.getcolors(), reverse=True)
    total = sum(c for c, _ in counts)
    out = [{"hex": "#%02X%02X%02X" % tuple(pal[i * 3:i * 3 + 3]), "share": round(c / total, 3)} for c, i in counts]
    w = 64
    img = Image.new("RGB", (w * len(out), w + 22), "white")
    d = ImageDraw.Draw(img)
    for i, c in enumerate(out):
        d.rectangle((i * w, 0, i * w + w - 1, w - 1), fill=c["hex"])
        d.text((i * w + 4, w + 5), c["hex"], fill="black")
    out_dir.mkdir(parents=True, exist_ok=True)
    img.save(out_dir / "palette.png")
    return out


# ---------------------------------------------------------------- checklist
def _count(man: dict, **kw) -> int:
    return sum(all(a.get(k) == v for k, v in kw.items()) for a in man.get("assets", []))


def _json_file(f: Path) -> dict:
    try:
        return json.loads(Path(f).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _audit(ws: Path) -> dict:
    try:
        return json.loads((Path(ws) / "audit.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _audit_ok(ws: Path) -> bool:
    a = _audit(ws)
    ex = a.get("exported") or {}
    return bool(ex.get("total")) and ex.get("covered") == ex.get("total") and not (a.get("outside") or {}).get("notes")


def _audit_detail(ws: Path) -> str:
    a = _audit(ws)
    ex = a.get("exported") or {}
    if not ex.get("total"):
        return "chưa kiểm tra"
    notes = (a.get("outside") or {}).get("notes") or []
    return f"{ex['covered']}/{ex['total']} file đã có" + (f"; {len(notes)} cảnh báo nội dung ngoài APK" if notes else "")


def live_checklist(ws: Path, kit: dict | None = None) -> list[dict]:
    """Checklist recomputed from the files present now: rule spec, video, GDD… made after the kit must count."""
    ws = Path(ws)
    try:
        kit = kit if kit is not None else json.loads((ws / "kit.json").read_text(encoding="utf-8"))
        man = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
        return checklist(ws, kit, man)
    except (OSError, ValueError, KeyError, TypeError):
        return (kit or {}).get("checklist") or []


def checklist(ws: Path, kit: dict, man: dict) -> list[dict]:
    has = lambda p: (ws / p).exists()
    meshes = _count(man, type="mesh") + _count(man, type="model")
    sprites, images = _count(man, type="sprite"), _count(man, type="image")
    bgm, voice = _count(man, type="audio", subtype="bgm"), _count(man, type="audio", subtype="voice")
    audio = _count(man, type="audio")
    anims = _count(man, type="animation")
    fonts = _count(man, type="font")
    levels = _count(man, subtype="level")
    ui = kit.get("ui", {})
    loc = kit.get("localization", {})
    app = kit.get("app", {})
    sdks = kit.get("sdks", [])
    mon = kit.get("monetization", {})
    videos = list((ws / "videos").glob("*/analysis.json")) if (ws / "videos").is_dir() else []

    def item(group, name, status, detail, hint=""):
        return {"group": group, "name": name, "status": status, "detail": detail, "hint": hint}

    st = lambda ok, part=False: "ok" if ok else ("partial" if part else "missing")
    rows = [
        item("Hình ảnh", "Sprite & texture 2D", st(sprites > 0, images > 0), f"{sprites} sprite, {images} texture",
             "Thiếu ảnh nào thì chụp màn hình rồi dùng 🪄 Ảnh → Asset (NodeCanvas)."),
        item("Hình ảnh", "Mô hình 3D", "ok" if meshes else "na", f"{meshes} mesh" if meshes else "game 2D, không có mesh"),
        item("Hình ảnh", "Animation", st(anims > 0), f"{anims} clip/sprite sequence"),
        item("Hình ảnh", "VFX / particle", st(bool(ui.get("particles")), bool(kit.get("feel_effects"))),
             f"{len(ui.get('particles', []))} particle system",
             "Xem tham số trong kit.md; texture hạt nằm trong Textures."),
        item("Hình ảnh", "Icon app", st(bool(app.get("icon"))), app.get("icon_source", {}).get("icon", "—"),
             "Thiếu: cần APK gốc (không phải chỉ thư mục đã giải nén)."),
        item("Hình ảnh", "Bảng màu (art style)", st(bool(kit.get("palette"))),
             ", ".join(c["hex"] for c in kit.get("palette", [])[:6])),
        item("Âm thanh", "Nhạc nền (BGM)", st(bgm > 0, audio > 0), f"{bgm} bài",
             "Nếu nhãn sai: bấm 🤖 AI nghe & gắn nhãn audio."),
        item("Âm thanh", "SFX", st(audio - bgm - voice > 0), f"{audio - bgm - voice} file"),
        item("Âm thanh", "Voice", "ok" if voice else "na", f"{voice} file" if voice else "game không có lồng tiếng (hoặc chưa gắn nhãn)"),
        item("Âm thanh", "Haptics (rung)", st(any(s["category"] == "haptics" for s in sdks),
                                             "android.permission.VIBRATE" in app.get("permissions", [])),
             ", ".join(s["name"] for s in sdks if s["category"] == "haptics") or "chỉ có quyền VIBRATE"),
        item("UI", "Font", st(fonts > 0 and not kit.get("fonts_missing"), fonts > 0),
             f"{fonts} file TTF/OTF" + (f"; UI dùng nhưng thiếu file gốc: {', '.join(kit['fonts_missing'])}"
                                        if kit.get("fonts_missing") else ""),
             "TextMeshPro chỉ đóng gói atlas SDF, không kèm TTF: tìm font cùng tên (Google Fonts…) "
             "rồi tạo lại SDF trong Unity (Window → TextMeshPro → Font Asset Creator)."),
        item("UI", "Chữ trên UI", st(bool(ui.get("texts"))), f"{len(ui.get('texts', []))} nhãn chữ"),
        item("UI", "Đa ngôn ngữ", st(bool(loc.get("languages")), loc.get("ui_strings", 0) > 0),
             f"{loc.get('system') or 'không thấy hệ thống dịch'}: {', '.join(loc.get('languages', [])[:6])}"
             f" ({loc.get('terms', 0)} term)"),
        item("UI", "Độ phân giải thiết kế", st(bool(ui.get("reference_resolutions"))),
             ", ".join(r for r, _ in ui.get("reference_resolutions", [])[:3])),
        item("Gameplay", "Level / dữ liệu màn", st(levels > 0), f"{levels} level"),
        item("Gameplay", "Luật chơi (rule spec)", st(has("rules_spec.json"), has("gdd.md")),
             "rules_spec.json" if has("rules_spec.json") else "chưa có",
             "Bấm 🎮 Rule & Feel → 📐 Rule spec (Gemini)."),
        item("Gameplay", "Game feel", st(has("feel_profile.json")), "feel_profile.json"),
        item("Gameplay", "Đường độ khó", st(has("difficulty.json")), "difficulty.json"),
        item("Gameplay", "Video gameplay tham chiếu", st(bool(videos)), f"{len(videos)} video đã phân tích",
             "Quay 1–3 phút chơi bản gốc rồi tải lên ở 🎮 Rule & Feel → 🎬 Phân tích video."),
        *([item("Gameplay", "Video khớp phiên bản APK", "missing",
                "gần như không sprite nào của APK xuất hiện trong video: video là phiên bản khác",
                "Art trong video (nhân vật, khay, giỏ…) không có trong APK này. Tải đúng APK của bản trong video "
                "(kiểm tra số phiên bản), hoặc quay video mới từ APK này.")]
          if (_json_file(ws / "ui_reference.json").get("version_warning")) else []),
        item("Gameplay", "Physics (gravity, vật liệu, Rigidbody…)", st(has("physics.json")),
             "physics.json" if has("physics.json") else "chưa đo",
             "Bấm 🎮 Rule & Feel → đo lại feel (đọc physics từ dữ liệu gốc)."),
        item("Âm thanh", "Audio feel (sự kiện → clip, mức to, BPM)", st(has("audio_feel.json")),
             "audio_feel.json" if has("audio_feel.json") else "chưa đo", "Bấm 🎮 Rule & Feel → ↻ Đo lại."),
        item("Gameplay", "Chuyển động đo từ video", st(has("motion.md")), "motion.md" if has("motion.md") else "chưa đo",
             "Tải video gameplay ở 🎮 Rule & Feel; tool tự đo thời lượng, ease, gia tốc."),
        item("Thiết kế", "GDD", st(has("gdd.md"), has("game_digest.md")), "gdd.md" if has("gdd.md") else "chưa viết",
             "Bấm 📜 Code & GDD → 💎 Viết GDD."),
        item("Kỹ thuật", "Độ đầy đủ asset (so với AssetRipper)", st(_audit_ok(ws), has("audit.json")), _audit_detail(ws),
             "Xem audit.md: loại asset còn thiếu và nội dung có thể nằm ngoài APK (AssetBundle tải từ mạng, asset pack)."),
        item("Thiết kế", "Code map", st(has("code/code_map.json")), "code_map.json"),
        item("Kỹ thuật", "Project Unity mở được", st(has("unity_project/ExportedProject/Assets/ConvertGame")
                                                     or has("unity_project/ExportedProject/CONVERTGAME_README.md"),
                                                     has("unity_project/ExportedProject")),
             "unity_project/ExportedProject"),
        item("Kỹ thuật", "Thiết lập project", st(bool(kit.get("project"))),
             f"hướng {app.get('orientation') or kit.get('project', {}).get('default_orientation')}, "
             f"camera ortho {', '.join(str(s) for s, _ in ui.get('ortho_sizes', [])[:2])}"),
        item("Kỹ thuật", "Thư viện bên thứ ba (bản thật)", "ok" if not kit.get("stub_libs") else "partial",
             "không có DLL khung rỗng" if not kit.get("stub_libs") else
             "đang là khung rỗng: " + ", ".join(x["name"] for x in kit["stub_libs"]),
             "Game compile được nhưng các thư viện này không làm gì. Cài bản thật (xem kit.md); thư viện trả phí cần license của công ty."),
        item("Kinh doanh", "SDK (quảng cáo, analytics…)", st(bool(sdks)), f"{len(sdks)} SDK"),
        item("Kinh doanh", "Quảng cáo", st(bool(mon.get("ad_formats"))), ", ".join(mon.get("ad_formats", []))),
        item("Kinh doanh", "IAP (gói nạp)", st(bool(mon.get("iap_products") or kit.get("code", {}).get("product_ids")),
                                             any(s["category"] == "iap" for s in sdks)),
             f"{len(mon.get('iap_products', []))} sản phẩm trong catalog, "
             f"{len(kit.get('code', {}).get('product_ids', []))} product id trong code",
             "Product id/giá thật: xem Google Play Console của game."),
        item("Kinh doanh", "Sự kiện analytics", st(False, bool(kit.get("code", {}).get("event_names"))),
             f"{len(kit.get('code', {}).get('event_names', []))} tên ứng viên từ code",
             "Danh sách chính xác: xuất từ Firebase/AppsFlyer dashboard của game."),
        item("Phát hành", "Store listing (ảnh chụp, mô tả, feature graphic)", "missing", "không nằm trong APK",
             "Lấy từ Google Play Console; hoặc chụp màn hình bản gốc."),
    ]
    return rows


# ---------------------------------------------------------------- main
def build_kit(ws: Path, log=print) -> dict:
    ws = Path(ws)
    out_dir = ws / "output" / "kit"
    out_dir.mkdir(parents=True, exist_ok=True)
    man = json.loads((ws / "manifest.json").read_text(encoding="utf-8")) if (ws / "manifest.json").exists() else {}
    ing = json.loads((ws / "ingest.json").read_text(encoding="utf-8")) if (ws / "ingest.json").exists() else {}
    kit: dict = {}
    src = Path(ing.get("source", "")) if ing.get("source") else None
    if not (src and src.is_file()):  # the upload is deleted after a run; the project keeps a copy in source/
        src = next((p for p in sorted((ws / "source").glob("*")) if p.is_file()), None) if (ws / "source").is_dir() else None
    app = app_identity(src, out_dir) if src else {"error": "không còn file APK gốc (tải lại APK để lấy icon/thông tin app)"}
    names = app.pop("_all_names", [])
    kit["app"] = app
    code_classes: list[str] = []
    assemblies: list[str] = []
    dump = ws / "code" / "dump.cs"
    if dump.exists():
        with dump.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("// Image "):
                    assemblies.append(line.split(":", 1)[1].rsplit(" - ", 1)[0].strip())
                elif line.startswith(("public class ", "internal class ", "public sealed class ", "public static class ")):
                    code_classes.append(line.split("class ", 1)[1].split()[0])
    project = ws / "unity_project" / "ExportedProject"
    asset_paths = [p.as_posix() for p in (ws / "output" / "loose").rglob("*")] if (ws / "output" / "loose").is_dir() else []
    if project.is_dir():
        asset_paths += [p.name for p in (project / "Assets").rglob("*.asset")]
    haystack = names + app.get("components", []) + assemblies + asset_paths
    kit["sdks"] = sdk_stack(haystack)
    kit["monetization"] = monetization(ws, names, code_classes)
    kit["code"] = code_candidates(ws, app.get("package"))
    if project.is_dir():
        log("      kit: scanning prefabs/scenes (UI text, particles, canvas)")
        kit["project"] = project_settings(project)
        kit["ui"] = scan_scenes(project)
        kit["localization"] = localization(project, kit["ui"]["texts"])
        kit["stub_libs"] = stub_libraries(project)
    feel = ws / "feel_profile.json"
    if feel.exists():
        kit["feel_effects"] = json.loads(feel.read_text(encoding="utf-8")).get("effects", [])
    if kit.get("ui"):
        font_files = [a["path"] for a in man.get("assets", []) if a.get("type") == "font"]
        kit["fonts_missing"] = missing_font_files(kit["ui"].get("fonts_used", []), font_files)
    kit["palette"] = palette(ws, out_dir)
    kit["checklist"] = checklist(ws, kit, man)
    # handy files for the team
    loc = kit.get("localization") or {}
    if loc.get("table"):
        import csv
        cols = ["term"] + [k for k in loc["table"][0] if k != "term"]
        with (out_dir / "localization.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(loc["table"])
    if kit.get("ui", {}).get("texts"):
        import csv
        with (out_dir / "ui_texts.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "object", "text", "font", "size", "color"])
            w.writeheader()
            w.writerows(kit["ui"]["texts"])
    (ws / "kit.json").write_text(json.dumps(kit, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (ws / "kit.md").write_text(kit_markdown(kit), encoding="utf-8")
    shutil_copy(ws / "kit.md", out_dir / "kit.md")
    (out_dir / "kit.json").write_text((ws / "kit.json").read_text(encoding="utf-8"), encoding="utf-8")
    c = collections.Counter(r["status"] for r in kit["checklist"])
    log(f"      kit: {c['ok']} có, {c['partial']} thiếu một phần, {c['missing']} thiếu; {len(kit['sdks'])} SDK")
    return {"ok": c["ok"], "partial": c["partial"], "missing": c["missing"], "sdks": len(kit["sdks"])}


def shutil_copy(a: Path, b: Path) -> None:
    import shutil
    shutil.copyfile(a, b)


ICON = {"ok": "✅", "partial": "🟡", "missing": "❌", "na": "➖"}


def kit_markdown(kit: dict) -> str:
    app = kit.get("app", {})
    L = ["# Nguyên liệu làm game (Game kit)", ""]
    L += ["## Checklist", "", "| | Nhóm | Nguyên liệu | Hiện có | Cách bổ sung |", "|---|---|---|---|---|"]
    for r in kit.get("checklist", []):
        L.append(f"| {ICON[r['status']]} | {r['group']} | {r['name']} | {r['detail']} | "
                 f"{r['hint'] if r['status'] != 'ok' else ''} |")
    L += ["", "## App", ""]
    for k in ("app_name", "package", "version_name", "version_code", "orientation", "min_sdk", "target_sdk",
              "main_activity", "icon"):
        if app.get(k) is not None:
            L.append(f"- **{k}**: `{app[k]}`")
    if app.get("permissions"):
        L.append("- **permissions**: " + ", ".join(f"`{p.split('.')[-1]}`" for p in app["permissions"]))
    if app.get("error"):
        L.append(f"- ⚠️ {app['error']}")
    p = kit.get("project") or {}
    if p:
        L += ["", "## Thiết lập project Unity", ""]
        for k, v in p.items():
            if v not in (None, [], ""):
                L.append(f"- **{k}**: {', '.join(map(str, v)) if isinstance(v, list) else v}")
    ui = kit.get("ui") or {}
    if ui:
        L.append(f"- **canvas reference resolution**: {', '.join(f'{r} ×{n}' for r, n in ui['reference_resolutions'])}")
        L.append(f"- **camera orthographic size**: {', '.join(f'{s} ×{n}' for s, n in ui['ortho_sizes'])}")
    if kit.get("sdks"):
        L += ["", "## SDK", "", "| SDK | Loại | Bằng chứng |", "|---|---|---|"]
        L += [f"| {s['name']} | {s['category']} | `{s['evidence']}` |" for s in kit["sdks"]]
    mon = kit.get("monetization") or {}
    if mon:
        L += ["", "## Kiếm tiền", "", f"- **Ad formats**: {', '.join(mon.get('ad_formats') or ['—'])}",
              f"- **IAP products (catalog)**: {len(mon.get('iap_products') or [])}"]
        ids = (kit.get("code") or {}).get("product_ids") or []
        if ids:
            L.append("- **Product id trong code**: " + ", ".join(f"`{i}`" for i in ids[:20]))
        for c in mon.get("configs", [])[:20]:
            vals = "; ".join(f"{k}={v}" for k, v in list(c["values"].items())[:8])
            L.append(f"- `{c['file']}`: {vals[:300]}")
    if kit.get("stub_libs"):
        L += ["", "## Thư viện bên thứ ba đang là khung rỗng (stub)", "",
              "Code compile được nhưng lời gọi vào các thư viện này không làm gì cho đến khi cài bản thật.", "",
              "| Thư viện | DLL | Hậu quả | Cách lấy bản thật |", "|---|---|---|---|"]
        L += [f"| {x['name']} | {', '.join(x['dlls'])} | {x['effect']} | {x['how']} |" for x in kit["stub_libs"]]
    if kit.get("palette"):
        L += ["", "## Bảng màu", "", "![palette](output/kit/palette.png)", "",
              " ".join(f"`{c['hex']}` {c['share'] * 100:.0f}%" for c in kit["palette"])]
    if ui.get("text_colors"):
        L.append("\nMàu chữ hay dùng: " + " ".join(f"`{c}`×{n}" for c, n in ui["text_colors"][:10]))
    if ui.get("fonts_used"):
        L.append("\nFont UI: " + ", ".join(f"{f} ×{n}" for f, n in ui["fonts_used"]))
    if kit.get("fonts_missing"):
        L.append("\n⚠️ Font UI không có file TTF trong game (cần tìm lại): " + ", ".join(kit["fonts_missing"]))
    loc = kit.get("localization") or {}
    if loc.get("system"):
        L += ["", "## Đa ngôn ngữ", "", f"- {loc['system']}: {', '.join(loc['languages'])}; {loc['terms']} term"
              " → `output/kit/localization.csv`"]
    if ui.get("texts"):
        L += ["", "## Chữ trên UI", "", f"{len(ui['texts'])} nhãn → `output/kit/ui_texts.csv`. Ví dụ:", ""]
        seen = set()
        for t in ui["texts"]:
            if t["text"] in seen or t["text"].strip().isdigit():
                continue
            seen.add(t["text"])
            L.append(f"- {t['file']} / {t['object']}: \"{t['text'][:60]}\" ({t['font'] or '?'})")
            if len(seen) >= 40:
                break
    if ui.get("particles"):
        L += ["", "## VFX (particle system)", "", "| Prefab | Object | Lifetime | Speed | Size | Rate | Burst | Max | Loop |",
              "|---|---|---|---|---|---|---|---|---|"]
        for q in ui["particles"][:60]:
            L.append(f"| {q['file']} | {q['object']} | {q.get('lifetime') or ''} | {q.get('speed') or ''} | "
                     f"{q.get('size') or ''} | {q.get('rate') or ''} | {','.join(f'{b:g}' for b in q.get('bursts', []))} | "
                     f"{q.get('max_particles') or ''} | {'✓' if q.get('loop') else ''} |")
    code = kit.get("code") or {}
    if code.get("event_names"):
        L += ["", "## Ứng viên tên sự kiện analytics (từ code)", "", ", ".join(f"`{e}`" for e in code["event_names"][:120])]
    if code.get("save_keys"):
        L += ["", "## Ứng viên khóa lưu dữ liệu (PlayerPrefs…)", "", ", ".join(f"`{e}`" for e in code["save_keys"][:120])]
    return "\n".join(L) + "\n"
