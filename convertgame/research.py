"""Back to the ingredients step during a build: agents ask for more evidence, the studio produces it.

Requests come from the MCP tool request_ingredient (Dev, Tester or PM) into build/ingredient_requests.json.
Kinds:
- ask:       an AI answers a question from the extracted evidence (context pack, rule spec, video analysis, GDD,
             kit, digest and code-map slices that match the question). Gemini free keys or Claude.
- video:     Gemini watches the uploaded gameplay video again to answer a focused question (timings, order, UI).
- rules:     regenerate the AI rule spec (rules_spec.json/.md) from the latest evidence.
- remeasure: re-run the deterministic analyses (feel profile, difficulty curve, levels, kit, digest).
- screens:   re-extract and re-label the reference screens from every uploaded video.
Answers are saved in workspace/research/<id>.md and copied to the project's Docs/ConvertGame/research/.
Anything that needs the producer (a new video, an original font, a business decision) goes through ask_human.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

KINDS = ("ask", "video", "rules", "remeasure", "screens")
SYSTEM = """Bạn là nhà phân tích game trong một studio đang làm BẢN SAO Y CHANG một game di động mà studio sở hữu.
Trả lời câu hỏi của đội build chỉ dựa trên bằng chứng được cung cấp (dữ liệu tách từ APK, phân tích video, rule spec,
GDD, code map). Trích dẫn nguồn trong ngoặc (`tên file / class / prefab / mốc thời gian video`). Phân biệt rõ: điều có
bằng chứng, điều suy luận (ghi "(suy luận)"), điều không có trong bằng chứng (nói thẳng là không có và gợi ý cách lấy:
xem thêm video, hỏi producer, đọc code ở RVA…). Trả lời ngắn gọn, có số liệu cụ thể, bằng tiếng Việt."""


def _read(f: Path, limit: int) -> str:
    try:
        return f.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _grep(text: str, words: list[str], limit: int, ctx: int = 4) -> str:
    lines, out, used, last = text.splitlines(), [], 0, -10
    for i, line in enumerate(lines):
        low = line.lower()
        if any(w in low for w in words):
            lo, hi = max(i - ctx, last + 1), min(i + ctx + 1, len(lines))
            chunk = "\n".join(x[:300] for x in lines[lo:hi])
            if used + len(chunk) > limit:
                break
            out.append(chunk)
            used += len(chunk)
            last = hi
    return "\n…\n".join(out)


def evidence(ws: Path, question: str, limit: int = 45000) -> str:
    """The context pack + short docs in full + slices of the big docs that mention the question's words."""
    from .brief import context_pack
    words = sorted({w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}|[^\W\d_]{4,}", question)}, key=len,
                   reverse=True)[:12]
    parts = [("context_pack", context_pack(ws)), ("brief.md", _read(ws / "brief.md", 6000)),
             ("rules_spec.md", _read(ws / "rules_spec.md", 9000)), ("feel.md", _read(ws / "feel.md", 6000))]
    for a in sorted((ws / "videos").glob("*/analysis.md")) if (ws / "videos").is_dir() else []:
        parts.append((f"video {a.parent.name[:10]}", _read(a, 6000)))
    if (ws / "ui_reference.md").exists():
        parts.append(("ui_reference.md", _read(ws / "ui_reference.md", 5000)))
    for name, f in (("gdd.md", ws / "gdd.md"), ("kit.md", ws / "kit.md"), ("game_digest.md", ws / "game_digest.md"),
                    ("code_map.md", ws / "code" / "code_map.md")):
        if words and f.exists():
            hit = _grep(_read(f, 2_000_000), words, 6000)
            if hit:
                parts.append((f"{name} (đoạn liên quan)", hit))
    for r in sorted((ws / "research").glob("*.md")) if (ws / "research").is_dir() else []:
        parts.append((f"research {r.stem}", _read(r, 2500)))
    out, used = [], 0
    for name, text in parts:
        if not text.strip():
            continue
        block = f"<{name}>\n{text}\n</{name}>\n"
        if used + len(block) > limit:
            block = block[:max(0, limit - used)]
        out.append(block)
        used += len(block)
        if used >= limit:
            break
    return "".join(out)


