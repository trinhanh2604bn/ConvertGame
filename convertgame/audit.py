"""Completeness audit: is every asset of the game in the manifest, and could some live outside the APK?

1. Every file AssetRipper exported (by top folder and extension) is matched against the manifest: by source
   ("assetripper:<path>"), by workspace path, or by name for media UnityPy already exported. Whatever is left is
   listed as missing, with examples.
2. Assets that are not in the APK at all are searched for:
   - Addressables / AssetBundles downloaded at runtime (aa/catalog, settings.json, *.bundle, remote URLs in the
     IL2CPP string literals, AddressableAssets / UnityWebRequestAssetBundle in the code),
   - Play Asset Delivery packs (UnityDataAssetPack / install-time packs) missing from the uploaded split set,
   - OBB expansion files, audio middleware banks.
Writes audit.json + audit.md.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

SKIP_TOP = {"Scripts", "Plugins", "ConvertGame", "Editor"}
REMOTE_CODE = re.compile(r"(UnityEngine\.AddressableAssets|AddressableAssets\.Addressables|UnityWebRequestAssetBundle|"
                         r"AssetBundle\.LoadFromFile|AssetBundle\.LoadFromMemory|AndroidAssetPacks|Google\.Play\.AssetDelivery|"
                         r"PlayAssetDelivery)")
SDK_NS = re.compile(r"^(UnityEngine|Unity\.|System|Mono|TMPro|TTPlugins|Tabtale|GoogleMobileAds|Google|Firebase|Facebook|"
                    r"AppLovin|MaxSdk|IronSource|AudienceNetwork|com\.|Adjust|AppsFlyer|GameAnalytics|Sirenix|DG\.|I2\.|"
                    r"Newtonsoft|Spine|MoreMountains|Lofelt|Coffee|Cinemachine|ByteBrew|Voodoo|Singular)")
# SDK classes that live in the global namespace (Tabtale TTPlugins, Unity's AssetBundleManager sample…)
SDK_CLASS = re.compile(r"^(TT[A-Z]|TTP|AssetBundleManager$|LoadedAssetBundle$|AssetBundleLoad|AssetBundleManifest|Max[A-Z]|"
                       r"AppLovin|IronSource|Admob|GoogleMobile)")
REMOTE_URL = re.compile(r"https?://[^\s\"']+\.(bundle|json|hash|unity3d|assetbundle|ab)\b|https?://[^\s\"']*(cdn|addressable|bundles?|assets)[^\s\"']*",
                        re.I)


def _manifest(ws: Path) -> list[dict]:
    try:
        return json.loads((ws / "manifest.json").read_text(encoding="utf-8")).get("assets", [])
    except (OSError, ValueError):
        return []


def exported_coverage(ws: Path) -> dict:
    assets = ws / "unity_project" / "ExportedProject" / "Assets"
    if not assets.is_dir():
        return {"skipped": "no AssetRipper project"}
    man = _manifest(ws)
    sources = {a["source"].split("assetripper:", 1)[1] for a in man if a.get("source", "").startswith("assetripper:")}
    paths = {a["path"].replace(chr(92), "/") for a in man}
    stems = {Path(a["path"]).stem.lower() for a in man}
    total, covered = Counter(), Counter()
    missing: dict[str, list[str]] = defaultdict(list)
    for f in assets.rglob("*"):
        if not f.is_file() or f.suffix == ".meta":
            continue
        rel = f.relative_to(assets).as_posix()
        top = rel.split("/")[0]
        if top in SKIP_TOP or f.suffix.lower() in (".pdf", ".md", ".dll", ".cs", ".asmdef"):  # docs and code, not assets
            continue
        key = f"{top}/*{f.suffix.lower()}"
        total[key] += 1
        relws = f.relative_to(ws).as_posix()
        by_name = f.suffix.lower() in (".png", ".ogg", ".wav", ".ttf", ".otf", ".mp3") or top == "Sprite"
        if rel in sources or relws in paths or (by_name and f.stem.lower() in stems):  # UnityPy exported it by name
            covered[key] += 1
        else:
            missing[key].append(rel)
    rows = [{"kind": k, "total": total[k], "covered": covered[k], "missing": len(missing[k]), "examples": missing[k][:4]}
            for k in sorted(total, key=lambda k: -total[k])]
    return {"rows": rows, "total": sum(total.values()), "covered": sum(covered.values())}


def outside_apk(ws: Path) -> dict:
    """Signals that part of the content is downloaded at runtime or shipped in packs that were not uploaded."""
    found: dict[str, list[str]] = defaultdict(list)
    roots = [ws / "output" / "loose", ws / "unity_project" / "ExportedProject" / "Assets" / "StreamingAssets"]
    for r in roots:
        for f in r.rglob("*") if r.is_dir() else []:
            n = f.name.lower()
            if f.is_file() and (n in ("catalog.json", "settings.json", "link.xml") and "aa" in f.parts
                                or n.endswith((".bundle", ".unity3d", ".assetbundle", ".obb"))):
                found["files"].append(f.relative_to(ws).as_posix())
    dump = ws / "code" / "dump.cs"
    if dump.exists():
        text = dump.read_text(encoding="utf-8", errors="replace")
        found["code"] = sorted(set(REMOTE_CODE.findall(text)))[:10]
        # engine modules and SDKs (ads, cross-promo) ship their own bundle loaders: only the game's code counts
        users = set()
        for block in re.split(r"\n// Namespace: ", text):
            ns = block.split("\n", 1)[0].strip()
            cls = re.search(r"(?:class|struct) (\w+)", block)
            if (not cls or ns.startswith("//") or SDK_NS.match(ns) or SDK_CLASS.match(cls.group(1))
                    or not re.search(r"AssetBundle|Addressables", block[:4000])):
                continue
            users.add(f"{ns or '(global)'}.{cls.group(1)}")
        found["game_code"] = sorted(users)[:10]
    lits = ws / "code" / "stringliteral.json"
    if lits.exists():
        try:
            vals = [x.get("value", "") for x in json.loads(lits.read_text(encoding="utf-8", errors="replace"))]
        except ValueError:
            vals = []
        urls = sorted({m.group(0) for v in vals if isinstance(v, str) for m in REMOTE_URL.finditer(v)})
        found["urls"] = [u for u in urls if not re.search(r"(google|facebook|apple|applovin|adjust|unity3d|unity\.com|privacy|"
                                                           r"terms|appsflyer|firebase|play\.google)", u, re.I)][:15]
    ing = {}
    try:
        ing = json.loads((ws / "ingest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    parts = ing.get("parts") or []
    found["parts"] = parts
    # UnityEngine.Android.AndroidAssetPacks ships with every Unity Android build: only the data pack name (or the Play
    # Core asset-delivery plugin) in the game's strings means the content really is split into asset packs
    lit_text = lits.read_text(encoding="utf-8", errors="replace") if lits.exists() else ""
    pad_code = bool(re.search(r"(UnityDataAssetPack|AssetPackManager|asset_pack_name)", lit_text))
    has_pack = any(re.search(r"(asset_?pack|UnityDataAssetPack|install_?time|fast_?follow|on_?demand)", p, re.I) for p in parts)
    notes = []
    if found.get("files"):
        notes.append("Có file Addressables/AssetBundle trong APK: kiểm tra catalog để biết bundle nào tải từ mạng.")
    if found.get("game_code"):
        notes.append("Code của game tải AssetBundle/Addressables lúc chạy (" + ", ".join(found["game_code"][:4])
                     + "): một phần nội dung có thể nằm trên server, không có trong APK.")
    if found.get("urls"):
        notes.append("Có URL nội dung trong chuỗi của code (xem danh sách): có thể là nơi tải level/asset lúc chạy.")
    # the engine itself carries those strings too: only warn when the game data really is absent (no scene exported)
    scenes = list((ws / "unity_project" / "ExportedProject" / "Assets").rglob("*.unity")) if (ws / "unity_project").is_dir() else []
    if pad_code and not has_pack and not scenes:
        notes.append("Code dùng Play Asset Delivery nhưng gói tải lên không có asset pack: tải bản XAPK/APKS đầy đủ các split.")
    return {"signals": dict(found), "notes": notes}


def build_audit(ws: Path, log=print) -> dict:
    ws = Path(ws)
    res = {"exported": exported_coverage(ws), "outside": outside_apk(ws)}
    (ws / "audit.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (ws / "audit.md").write_text(to_markdown(res), encoding="utf-8")
    ex = res["exported"]
    if "rows" in ex:
        log(f"      audit: {ex['covered']}/{ex['total']} file của AssetRipper đã có trong manifest"
            + (f"; {len(res['outside']['notes'])} cảnh báo nội dung ngoài APK" if res["outside"]["notes"] else ""))
    return {"covered": ex.get("covered"), "total": ex.get("total"), "notes": len(res["outside"]["notes"])}


def to_markdown(res: dict) -> str:
    L = ["# Kiểm tra độ đầy đủ asset", ""]
    ex = res.get("exported") or {}
    if ex.get("rows"):
        L += [f"**{ex['covered']}/{ex['total']}** file AssetRipper xuất ra đã có trong danh sách asset.", "",
              "| Loại | Tổng | Đã có | Thiếu | Ví dụ thiếu |", "|---|---|---|---|---|"]
        L += [f"| `{r['kind']}` | {r['total']} | {r['covered']} | {r['missing']} | {', '.join(r['examples'][:3])} |" for r in ex["rows"]]
        L.append("")
    out = res.get("outside") or {}
    L += ["## Nội dung có thể nằm ngoài APK"]
    L += [f"- ⚠️ {n}" for n in out.get("notes", [])] or ["- Không thấy dấu hiệu tải nội dung từ mạng hay asset pack bị thiếu."]
    sig = out.get("signals") or {}
    for k, label in (("files", "File"), ("code", "Code"), ("urls", "URL"), ("parts", "Các phần APK đã tải lên")):
        if sig.get(k):
            L.append(f"- {label}: " + ", ".join(f"`{x}`" for x in sig[k][:15]))
    return "\n".join(L) + "\n"
