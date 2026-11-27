"""Small self-contained HTML report: summary, warnings, image gallery, audio list."""

from __future__ import annotations

import html
import json
from pathlib import Path

MAX_IMAGES = 300
MAX_AUDIO = 200


def write_report(workspace: Path) -> Path:
    data = json.loads((workspace / "manifest.json").read_text(encoding="utf-8"))
    fp = data.get("fingerprint", {})
    assets = data.get("assets", [])
    esc = html.escape

    rows = "".join(f"<tr><td>{esc(k)}</td><td>{v}</td></tr>" for k, v in data["summary"]["by_type"].items())
    warns = "".join(f"<li>{esc(w)}</li>" for w in fp.get("warnings", [])) or "<li>Không có</li>"
    imgs = [a for a in assets if a["type"] in ("image", "sprite") and a["path"]][:MAX_IMAGES]
    gallery = "".join(
        f'<figure><img loading="lazy" src="output/{esc(a["path"])}"><figcaption>{esc(Path(a["path"]).name)}</figcaption></figure>'
        for a in imgs)
    auds = [a for a in assets if a["type"] == "audio" and a.get("subtype") != "middleware"][:MAX_AUDIO]
    audio_rows = "".join(
        f'<tr><td>{esc(Path(a["path"]).name)}</td><td>{esc(a.get("subtype") or "")}</td>'
        f'<td>{(a["meta"].get("duration") or 0):.1f}s</td>'
        f'<td><audio controls preload="none" src="output/{esc(a["path"])}"></audio></td></tr>'
        for a in auds)
    errors = "".join(f"<li><code>{esc(e['source'])}</code> {esc(e['error'])}</li>" for e in data.get("errors", [])[:100])

    page = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ConvertGame report</title>
<style>
body{{font:14px system-ui,sans-serif;margin:24px;color:#222;background:#fafafa}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ddd;padding:4px 8px;text-align:left}}
.gallery{{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px}}
figure{{margin:0;background:repeating-conic-gradient(#ddd 0 25%,#fff 0 50%) 0/16px 16px;padding:4px}}
figure img{{width:100%;height:110px;object-fit:contain}}figcaption{{font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;background:#fff}}
</style></head><body>
<h1>ConvertGame report</h1>
<p>Nguồn: <code>{esc(data.get('ingest', {}).get('source', ''))}</code></p>
<p>Engine: <b>{esc(fp.get('engine', '?'))}</b> {esc(fp.get('variant') or '')} {esc(fp.get('version') or '')}</p>
<h2>Thống kê ({data['summary']['total']} asset, {data['summary']['errors']} lỗi)</h2><table>{rows}</table>
<h2>Cảnh báo</h2><ul>{warns}</ul>
<h2>Ảnh ({len(imgs)} đầu tiên)</h2><div class="gallery">{gallery}</div>
<h2>Audio</h2><table><tr><th>File</th><th>Nhãn</th><th>Thời lượng</th><th></th></tr>{audio_rows}</table>
<h2>Lỗi</h2><ul>{errors or '<li>Không có</li>'}</ul>
</body></html>"""
    path = workspace / "report.html"
    path.write_text(page, encoding="utf-8")
    return path