def _video_answer(ws: Path, question: str) -> tuple[str, str]:
    from .gdd import gemini_text
    from .keys import gemini_keys
    vids = sorted((ws / "videos").glob("*/for_ai.mp4")) if (ws / "videos").is_dir() else []
    if not vids or not gemini_keys():
        raise RuntimeError("cần video đã tải lên và key Gemini")
    data = vids[-1].read_bytes()
    user = (f"Video gameplay gốc được đính kèm. Câu hỏi của đội build:\n{question}\n\nBằng chứng khác (tham khảo):\n"
            + evidence(ws, question, 15000) + "\nTrả lời kèm mốc thời gian (mm:ss) cho mỗi quan sát.")
    return gemini_text(SYSTEM, user, inline=[(data, "video/mp4")])


def process(ws: Path, build: Path, log=print, max_per_build: int = 12) -> list[dict]:
    """Handle queued requests. Returns the requests handled in this call (with status and answer file)."""
    f = build / "ingredient_requests.json"
    try:
        reqs = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    handled = []
    done = sum(r.get("status") == "done" for r in reqs)

    def save():
        f.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")

    for r in reqs:
        if r.get("status") != "queued":
            continue
        if done >= max_per_build:
            r["status"], r["error"] = "limit", f"đã đạt {max_per_build} yêu cầu cho bản build này"
            handled.append(r)
            continue
        r["status"] = "running"
        save()
        try:
            kind, q = r["kind"], r.get("question", "")
            text, used = "", ""
            if kind == "ask":
                from .gdd import ask
                text, used = ask(SYSTEM, f"Câu hỏi của đội build ({r.get('agent')}):\n{q}\n\nBằng chứng:\n{evidence(ws, q)}")
            elif kind == "video":
                try:
                    text, used = _video_answer(ws, q)
                except Exception as e:  # no video / no Gemini: answer from the written analyses instead
                    from .gdd import ask
                    text, used = ask(SYSTEM, f"(Không xem lại được video: {e})\nCâu hỏi: {q}\n\nBằng chứng:\n{evidence(ws, q)}")
            elif kind == "rules":
                from .rules import rule_spec
                rule_spec(ws)
                text, used = "Đã tạo lại rules_spec.json/.md từ bằng chứng mới nhất.", "rule_spec"
            elif kind == "remeasure":
                from .digest import build_digest
                from .feel import build_feel_profile
                from .kit import build_kit
                from .levels import export_levels
                from .rules import difficulty_curve
                export_levels(ws, log=lambda *_: None)
                fp = build_feel_profile(ws, log=lambda *_: None)
                difficulty_curve(ws, log=lambda *_: None)
                build_kit(ws, log=lambda *_: None)
                build_digest(ws)
                text, used = f"Đã đo lại feel, độ khó, level, kit, digest. {json.dumps(fp, ensure_ascii=False)[:400]}", "deterministic"
            elif kind == "screens":
                from .screens import process_videos
                ref = process_videos(ws, log=lambda *_: None)
                text, used = f"Đã tách lại {len(ref.get('screens', []))} màn hình tham chiếu.", "screens"
            else:
                raise ValueError(f"kind không hỗ trợ: {kind}")
            out_dir = ws / "research"
            out_dir.mkdir(exist_ok=True)
            md = out_dir / f"{r['id']}.md"
            md.write_text(f"# {kind}: {q or '(không có câu hỏi)'}\n\n_Yêu cầu bởi {r.get('agent')} · trả lời bởi {used} · "
                          f"{time.strftime('%Y-%m-%d %H:%M')}_\n\n{text}\n", encoding="utf-8")
            r.update(status="done", answer=f"research/{md.name}", by=used, summary=text[:300])
            done += 1
        except Exception as e:
            r.update(status="failed", error=str(e)[:400])
            log(f"research {r.get('id')}: {e}")
        save()
        handled.append(r)
    return handled
