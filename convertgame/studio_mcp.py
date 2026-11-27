"""MCP server shared by the two Game Studio agents (Claude Code = dev, ChatGPT/Codex = PM + reviewer).

Run by the agents themselves over stdio:  python -m convertgame.studio_mcp
Environment: CONVERTGAME_STUDIO_DIR (workspace/<job>/build), CONVERTGAME_AGENT (claude | gpt).

Tools
- game_context(topic)   GDD, rule spec, feel, kit, digest, code map, level list / one level, asset search
- ask_human(question, options, why)   puts a decision card in the studio chat; the run pauses until a human answers
- post_note(text)       short progress note in the studio chat
- read_chat(last_n)     recent studio chat (includes human messages)
"""

from __future__ import annotations

import json
import re
import os
import time
import uuid
from pathlib import Path

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

STUDIO = Path(os.environ.get("CONVERTGAME_STUDIO_DIR", "."))
WS = STUDIO.parent
AGENT = os.environ.get("CONVERTGAME_AGENT", "agent")
DOCS = {"gdd": "gdd.md", "rules": "rules_spec.md", "feel": "feel.md", "kit": "kit.md", "digest": "game_digest.md",
        "code_map": "code/code_map.md", "difficulty": "difficulty.json"}
MAX = 12_000  # characters per answer: everything returned is re-sent on every later turn of the agent

ROLE = {"claude": "claude", "tester": "tester"}.get(AGENT, "gpt")
mcp = FastMCP("convertgame-studio")


def _append_chat(msg: dict) -> None:
    msg.setdefault("id", uuid.uuid4().hex[:10])
    msg.setdefault("ts", time.time())
    with (STUDIO / "chat.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(msg, ensure_ascii=False) + "\n")


@mcp.tool()
def game_context(topic: str = "index") -> str:
    """Facts extracted from the original game, in small slices. topic:
    index | pack (summary, read first) | rules | feel | class:<ClassName> (fields + method signatures) |
    digest:<keyword> (matching sections of the game digest) | gdd:<keyword> | kit:<keyword> |
    levels | level:<name> | assets:<search words>. Answers are capped at 12 000 characters: narrow the query."""
    topic = (topic or "index").strip()
    if topic == "index":
        return ("Topics: pack, rules, feel, class:<Name>, digest:<keyword>, gdd:<keyword>, kit:<keyword>, levels, "
                "level:<name>, assets:<words>. Start with 'pack' (same as Docs/ConvertGame/context_pack.md).")
    if topic == "pack":
        from convertgame.brief import context_pack
        return context_pack(WS)
    if topic.startswith("class:"):
        want = topic[6:].strip().lower()
        try:
            classes = json.loads((WS / "code" / "code_map.json").read_text(encoding="utf-8")).get("game_classes", [])
        except (OSError, ValueError):
            return "no code map"
        hits = [c for c in classes if c.get("name", "").lower() == want] or \
               [c for c in classes if want in c.get("name", "").lower()][:4]
        out = []
        for c in hits:
            out.append(f"{c.get('kind', 'class')} {c.get('namespace') + '.' if c.get('namespace') else ''}{c['name']}"
                       + (f" : {', '.join(c['bases'])}" if c.get("bases") else ""))
            out += [f"  field  {f.get('sig') or f.get('name')}" for f in c.get("fields", [])[:60]]
            out += [f"  method {m.get('sig') or m.get('name')}" for m in c.get("methods", [])[:80]]
        return "\n".join(out)[:MAX] or f"class {want} not found"
    for prefix, doc in (("digest:", "game_digest.md"), ("gdd:", "gdd.md"), ("kit:", "kit.md")):
        if topic.startswith(prefix):
            f, words = WS / doc, topic[len(prefix):].lower().split()
            if not f.exists():
                return f"{doc}: not generated yet"
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            out, used, last = [], 0, -10
            for i, line in enumerate(lines):
                if words and all(w in line.lower() for w in words):
                    lo, hi = max(i - 2, last + 1), min(i + 6, len(lines))
                    chunk = "\n".join(x[:400] for x in lines[lo:hi])
                    if used + len(chunk) > MAX:
                        out.append("… (more matches: narrow the keyword)")
                        break
                    out.append(f"--- line {lo + 1}\n{chunk}")
                    used += len(chunk)
                    last = hi
            return "\n".join(out) or "no match"
    if topic in ("gdd", "kit", "digest", "code_map"):
        return f"'{topic}' is large: ask for a slice, e.g. {topic if topic != 'code_map' else 'class'}:<keyword>."
    if topic in DOCS:
        f = WS / DOCS[topic]
        return f.read_text(encoding="utf-8", errors="replace")[:MAX] if f.exists() else f"{topic}: not generated yet"
    if topic == "levels":
        idx = WS / "output" / "levels" / "_index.json"
        return idx.read_text(encoding="utf-8")[:MAX] if idx.exists() else "no level export"
    if topic.startswith("level:"):
        name = Path(topic[6:].strip()).name
        f = WS / "output" / "levels" / (name if name.endswith(".json") else name + ".json")
        return f.read_text(encoding="utf-8")[:MAX] if f.exists() else f"level {name} not found"
    if topic.startswith("assets:"):
        words = topic[7:].lower().split()
        man = json.loads((WS / "manifest.json").read_text(encoding="utf-8"))
        hits = [f"{a['type']}\t{a['path']}\t{(a.get('meta') or {}).get('container', '')}"
                for a in man.get("assets", []) if all(w in json.dumps(a).lower() for w in words)]
        return "\n".join(hits[:200]) or "no match"
    return "unknown topic; use 'index'"


@mcp.tool()
def ask_human(question: str, options: list[str] | None = None, why: str = "") -> str:
    """Ask the human producer to decide something (scope, art direction, monetization, removing features,
    anything irreversible outside approved scope). Do not use for routine code/test problems or choosing
    implementation details: use propose_solution for the appropriate agent instead. After calling this, finish your
    turn and say that you are waiting for the decision."""
    q = {"id": uuid.uuid4().hex[:10], "from": AGENT, "question": question, "options": options or [], "why": why,
         "ts": time.time()}
    (STUDIO / "pending_question.json").write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
    _append_chat({"role": ROLE, "kind": "decision", "text": question,
                  "data": q})
    return "Đã gửi câu hỏi cho người dùng. Kết thúc lượt này và nói rõ bạn đang chờ quyết định."


@mcp.tool()
def propose_solution(to: str, problem: str, evidence: str, solution: str, verification: str) -> str:
    """Hand a technical issue and an actionable proposed fix to claude (Dev), tester, gpt (PM), or all.
    Delivery occurs on the recipient's next Studio turn, not concurrently. This does not request human approval,
    execute the proposal or expand anyone's role, sandbox, task scope or budget.
    All prose is displayed to the producer: keep normal word spacing and readable sentences;
    never concatenate Vietnamese words to compress tokens."""
    if to not in {"claude", "tester", "gpt", "all"}:
        raise ValueError("to must be claude (Dev), tester, gpt or all")
    if not all(value.strip() for value in (problem, evidence, solution, verification)):
        raise ValueError("Provide problem, evidence, solution and verification")
    state = json.loads((STUDIO / "studio.json").read_text(encoding="utf-8"))
    task = next((t["id"] for t in state.get("plan", []) if t.get("status") == "doing"), None)
    if task is None:
        raise ValueError("No active task for a technical handoff")
    pid = uuid.uuid4().hex[:5]
    text = (f"💡 Đề xuất #{pid} gửi {to}: {problem[:800]}\n\nBằng chứng: {evidence[:1200]}"
            f"\n\nĐề xuất: {solution[:1800]}\n\nCách kiểm chứng: {verification[:1000]}")
    _append_chat({"role": ROLE, "kind": "proposal", "text": text, "data": {"to": to, "task": task, "pid": pid}})
    return (f"Đã gửi đề xuất #{pid}. Agent nhận phải trả lời (đồng ý / có cách khác tốt hơn / chưa đồng ý) bằng "
            "respond_proposal trước khi làm, rồi báo kết quả chi tiết. "
            "Luôn giữ khoảng trắng giữa các từ; không nén câu tiếng Việt bằng cách nối chữ.")


@mcp.tool()
def respond_proposal(proposal_id: str, decision: str, reason: str, plan: str = "") -> str:
    """Answer another agent's proposal once per id, BEFORE first acting on it. Do not repeat an earlier answer.
    IDs come from propose_solution, a PM review or a coordination plan.
    decision: agree (you will do it; plan = the concrete steps you will take), counter (you have a better way;
    plan = your alternative and why it is better: evidence, risk, effort, fidelity to the original) or decline
    (it is wrong or out of your role/brief; reason = evidence). After answering, do the agreed work and report
    the detailed outcome in RESULT under responses."""
    decision = (decision or "").strip().lower()
    if decision not in ("agree", "counter", "decline"):
        return "decision must be agree, counter or decline"
    if len((reason or "").strip()) < 8:
        return "give a concrete reason (evidence, rule, risk or effort), not just a word"
    if decision in ("agree", "counter") and len((plan or "").strip()) < 8:
        return "agree needs the steps you will take; counter needs your alternative and why it is better"
    pid = (proposal_id or "").strip().lstrip("#")
    target = None
    messages = []
    for line in (STUDIO / "chat.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        messages.append(m)
        if m.get("kind") in {"proposal", "review"} and (m.get("data") or {}).get("pid") == pid:
            target = m
    if not target:
        return f"No proposal #{pid}. Use the id shown in the prompt or chat (💡 Đề xuất #…)."
    if target.get("role") == ROLE:
        return "This is your own proposal. Continue the assigned work; do not answer yourself."
    if (target.get("data") or {}).get("to") not in (ROLE, "all"):
        return "This proposal is addressed to another agent."
    if any(m.get("kind") == "response" and m.get("role") == ROLE
           and (m.get("data") or {}).get("pid") == pid for m in messages):
        return f"Already recorded your response to #{pid}. Do not repeat it; continue work and report the outcome in RESULT."
    who = {"gpt": "PM", "claude": "Dev", "tester": "Tester", "system": "studio"}.get(target.get("role"), target.get("role"))
    head = {"agree": "👍 Đồng ý", "counter": "🤔 Mình có cách khác", "decline": "🙅 Chưa đồng ý"}[decision]
    text = (f"↩️ Trả lời đề xuất #{pid} của {who}: **{head}**\n\nLý do: {reason.strip()[:1500]}"
            + (f"\n\n{'Mình sẽ làm' if decision == 'agree' else 'Phương án đề xuất'}: {plan.strip()[:2000]}" if plan.strip() else ""))
    _append_chat({"role": ROLE, "kind": "response", "text": text,
                  "data": {"pid": pid, "decision": decision, "to": target.get("role"), "task": (target.get("data") or {}).get("task")}})
    if decision == "agree":
        return "Recorded. Now do it, verify, and report the detailed result in RESULT (responses: #id → what you did, outcome)."
    return ("Recorded. Do not apply the original proposal; the PM decides between the options on the next review. "
            "Continue with work that does not depend on it and report in RESULT.")



@mcp.tool()
def request_asset(name: str, description: str, ref: str, box: list[float] | None = None) -> str:
    """Ask the studio to create an asset that the original game shows but the project lacks. ref: reference screen
    id (ref_01…) where it is visible; box: [x0, y0, x1, y1] as fractions (0..1) of that image around the object.
    The studio crops the reference, NodeCanvas redraws a clean transparent asset, and it lands in
    Assets/ConvertGame/Regenerated/ (announced in the chat). Search ingredients.md / game_context('assets:…') first."""
    refs = {}
    try:
        for r in json.loads((WS / "ui_reference.json").read_text(encoding="utf-8")).get("screens", []):
            refs[r["id"]] = WS / "videos" / r["video_dir"] / r["file"]
    except (OSError, ValueError):
        pass
    rid = (ref or "").strip()
    if rid not in refs:
        return f"Unknown reference '{ref}'. Known: {', '.join(refs) or 'none (no gameplay video uploaded)'}"
    if box is not None and (len(box) != 4 or not all(0 <= float(v) <= 1 for v in box) or box[0] >= box[2] or box[1] >= box[3]):
        return "box must be [x0, y0, x1, y1] with 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1"
    f = STUDIO / "asset_requests.json"
    try:
        reqs = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reqs = []
    if any(r["name"].lower() == name.strip().lower() and r["status"] in ("queued", "running", "done") for r in reqs):
        return f"'{name}' was already requested; wait for the chat announcement."
    reqs.append({"id": uuid.uuid4().hex[:8], "name": name.strip()[:60], "description": description[:400], "ref": rid,
                 "box": box, "source": str(refs[rid]), "agent": AGENT, "status": "queued", "ts": time.time()})
    f.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")
    _append_chat({"role": ROLE, "kind": "asset", "text": f"🪄 Yêu cầu asset còn thiếu: **{name}** ({rid}): {description[:200]}"})
    return "Queued. The studio creates it with NodeCanvas after your turn; keep working on the rest."


@mcp.tool()
def request_ingredient(kind: str, question: str = "") -> str:
    """Go back to the ingredients step when the build lacks information. kind:
    ask (an AI answers `question` from all extracted evidence: rules, video analysis, GDD, kit, digest, code map),
    video (Gemini re-watches the original gameplay video to answer `question`: timings, order, UI states),
    rules (regenerate the AI rule spec), remeasure (re-run feel, difficulty, levels, kit, digest),
    screens (re-extract reference screens from the videos).
    The answer arrives in the chat and in Docs/ConvertGame/research/. Use ask_human for things only the producer has
    (a new video, an original font, a business decision); request_asset for missing images."""
    kind = (kind or "").strip().lower()
    if kind not in ("ask", "video", "rules", "remeasure", "screens"):
        return "kind must be one of: ask, video, rules, remeasure, screens"
    if kind in ("ask", "video") and len((question or "").strip()) < 10:
        return "ask/video need a precise question (what exactly is missing, and why it matters for the task)"
    f = STUDIO / "ingredient_requests.json"
    try:
        reqs = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reqs = []
    norm = " ".join((question or "").lower().split())
    if any(r["kind"] == kind and " ".join(r.get("question", "").lower().split()) == norm
           and r["status"] in ("queued", "running", "done") for r in reqs):
        return "Same request already made: check Docs/ConvertGame/research/ or wait for the chat."
    rid = uuid.uuid4().hex[:8]
    reqs.append({"id": rid, "kind": kind, "question": question.strip()[:1500], "agent": AGENT, "status": "queued",
                 "ts": time.time()})
    f.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")
    _append_chat({"role": ROLE, "kind": "research", "text": f"🔁 Quay lại bước nguyên liệu ({kind}): {question[:300]}"})
    return f"Queued as {rid}. The studio answers after your turn (Docs/ConvertGame/research/{rid}.md); continue other work."


@mcp.tool()
def post_note(text: str) -> str:
    """Post a short progress note to the studio chat that the human watches."""
    _append_chat({"role": ROLE, "kind": "note", "text": text[:2000]})
    return "ok"


@mcp.tool()
def read_chat(last_n: int = 20) -> str:
    """Recent studio chat messages (human messages included)."""
    f = STUDIO / "chat.jsonl"
    if not f.exists():
        return "(empty)"
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()][-max(1, min(last_n, 100)):]
    return "\n".join(f"[{r.get('role')}/{r.get('kind')}] {r.get('text', '')[:1500]}" for r in rows)


@mcp.tool()
def unity_check(playtest: bool = True) -> str:
    """Compile the Unity project, run the [StudioTest] tests and (playtest=True) run the Play Mode scenario with
    screenshots. Takes 1-3 minutes. Returns compile errors, failing tests, runtime errors, scenario step results and
    screenshot file paths (open them with Read). Uses the open Unity Editor when the project is open there."""
    from convertgame import unity_run
    project = Path(os.environ.get("CONVERTGAME_PROJECT_DIR") or STUDIO / "project")
    task = None
    try:
        state = json.loads((STUDIO / "studio.json").read_text(encoding="utf-8"))
        task = next((t["id"] for t in state.get("plan", []) if t.get("status") == "doing"), None)
    except (OSError, ValueError):
        pass
    scenario = unity_run.scenario_for(project, task)
    res = unity_run.run_check(project, STUDIO / "logs" / f"agent_{AGENT}", smoke=playtest, scenario=scenario,
                              size=unity_run.shot_size(WS))
    out = [res["summary"]]
    out += [f"COMPILE ERROR: {e}" for e in res.get("errors", [])[:40]]
    for t in (res.get("tests") or {}).get("tests", []):
        if not t.get("ok"):
            out.append(f"TEST FAILED {t['name']}: {(t.get('error') or '')[:600]}")
    smoke = res.get("smoke")
    if smoke:
        out.append(smoke["summary"] + (f" (scenario: {scenario.name})" if scenario else " (default scenario)"))
        out += [f"RUNTIME ERROR (x{e['count']}): {e['message'][:700]}" for e in smoke.get("errors", [])[:15]]
        out += [f"STEP {'ok' if x.get('ok') else 'FAILED'} {x.get('op')} {x.get('target') or ''}: {x.get('detail') or ''}"
                for x in smoke.get("steps", [])]
        shots_dir = project / "Temp" / "cg_shots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        for f in smoke.get("shots", []):
            dst = shots_dir / Path(f).name
            dst.write_bytes(Path(f).read_bytes())
            out.append(f"SCREENSHOT: {dst}")
            out += _ui_compare(dst, shots_dir)
    parts = [x.strip() for x in (res["summary"] + (" · " + smoke["summary"] if smoke else "")).split(" · ") if x.strip()]
    _append_chat({"role": ROLE, "kind": "note", "text": "**🔬 Tự kiểm tra bằng Unity**\n" + "\n".join(f"- {x}" for x in parts)})
    return "\n".join(out)


def _ui_compare(shot: Path, shots_dir: Path) -> list[str]:
    """Shot named after a reference screen (…ref_XX…): element-by-element deltas against that screen + a composite."""
    m = re.search(r"ref_\d+", shot.name)
    f = WS / "ui_reference.json"
    if not m or not f.exists():
        return []
    data = json.loads(f.read_text(encoding="utf-8"))
    ref = next((r for r in data.get("screens", []) if r["id"] == m.group(0)), None)
    if not ref:
        return []
    try:
        from convertgame import uimatch
    except ImportError:
        return []
    cmp = uimatch.compare(shot, WS / "videos" / ref["video_dir"] / ref["file"], ref.get("elements") or [],
                          shots_dir / f"uicmp_{shot.stem}.png")
    lines = [f"UI SO VỚI {ref['id']}: " + uimatch.text(cmp).replace("\n", "\n  ")]
    if cmp.get("image"):
        lines.append(f"UI COMPOSITE (gốc | bản làm lại | khác nhau): {shots_dir / cmp['image']}")
    if data.get("version_warning"):
        lines.append("LƯU Ý: video tham chiếu có vẻ là phiên bản khác APK; đừng vẽ art mới, báo người dùng quyết định.")
    return lines


if __name__ == "__main__":
    mcp.run()
