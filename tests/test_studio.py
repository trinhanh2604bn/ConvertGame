from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from convertgame import studio as st

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git required")


def _wait(s: st.Studio):
    if s.thread:
        s.thread.join(timeout=60)
    assert not (s.thread and s.thread.is_alive())


@pytest.fixture()
def ws(tmp_path):
    proj = tmp_path / "unity_project" / "ExportedProject"
    (proj / "Assets" / "Scripts").mkdir(parents=True)
    (proj / "Assets" / "Scripts" / "Game.cs").write_text("public class Game { public void Play() { } }\n", encoding="utf-8")
    (proj / "ProjectSettings").mkdir()
    (tmp_path / "gdd.md").write_text("# GDD\nTap the cat.\n", encoding="utf-8")
    return tmp_path


def test_full_loop_with_human_decisions(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, tester=False, large_tasks=False)
    calls = {"review": 0, "claude": 0}

    def fake_gpt(prompt, schema, label, images=None):
        if schema is st.PLAN_SCHEMA:
            return {"summary": "Làm core loop", "questions": [{"question": "Giữ quảng cáo?", "options": ["Có", "Không"]}],
                    "tasks": [{"title": "Core loop", "goal": "Play() works", "acceptance": ["compiles"]},
                              {"title": "UI", "goal": "menu", "acceptance": ["has menu"]}]}
        if schema is st.PROMPT_SCHEMA:
            return {"prompt_for_dev": f"do {label}"}
        calls["review"] += 1
        verdict = "revise" if calls["review"] == 1 else "approve"
        return {"verdict": verdict, "summary": "ok", "feedback_for_dev": "add a comment", "question": "", "options": []}

    def fake_claude(prompt, label, resume=False, agent="claude"):
        calls["claude"] += 1
        s.state["sessions"]["claude"] = "sid"  # the real CLI always reports a session id
        f = s.project / "Assets" / "Scripts" / "Game.cs"
        f.write_text(f.read_text() + f"// change {calls['claude']}\n", encoding="utf-8")
        if label.startswith("task2") and not resume:  # dev asks the producer through the MCP tool
            (s.dir / "pending_question.json").write_text(json.dumps(
                {"id": "q1", "from": "claude", "question": "Menu màu gì?", "options": ["Hồng", "Xanh"]}), encoding="utf-8")
        return {"text": f"done {label}", "cost": 0.01, "turns": 2, "tools": 1}

    monkeypatch.setattr(s, "_gpt", fake_gpt)
    monkeypatch.setattr(s, "_claude", fake_claude)

    s.start("Làm lại game")
    _wait(s)
    assert s.state["status"] == "waiting_human" and s.state["phase"] == "plan_review"
    assert "Giữ quảng cáo?" in s.state["pending"]["question"]
    assert (s.project / ".git").is_dir() and (s.project / "Docs" / "ConvertGame" / "gdd.md").exists()
    assert (s.project / "CLAUDE.md").exists()

    with pytest.raises(st.StudioError):
        s.answer("wrong-id", "Duyệt")
    s.answer(s.state["pending"]["id"], "Duyệt", "Không cần quảng cáo")
    _wait(s)
    # task 1: revise once then approve → committed; task 2: Claude asks the human
    assert s.state["plan"][0]["status"] == "done" and s.state["plan"][0].get("commit"), (s.state.get("error"), s.messages()[-3:])
    assert s.state["status"] == "waiting_human" and s.state["pending"]["question"] == "Menu màu gì?"
    s.answer("q1", "Hồng")
    _wait(s)
    assert s.state["status"] == "done" and all(t["status"] == "done" for t in s.state["plan"])
    log = subprocess.run(["git", "log", "--oneline"], cwd=s.project, capture_output=True, text=True).stdout
    assert "task 1: Core loop" in log and "task 2: UI" in log and "baseline" in log
    kinds = [m["kind"] for m in s.messages()]
    assert {"goal", "plan", "decision", "answer", "prompt", "report", "review", "task_done", "done"} <= set(kinds)
    assert any("Không cần quảng cáo" in a["answer"] for a in s.state["answers"])


def test_plan_is_batched_into_one_large_task(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(s, "_sync_docs", lambda: None)
    monkeypatch.setattr(s, "_gpt", lambda p, sc, l, images=None: {"summary": "Kế hoạch", "questions": [], "tasks": [
        {"title": "Core loop", "goal": "play", "acceptance": ["R1 passes"]},
        {"title": "UI", "goal": "menu", "acceptance": ["ref_01 matches"]},
        {"title": "Quảng cáo", "goal": "ads", "acceptance": ["producer approved ads"]}]})
    assert "TASK LỚN" in st.PM_ROLE
    s._make_plan()
    todo = [t for t in s.state["plan"] if t["status"] == "todo"]
    assert len(todo) == 2 and todo[0]["batched"] and todo[1]["title"] == "Quảng cáo"
    assert todo[0]["acceptance"] == ["[Core loop] R1 passes", "[UI] ref_01 matches"]
    plan_msg = next(m for m in s.messages() if m["kind"] == "plan" and m["role"] == "gpt")
    assert len((plan_msg.get("data") or plan_msg)["tasks"]) == 2


@pytest.mark.parametrize("status,blocked,expected", [("partial", "none", 3), ("partial", "Cần producer chọn luật", 1),
                                                     ("done", "none", 1)])
def test_partial_dev_turn_continues_without_review(ws, monkeypatch, status, blocked, expected):
    s = st.Studio(ws)
    s.state["settings"].update(tester=False, unity_check=False, max_rounds=1, dev_continue_max=2)
    task = {"id": 1, "title": "Big", "goal": "g", "acceptance": ["a"], "status": "doing"}
    s.state.update(plan=[task], task=1, round=0)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    turns = []
    def coding(prompt, label, resume=False, agent="claude"):
        turns.append((label, resume, prompt))
        return {"text": f"```RESULT\nid: task1/r1\nstatus: {status}\nblocked_on: {blocked}\n```"}
    monkeypatch.setattr(s, "_coding", coding)
    reviews = []
    monkeypatch.setattr(s, "_gpt", lambda *a, **kw: reviews.append(1) or {"verdict": "approve", "summary": "ok",
                                                                          "reasons": ["all criteria"]})
    monkeypatch.setattr(s, "_accept", lambda *a: True)
    s._dev(task, "do the whole task")
    assert len(turns) == expected and len(reviews) == 1 and s.state["round"] == 1
    if expected > 1:
        assert turns[1][0] == "task1_r1c1" and turns[1][1] is True and "milestone kế tiếp" in turns[1][2]


def test_large_task_rules_reach_existing_projects(ws):
    s = st.Studio(ws)
    s.project.mkdir(parents=True, exist_ok=True)
    (s.project / "CLAUDE.md").write_text("# old rules\n", encoding="utf-8")
    s._sync_agent_rules()
    text = (s.project / "CLAUDE.md").read_text(encoding="utf-8")
    assert st.LARGE_TASK_RULES in text and "# old rules" in text
    assert "LÀM TRỌN TASK LỚN" in st.DEV_RULES and "TOÀN BỘ tiêu chí" in st.TESTER_RULES


def test_max_rounds_asks_human(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, max_rounds=2, tester=False, auto_collaborate=False)
    s.state.update(phase="work", plan=[{"id": 1, "title": "T", "goal": "g", "acceptance": ["a"], "status": "todo"}])
    monkeypatch.setattr(s, "_setup_project", lambda: None)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    monkeypatch.setattr(s, "_gpt", lambda p, sc, l, images=None: {"prompt_for_dev": "x"} if sc is st.PROMPT_SCHEMA else
                        {"verdict": "revise", "summary": "chưa đạt", "feedback_for_dev": "fix", "question": "", "options": []})
    monkeypatch.setattr(s, "_claude", lambda p, l, resume=False, agent="claude": {"text": "tried"})
    s.resume()
    _wait(s)
    assert s.state["round"] == 2 and s.state["pending"]["decision_kind"] == "max_rounds"
    assert "chưa đạt" in s.state["pending"]["why"] and "fix" in s.state["pending"]["why"]
    assert s.state["plan"][0]["last_review"]["report"] == s.state["pending"]["why"]
    s.answer(s.state["pending"]["id"], "Chấp nhận kết quả hiện tại")
    _wait(s)
    assert s.state["plan"][0]["status"] == "done" and s.state["status"] == "done"


def test_agents_found_or_reported():
    a = st.agents_status()
    assert set(a) == {"claude", "gpt"} and "ok" in a["claude"]


@pytest.mark.parametrize("max_rounds", [1, 3])
def test_agents_replan_and_implement_without_human_decision(ws, monkeypatch, max_rounds):
    s = st.Studio(ws)
    s.state["settings"].update(tester=False, max_rounds=max_rounds, task_budget_usd=0)
    task = {"id": 2, "title": "Selection", "acceptance": ["valid selection"], "status": "doing"}
    s.state.update(plan=[task], task=2, round=0)
    seen = []
    monkeypatch.setattr(s, "_git", lambda *a: "")
    monkeypatch.setattr(s, "_coding", lambda p, *a, **kw: seen.append(p) or {"text": "implemented"})
    monkeypatch.setattr(s, "_unity_check", lambda t: {"ok": True, "summary": "clean", "errors": []})
    monkeypatch.setattr(s, "_accept", lambda *a: True)
    reviews = []
    def gpt(prompt, schema, label, images=None):
        if schema is st.PROMPT_SCHEMA:
            assert "Select is empty" in prompt and "valid selection" in prompt
            return {"prompt_for_dev": "Dev: implement Select via the existing controller; Tester: verify selection"}
        reviews.append(label)
        return {"verdict": "revise" if len(reviews) == 1 else "approve", "summary": "reviewed",
                "reasons": ["Select is empty"] if len(reviews) == 1 else ["selection now works"],
                "next_steps": ["Dev implement Select"], "feedback_for_dev": "", "tests_need_fix": False}
    monkeypatch.setattr(s, "_gpt", gpt)
    assert s._dev(task, "initial task") is True
    assert len(seen) == 2
    assert ("implement Select via the existing controller" if max_rounds == 1 else "Dev implement Select") in seen[1]
    assert task.get("recovery_cycles", 0) == (1 if max_rounds == 1 else 0)
    assert task["last_review"]["verdict"] == "approve"
    assert not s.state.get("pending")
    assert not any(m["kind"] == "decision" for m in s.messages())


def test_exhausted_technical_recovery_pauses_without_asking_human(ws, monkeypatch):
    s = st.Studio(ws)
    task = {"id": 1, "title": "Task", "status": "doing", "recovery_cycles": 2}
    s.state.update(plan=[task], round=9, status="running")
    monkeypatch.setattr(s, "_gpt", lambda *a, **kw: pytest.fail("No more model calls after recovery cap"))
    assert s._coordinate_recovery(task, {"verdict": "revise", "summary": "still blocked",
                                      "reasons": ["missing callback"], "next_steps": ["inspect caller"]}) is False
    assert s.state["status"] == "paused" and not s.state.get("pending")
    assert task["auto_recovery_exhausted"]
    assert "missing callback" in s.messages()[-1]["text"]
    monkeypatch.setattr(s, "_spawn", lambda: None)
    s.resume()
    assert task["recovery_cycles"] == 0 and task["recovery_until"] == 12


def test_budget_still_requires_authorization_during_auto_collaboration(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(tester=False, max_rounds=1, task_budget_usd=6)
    task = {"id": 1, "title": "Task", "status": "doing", "acceptance": ["works"], "cost": 7}
    s.state.update(plan=[task], round=0)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    monkeypatch.setattr(s, "_coding", lambda *a, **kw: {"text": "progress"})
    monkeypatch.setattr(s, "_unity_check", lambda t: None)
    monkeypatch.setattr(s, "_gpt", lambda *a, **kw: {"verdict": "revise", "summary": "not yet",
                                                   "reasons": ["missing behavior"]})
    assert s._dev(task, "task") is False
    assert s.state["status"] == "waiting_human" and "$7.00" in s.state["pending"]["question"]
    assert not task.get("recovery_cycles")


def test_solution_handoff_is_scoped_and_preserves_full_fix(ws, monkeypatch):
    mcp = pytest.importorskip("convertgame.studio_mcp")
    s = st.Studio(ws)
    s.state["plan"] = [{"id": 2, "status": "doing"}]
    s._save()
    monkeypatch.setattr(mcp, "STUDIO", s.dir)
    monkeypatch.setattr(mcp, "ROLE", "tester")
    mcp.propose_solution("claude", "P" * 800, "E" * 1200, "Implement selection", "Verify rejected taps")
    assert "Implement selection" in s._team_context("claude")
    assert "Verify rejected taps" in s._team_context("claude")
    assert "Implement selection" in s._team_context("gpt")
    assert not s._team_context("tester") and not s.state.get("pending")
    s.state["plan"] = [{"id": 3, "status": "doing"}]
    assert not s._team_context("claude")
    with pytest.raises(ValueError):
        mcp.propose_solution("human", "problem", "evidence", "fix", "verify")


@pytest.mark.parametrize("compile_ok", [True, False])
def test_review_explains_pending_decision_after_checks(ws, monkeypatch, compile_ok):
    s = st.Studio(ws)
    s.state["settings"].update(tester=False, max_rounds=1, auto_collaborate=False)
    task = {"id": 2, "title": "Selection", "acceptance": ["valid selection"], "status": "doing"}
    s.state.update(plan=[task], task=2, round=0)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    monkeypatch.setattr(s, "_coding", lambda *a, **kw: {"text": "progress"})
    monkeypatch.setattr(s, "_unity_check", lambda t: {
        "ok": compile_ok, "summary": "Unity result", "errors": [] if compile_ok else ["CS1002 in Player.cs"],
        "tests": {"passed": 1, "failed": 0, "tests": []}})
    monkeypatch.setattr(s, "_gpt", lambda *a, **kw: {
        "verdict": "revise" if compile_ok else "approve", "summary": "Implementation inspected",
        "reasons": ["PlayerController.Select is still empty"] if compile_ok else ["PM considered implementation complete"],
        "next_steps": ["Dev implement Select; Tester verify valid/invalid taps"] if compile_ok else ["Continue next task"],
        "feedback_for_dev": "Implement Select" if compile_ok else "", "tests_need_fix": False,
        "feedback_for_tester": "", "question": "", "options": []})
    assert s._dev(task, "implement selection") is False
    review = next(m for m in s.messages() if m["kind"] == "review")
    expected = "PlayerController.Select is still empty" if compile_ok else "CS1002 in Player.cs"
    assert review["data"]["verdict"] == "revise"
    assert expected in review["text"] and expected in s.state["pending"]["why"]
    assert task["last_review"]["report"] == s.state["pending"]["why"]
    assert task["rounds"][-1]["reasons"] == task["last_review"]["reasons"]
    if not compile_ok:
        assert "Continue next task" not in review["text"]


def test_coding_fallback_and_return(ws, monkeypatch):
    s = st.Studio(ws)
    calls = []
    clock = [1000]
    monkeypatch.setattr(st.time, "time", lambda: clock[0])
    monkeypatch.setattr(s, "_recap", lambda agent: "handoff " + agent)

    def claude(prompt, label, resume=False, agent="claude"):
        calls.append(("claude", resume, prompt))
        if clock[0] == 1000:
            raise st.QuotaError("You've hit your limit")
        return {"text": "Claude done"}

    monkeypatch.setattr(s, "_claude", claude)
    monkeypatch.setattr(s, "_codex_coding", lambda p, l, a: calls.append(("codex", a, p)) or {"text": "Codex done"})
    assert s._coding("code", "task1", resume=True)["text"] == "Codex done"
    assert s._coding("test", "task1", agent="tester")["text"] == "Codex done"
    assert [c[0] for c in calls] == ["claude", "codex", "codex"]
    assert st.Studio(ws).state["coding_routing"]["claude_retry_at"] == 1900
    clock[0] = 1901
    assert s._coding("continue", "task1", resume=True)["text"] == "Claude done"
    assert calls[-1][:2] == ("claude", False) and calls[-1][2].startswith("handoff claude\n\ncontinue")
    assert "Nhắc giao tiếp" in calls[-1][2] and "RESULT" in calls[-1][2]  # friendly-report reminder on every coding turn
    assert "claude_retry_at" not in s.state["coding_routing"]


@pytest.mark.parametrize("agent", ["claude", "tester"])
@pytest.mark.parametrize("missing_session", [True, False])
def test_claude_startup_failure_falls_back(ws, monkeypatch, agent, missing_session):
    s = st.Studio(ws)
    s.state["sessions"].update({agent: "missing-id", agent + "_ctx": 100, agent + "_cost": 1})
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    error = ("No conversation found with session ID: missing-id" if missing_session else
             "Claude Code is still loading your organization's settings.")
    event = {"type": "result", "subtype": "error_during_execution", "is_error": True,
             "session_id": "missing-id", "num_turns": 0, "errors": [error]}
    if not missing_session:
        event["startup_failure_reason"] = "org_config_required_unavailable"
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (1, json.dumps(event)))
    monkeypatch.setattr(s, "_recap", lambda a: "handoff")
    calls = []
    monkeypatch.setattr(s, "_codex_coding", lambda p, l, a: calls.append(a) or {"text": "continued"})
    assert s._coding("continue", "task7", resume=True, agent=agent)["provider"] == "codex"
    assert calls == [agent]
    assert error in s.state["coding_routing"]["claude_unavailable_reason"]
    if missing_session:
        assert agent not in s.state["sessions"]
        assert agent + "_cost" not in s.state["sessions"]
    # Cooldown also prevents another failed Claude startup on the next turn.
    s._coding("continue", "task7", agent=agent)
    assert calls == [agent, agent]


def test_claude_other_errors_keep_details_without_fallback(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    event = {"type": "result", "is_error": True, "errors": ["Permission denied by project policy"]}
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (1, json.dumps(event)))
    with pytest.raises(st.StudioError, match="Permission denied by project policy") as exc:
        s._claude("continue", "task7")
    assert not isinstance(exc.value, st.ClaudeUnavailableError)


def test_prompt_writer_preserves_pm_acceptance(ws, monkeypatch):
    s = st.Studio(ws)
    task = {"id": 1, "title": "Core", "goal": "Restore taps", "acceptance": ["one event", "reject blocked tap"]}
    seen = []
    monkeypatch.setattr(s, "_gpt", lambda p, sc, l: seen.append((p, l)) or {
        "prompt_for_dev": "Implement tap dispatch.", "done_when": ["compile"], "complexity": "normal"})
    prompt = s._task_prompt(task)
    assert seen[0][1] == "promptwriter_task1"
    assert "PROMPT WRITER" in seen[0][0] and st.PM_ROLE not in seen[0][0]
    assert all(a in prompt for a in task["acceptance"])
    assert prompt.count("Implement tap dispatch.") == 1
    assert task["prompt_author"] == "promptwriter"
    assert s.messages()[-1]["role"] == "promptwriter"


def test_prompt_writer_does_not_reuse_pm_session(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["sessions"].update(gpt="pm-session", gpt_scope="task1", gpt_total=123)
    monkeypatch.setattr(st, "find_codex", lambda: "codex")
    seen = []
    def run(cmd, label, cwd, stdin):
        seen.append(cmd)
        st.Path(cmd[cmd.index("-o") + 1]).write_text('{"prompt_for_dev":"do"}', encoding="utf-8")
        return 0, '{"type":"thread.started","thread_id":"11111111-1111-1111-1111-111111111111"}'
    monkeypatch.setattr(s, "_run_proc", run)
    s._gpt("write", st.PROMPT_SCHEMA, "promptwriter_task1")
    assert "resume" not in seen[0] and "pm-session" not in seen[0]
    assert 'sandbox_mode="read-only"' in seen[0]
    assert 'mcp_servers.convertgame.enabled=false' in seen[0]
    assert s.state["sessions"]["gpt"] == "pm-session"
    assert s.state["sessions"]["gpt_total"] == 123
    assert s.state["usage"]["promptwriter"]["runs"] == 1


def test_coding_both_quotas_propagate(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(s, "_recap", lambda agent: "recap")
    def exhausted(*args, **kwargs):
        raise st.QuotaError("usage limit")
    monkeypatch.setattr(s, "_claude", exhausted)
    monkeypatch.setattr(s, "_codex_coding", exhausted)
    with pytest.raises(st.QuotaError):
        s._coding("code", "task1")


def test_pm_codex_quota_falls_back_to_readonly_claude_and_returns(ws, monkeypatch):
    s = st.Studio(ws)
    clock = [1000]
    monkeypatch.setattr(st.time, "time", lambda: clock[0])
    calls = []

    def codex(prompt, schema, label, images=None):
        calls.append("codex")
        if clock[0] == 1000:
            raise st.QuotaError("ChatGPT usage limit reached")
        return {"verdict": "approve", "summary": "codex"}

    monkeypatch.setattr(s, "_codex_pm", codex)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    seen = []

    def run(cmd, label, cwd, stdin=None):
        seen.append((cmd, label, stdin))
        body = {"verdict": "revise", "summary": "Claude PM", "feedback_for_dev": "fix"}
        return 0, "\n".join(json.dumps(e) for e in (
            {"type": "system", "session_id": "pm-sid"},
            {"type": "result", "is_error": False, "result": "Review xong.\n```json\n" + json.dumps(body) + "\n```"}))

    monkeypatch.setattr(s, "_run_proc", run)
    s.state["sessions"]["claude"] = "dev-sid"
    out = s._gpt("review task", {"required": ["verdict", "summary"]}, "task1_review_r1")
    assert out["summary"] == "Claude PM" and calls == ["codex"]
    cmd, label, stdin = seen[0]
    tools = cmd[cmd.index("--tools") + 1]
    assert "Write" not in tools and "Edit" not in tools and "Skill" in tools
    assert "Write" in cmd[cmd.index("--disallowedTools") + 1]
    assert "--resume" not in cmd and label.startswith("claude_pm_")
    assert "PM/REVIEWER" in stdin and "studio-task-workflow" in stdin and "JSON" in stdin
    cfg = json.loads((s.dir / "mcp_claude_pm_gpt.json").read_text(encoding="utf-8"))
    assert cfg["mcpServers"]["convertgame"]["env"]["CONVERTGAME_AGENT"] == "gpt"
    assert s.state["sessions"]["claude"] == "dev-sid" and s.state["sessions"]["claude_pm"] == "pm-sid"
    assert s.state["pm_routing"]["pm"] == "claude"
    # still cooling down: Claude PM continues without retrying Codex, resuming its own PM session
    s._gpt("review again", {}, "task1_review_r2")
    assert calls == ["codex"] and seen[1][0][seen[1][0].index("--resume") + 1] == "pm-sid"
    clock[0] = 1000 + 15 * 60 + 1
    assert s._gpt("review", {}, "task1_review_r3")["summary"] == "codex"
    assert s.state["pm_routing"]["pm"] == "codex" and "codex_retry_at" not in s.state["pm_routing"]


def test_claude_pm_quota_pauses_and_bad_json_is_an_error(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (0, json.dumps({
        "type": "result", "is_error": True, "api_error_status": 429, "result": "You've hit your limit"})))
    with pytest.raises(st.QuotaError):
        s._claude_pm("plan", st.PLAN_SCHEMA, "plan")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (0, json.dumps({
        "type": "result", "is_error": False, "result": "Tôi đã xem xong nhưng quên JSON. " * 20})))
    with pytest.raises(st.StudioError, match="JSON"):
        s._claude_pm("review", {}, "task1_review")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (0, json.dumps({
        "type": "result", "is_error": False, "result": '{"summary": "x"}'})))
    filled = s._claude_pm("plan", {"required": ["summary", "tasks"], "properties": {"tasks": {"type": "array"}}}, "plan")
    assert filled == {"summary": "x", "tasks": []}
    with pytest.raises(st.StudioError, match="schema"):
        s._claude_pm("plan", {"required": ["verdict"]}, "plan")


def test_prompt_writer_fallback_has_no_mcp_or_session(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(s, "_codex_pm", lambda *a, **kw: (_ for _ in ()).throw(st.QuotaError("rate limit")))
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    seen = []
    def run(cmd, label, cwd, stdin=None):
        seen.append(cmd)
        return 0, json.dumps({"type": "result", "session_id": "w", "result": '{"prompt_for_dev": "do it"}'})
    monkeypatch.setattr(s, "_run_proc", run)
    assert s._gpt("write", st.PROMPT_SCHEMA, "promptwriter_task1")["prompt_for_dev"] == "do it"
    assert json.loads((s.dir / "mcp_claude_pm_promptwriter.json").read_text(encoding="utf-8")) == {"mcpServers": {}}
    assert "mcp__convertgame" not in seen[0][seen[0].index("--allowedTools") + 1]
    assert "claude_pm" not in s.state["sessions"]


def test_codex_dev_quota_retries_claude_during_cooldown(ws, monkeypatch):
    s = st.Studio(ws)
    clock = [1000]
    monkeypatch.setattr(st.time, "time", lambda: clock[0])
    monkeypatch.setattr(s, "_recap", lambda agent: "recap")
    s.state["coding_routing"] = {"claude_retry_at": 2000, "claude": "codex"}
    monkeypatch.setattr(s, "_codex_coding", lambda *a: (_ for _ in ()).throw(st.QuotaError("Codex usage limit")))
    calls = []
    monkeypatch.setattr(s, "_claude", lambda p, l, resume=False, agent="claude": calls.append((agent, resume, p))
                        or {"text": "Claude done"})
    result = s._coding("code", "task1", resume=True)
    assert result["provider"] == "claude" and calls[0][:2] == ("claude", False) and calls[0][2].startswith("recap")
    assert "claude_retry_at" not in s.state["coding_routing"] and s.state["coding_routing"]["claude"] == "claude"


def test_dev_self_made_assets_are_reverted(ws):
    s = st.Studio(ws)
    s.project.mkdir(parents=True, exist_ok=True)
    s._git("init", "-q")
    keep = s.project / "Assets" / "Sprites" / "cat.png"
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"original")
    s._git("add", "-A")
    s._git("commit", "-q", "-m", "baseline")
    regen = s.project / "Assets" / "ConvertGame" / "Regenerated" / "lid.png"
    regen.parent.mkdir(parents=True)
    regen.write_bytes(b"nodecanvas")  # NodeCanvas output already present before the turn
    before = s._untracked_media()
    assert before == {"Assets/ConvertGame/Regenerated/lid.png"}
    # the Dev turn: repaints an original, draws a new sprite, writes code
    keep.write_bytes(b"repainted")
    (s.project / "Assets" / "Sprites" / "drawn.png").write_bytes(b"self-made")
    (s.project / "Assets" / "Sprites" / "drawn.png.meta").write_text("guid", encoding="utf-8")
    (s.project / "Assets" / "Cat.cs").write_text("class Cat {}", encoding="utf-8")
    reverted = s._revert_self_made_assets(before)
    assert keep.read_bytes() == b"original" and regen.read_bytes() == b"nodecanvas"
    assert not (s.project / "Assets" / "Sprites" / "drawn.png").exists()
    assert not (s.project / "Assets" / "Sprites" / "drawn.png.meta").exists()
    assert (s.project / "Assets" / "Cat.cs").exists()
    assert sorted(reverted) == ["Assets/Sprites/cat.png", "Assets/Sprites/drawn.png"]


def test_asset_and_fallback_rules_reach_every_role(ws):
    s = st.Studio(ws)
    s.project.mkdir(parents=True, exist_ok=True)
    s._sync_agent_rules()
    for name in ("CLAUDE.md", "AGENTS.md"):
        text = (s.project / name).read_text(encoding="utf-8")
        assert text.count(st.ASSET_RULES.splitlines()[0]) == 1 and "request_asset" in text
        assert text.count(st.PROVIDER_FALLBACK_RULE.splitlines()[0]) == 1 and "Claude PM/reviewer" in text
    old = (s.project / "AGENTS.md").read_text(encoding="utf-8").replace("NodeCanvas", "OLD", 1)
    (s.project / "AGENTS.md").write_text(old, encoding="utf-8")
    s._sync_agent_rules()
    assert st.ASSET_RULES in (s.project / "AGENTS.md").read_text(encoding="utf-8")
    assert "request_asset" in st.PM_ROLE and "request_asset" in st.DEV_RULES


def test_tester_quota_switches_before_codex_starts(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(s, "_recap", lambda agent: st.TESTER_RULES)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (0, json.dumps({
        "type": "result", "is_error": True, "api_error_status": 429,
        "result": "You've hit your 5-hour limit"})))
    def codex(prompt, label, agent):
        assert agent == "tester" and "StudioTest" in prompt
        assert s.state["coding_routing"]["tester"] == "codex"
        assert st.Studio(ws).state["coding_routing"]["tester"] == "codex"
        return {"text": "wrote tests"}
    monkeypatch.setattr(s, "_codex_coding", codex)
    result = s._coding("write tests", "task2_tester_r1", agent="tester")
    assert result["provider"] == "codex" and result["text"] == "wrote tests"
    assert any("Codex Tester" in m["text"] for m in s.messages())


def test_codex_tester_keeps_role_and_uses_separate_invocation(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_codex", lambda: "codex")
    s.state["sessions"]["gpt"] = "pm-session"
    def run(cmd, label, cwd, stdin=None):
        assert "STUDIO ROLE: TESTER" in stdin and "Only edit Assets/Editor/ConvertGameStudio/Tests/" in stdin
        assert "resume" not in cmd and 'sandbox_mode="workspace-write"' in cmd
        assert "CONVERTGAME_AGENT = \"tester\"" in " ".join(cmd)
        st.Path(cmd[cmd.index("-o") + 1]).write_text("tests ready", encoding="utf-8")
        return 0, ""
    monkeypatch.setattr(s, "_run_proc", run)
    assert s._codex_coding("continue tests", "task2_tester_r1", "tester")["provider"] == "codex"
    assert s.state["sessions"]["gpt"] == "pm-session"


def test_sandbox_failure_is_not_a_successful_tester_report(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_codex", lambda: "codex")
    failure = {"type": "item.completed", "item": {"type": "command_execution", "status": "failed",
               "exit_code": -1, "aggregated_output": "helper_unknown_error: setup refresh had errors"}}
    def run(cmd, *args, **kwargs):
        st.Path(cmd[cmd.index("-o") + 1]).write_text("Blocked, zero tests", encoding="utf-8")
        return 0, json.dumps(failure)
    monkeypatch.setattr(s, "_run_proc", run)
    with pytest.raises(st.SandboxSetupError):
        s._codex_coding("write tests", "task3_tester", "tester")
    assert not any("Codex đã hoàn thành" in m["text"] for m in s.messages())
    assert "codex_coding" not in s.state.get("usage", {})


def test_sandbox_setup_failure_pauses_without_review_or_decision(ws, monkeypatch):
    s = st.Studio(ws)
    s.state.update(status="running", phase="work")
    def blocked():
        raise st.SandboxSetupError("helper_unknown_error: setup refresh had errors")
    monkeypatch.setattr(s, "_step", blocked)
    s._run()
    assert s.state["status"] == "paused" and not s.state.get("pending")
    assert "setup refresh" in s.state["error"]
    assert s.messages()[-1]["kind"] == "report"


def test_recovered_commands_clear_transient_sandbox_failure():
    failed = json.dumps({"type": "item.completed", "item": {"type": "command_execution", "status": "failed",
                        "exit_code": -1, "aggregated_output": "helper_unknown_error: setup refresh had errors"}})
    assert st._sandbox_setup_failed(failed)
    recovered = json.dumps({"type": "item.completed", "item": {"type": "command_execution", "status": "completed",
                           "exit_code": 0, "aggregated_output": "skill read successfully"}})
    assert not st._sandbox_setup_failed(failed + "\n" + recovered)
    quoted_report = json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                               "text": "previous helper_unknown_error: setup refresh had errors"}})
    assert not st._sandbox_setup_failed(quoted_report)


@pytest.mark.parametrize("exit_code", [0, 1])
@pytest.mark.parametrize("message", ["You've hit your limit · resets at 8pm",
                                      "You've hit your 5-hour limit · resets 7pm (Asia/Ho_Chi_Minh)"])
def test_claude_quota_on_zero_exit(ws, monkeypatch, exit_code, message):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (exit_code, json.dumps({
        "type": "result", "is_error": True, "result": message})))
    with pytest.raises(st.QuotaError):
        s._claude("code", "task1")


def test_structured_claude_limit_switches_to_codex(ws, monkeypatch):
    s = st.Studio(ws)
    monkeypatch.setattr(st, "find_claude", lambda: "claude")
    monkeypatch.setattr(s, "_recap", lambda agent: "handoff")
    monkeypatch.setattr(s, "_run_proc", lambda *a, **kw: (0, json.dumps({
        "type": "result", "subtype": "success", "is_error": True,
        "api_error_status": 429, "api_error": "usage_limit_reached", "result": "Unavailable"})))
    calls = []
    monkeypatch.setattr(s, "_codex_coding", lambda p, l, a: calls.append(a) or {"text": "Codex done"})
    assert s._coding("code", "task2")["text"] == "Codex done"
    assert calls == ["claude"]
    assert s.state["coding_routing"]["claude"] == "codex"


def test_codex_coder_is_separate_and_writable(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["sessions"]["gpt"] = "reviewer-session"
    monkeypatch.setattr(st, "find_codex", lambda: "codex")
    def run(cmd, label, cwd, stdin=None):
        assert 'sandbox_mode="workspace-write"' in cmd
        assert "resume" not in cmd and "--output-schema" not in cmd
        assert "CLAUDE.md" in stdin and "handoff" in stdin
        assert "STUDIO ROLE: DEV" in stdin
        assert "authorized to implement and edit game code" in stdin
        assert "read relevant SKILL.md" in stdin
        from pathlib import Path
        Path(cmd[cmd.index("-o") + 1]).write_text("done", encoding="utf-8")
        return 0, ""
    monkeypatch.setattr(s, "_run_proc", run)
    assert s._codex_coding("handoff", "task1", "claude")["text"] == "done"
    assert s.state["sessions"]["gpt"] == "reviewer-session"


def test_role_rules_upgrade_existing_project(ws):
    s = st.Studio(ws)
    s.project.mkdir(parents=True, exist_ok=True)
    agents = s.project / "AGENTS.md"
    agents.write_text("Developer là Claude Code; bạn (ChatGPT) là PM/reviewer, chỉ đọc\nCustom project rule\n", encoding="utf-8")
    s._sync_agent_rules()
    text = agents.read_text(encoding="utf-8")
    assert "Custom project rule" in text
    assert "bạn (ChatGPT) là PM/reviewer, chỉ đọc" not in text
    assert "Codex Dev" in text and "SKILL.md" in text
    assert "Codex PM/reviewer" in text and "KHÔNG sửa code" in text
    s._sync_agent_rules()
    assert agents.read_text(encoding="utf-8") == text


def test_activity_line():
    codex = json.dumps({"type": "item.started", "item": {"type": "command_execution",
                                                         "command": "powershell -Command 'Get-Content Docs/gdd.md'"}})
    claude = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Edit", "input": {"file_path": "D:/p/Assets/Scripts/Cat.cs"}}]}})
    assert st._activity(codex) == "chạy Get-Content Docs/gdd.md"
    assert st._activity("noise\n" + claude) == "Edit Cat.cs"


def test_resume_without_session_resends_task_prompt(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, tester=False)
    s.state.update(phase="work", plan=[{"id": 1, "title": "T", "goal": "g", "acceptance": ["a"], "status": "doing",
                                        "prompt": "ORIGINAL TASK PROMPT"}])
    seen = []
    monkeypatch.setattr(s, "_setup_project", lambda: None)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    monkeypatch.setattr(s, "_gpt", lambda p, sc, l, images=None: {"verdict": "approve", "summary": "ok", "feedback_for_dev": "",
                                                     "question": "", "options": []})
    monkeypatch.setattr(s, "_claude", lambda p, l, resume=False, agent="claude": seen.append((p, resume)) or {"text": "done"})
    s.resume()
    _wait(s)
    assert seen[0][0].startswith("ORIGINAL TASK PROMPT") and seen[0][1] is False


def test_tester_writes_tests_and_cannot_touch_game_code(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, tester=True)
    s._setup_project()
    s.state.update(phase="work", plan=[{"id": 1, "title": "Core", "goal": "g", "acceptance": ["a"], "status": "todo"}])
    reviews = []

    def fake_gpt(prompt, schema, label, images=None):
        if schema is st.PROMPT_SCHEMA:
            return {"prompt_for_dev": "implement Play"}
        reviews.append(prompt)
        return {"verdict": "approve", "summary": "ok", "feedback_for_dev": "", "question": "", "options": [],
                "tests_need_fix": False, "feedback_for_tester": ""}

    def fake_claude(prompt, label, resume=False, agent="claude"):
        game = s.project / "Assets" / "Scripts" / "Game.cs"
        if agent == "tester":
            assert "StudioTest" in prompt and "implement Play" in prompt
            (s.project / st.TEST_DIR / "Task1Tests.cs").write_text('// [StudioTest("1")]\n', encoding="utf-8")
            game.write_text("// tester tried to change game code\n", encoding="utf-8")  # must be reverted
            (s.project / "Assets" / "Hack.cs").write_text("x", encoding="utf-8")  # must be deleted
            return {"text": "wrote 1 test", "cost": 0.01}
        game.write_text("public class Game { public void Play() { /* real */ } }\n", encoding="utf-8")
        return {"text": "implemented", "cost": 0.02}

    monkeypatch.setattr(s, "_gpt", fake_gpt)
    monkeypatch.setattr(s, "_claude", fake_claude)
    s.resume()
    _wait(s)
    assert s.state["plan"][0]["status"] == "done" and s.state["plan"][0]["has_tests"]
    assert "/* real */" in (s.project / "Assets" / "Scripts" / "Game.cs").read_text()
    assert not (s.project / "Assets" / "Hack.cs").exists()
    assert (s.project / st.HARNESS_DIR / "Core" / "StudioTestHarness.cs").exists()
    assert "Báo cáo của Tester" in reviews[0]
    roles = {m["role"] for m in s.messages()}
    assert "tester" in roles
    snap = s.snapshot()
    assert snap["commits"][0]["msg"].startswith("task 1") and snap["stages"] == st.STAGES


def test_skills_and_smoke_harness_installed(ws):
    s = st.Studio(ws)
    s._setup_project()
    skills = s.project / ".claude" / "skills"
    assert (skills / "unity-il2cpp-restore" / "SKILL.md").exists() and "unity-editor-tests" in s.state["skills"]
    assert "studio-task-workflow" in s.state["skills"]
    for source in (st.Path(st.__file__).parent / "playbooks").glob("*/SKILL.md"):
        for resource in source.parent.rglob("*"):
            if resource.is_file():
                relative = resource.relative_to(source.parent)
                claude = skills / source.parent.name / relative
                codex = s.project / ".agents/skills" / source.parent.name / relative
                assert claude.read_bytes() == resource.read_bytes() == codex.read_bytes()
    core = s.project / st.HARNESS_DIR / "Core"
    assert "EnterPlaymode" in (core / "StudioPlaySmoke.cs").read_text(encoding="utf-8")
    assert (core / "StudioBridge.cs").exists() and (core / "ConvertGameStudio.Editor.asmdef").exists()
    assert s.state["settings"]["play_smoke"] is True


def test_project_folder_can_be_chosen_and_moved(ws, tmp_path_factory):
    s = st.Studio(ws)
    out = tmp_path_factory.mktemp("unity") / "KittyJam"
    with pytest.raises(st.StudioError):
        s.set_project_dir("relative/path")
    s.set_project_dir(str(out))          # chosen before the project exists
    s._setup_project()
    assert s.project == out.resolve() and (out / ".git").is_dir() and (out / "CLAUDE.md").exists()
    assert not (s.dir / "project").exists()
    moved = out.parent / "Moved"
    s.state["sessions"]["claude"] = "sid"
    s.set_project_dir(str(moved))        # move an existing project
    assert (moved / "Assets" / "Scripts" / "Game.cs").exists() and not out.exists()
    assert "claude" not in s.state["sessions"] and st.Studio(ws).project == moved.resolve()
    (out.parent / "Busy").mkdir()
    (out.parent / "Busy" / "x.txt").write_text("x")
    with pytest.raises(st.StudioError):
        s.set_project_dir(str(out.parent / "Busy"))
    s.reset()
    assert s.project == moved.resolve()


def test_scenario_lookup(tmp_path):
    from convertgame import unity_run
    tests = tmp_path / unity_run.TEST_DIR
    tests.mkdir(parents=True)
    assert unity_run.scenario_for(tmp_path, 3) is None
    for n in (1, 2, 5):
        (tests / f"Task{n}Scenario.json").write_text("{}")
    assert unity_run.scenario_for(tmp_path, 3).name == "Task2Scenario.json"
    assert unity_run.scenario_for(tmp_path, 5).name == "Task5Scenario.json"
    assert not unity_run.editor_open(tmp_path) and not unity_run.bridge_alive(tmp_path)


def test_quota_pauses_and_resume_writes_task_prompt(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, tester=False)
    s.state.update(phase="work", plan=[{"id": 1, "title": "T", "goal": "g", "acceptance": ["a"], "status": "todo"}])
    monkeypatch.setattr(s, "_setup_project", lambda: None)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    quota = {"on": True}
    seen = []

    def fake_gpt(prompt, schema, label, images=None):
        if quota["on"]:
            raise st.QuotaError("ChatGPT đã hết lượt dùng của gói: try again at 3:46 PM")
        return {"prompt_for_dev": "REAL PROMPT"} if schema is st.PROMPT_SCHEMA else \
            {"verdict": "approve", "summary": "ok", "feedback_for_dev": "", "question": "", "options": []}

    monkeypatch.setattr(s, "_gpt", fake_gpt)
    monkeypatch.setattr(s, "_claude", lambda p, l, resume=False, agent="claude": seen.append(p) or {"text": "done"})
    s.resume()
    _wait(s)
    assert s.state["status"] == "paused" and s.messages()[-1]["kind"] == "quota" and not seen
    assert s.state["plan"][0]["status"] == "doing" and not s.state["plan"][0].get("prompt")
    quota["on"] = False
    s.resume()
    _wait(s)
    assert len(seen) == 1 and seen[0].startswith("REAL PROMPT") and "game-specialists" in seen[0] and s.state["plan"][0]["status"] == "done"
    assert "3:46 PM" in st._agent_error('{"type":"error","message":"You hit your usage limit. try again at 3:46 PM."}')
    assert st.LIMIT_RE.search("You\u2019ve hit your usage limit")


def test_protocol_result_parsing_and_task_block(ws):
    report = """✅ Xong phần ghép mèo, cảm ơn Tester!

```
RESULT
id:         task3/r1
status:     partial
changed:    [Assets/Scripts/A.cs, Assets/Scripts/B.cs]
evidence:
  - R1_CatsFly: pass
  - ref_01: fail 52%
risks:      [tween stub]
blocked_on: none
friction:   [context_pack thiếu giá extender]
```"""
    r = st.Studio.parse_result(report)
    assert r["status"] == "partial" and r["changed"] == ["Assets/Scripts/A.cs", "Assets/Scripts/B.cs"]
    assert r["evidence"] == ["R1_CatsFly: pass", "ref_01: fail 52%"] and r["friction"] == ["context_pack thiếu giá extender"]
    assert st.Studio.parse_result("no block") == {}
    s = st.Studio(ws)
    block = s._task_block({"id": 3, "done_when": ["R1_CatsFly passes"], "acceptance": []}, "implement", "1. sửa A\n2. sửa B")
    assert block.startswith("```\nTASK") and "done_when:\n  - R1_CatsFly passes" in block and "  2. sửa B" in block


def test_judgement_only_review_is_approved_and_fresh_retry(ws, monkeypatch):
    s = st.Studio(ws)
    s.state["settings"].update(unity_check=False, tester=False, max_rounds=9)
    s.state.update(phase="work", plan=[{"id": 1, "title": "T", "goal": "g", "acceptance": ["a"], "status": "todo"}])
    monkeypatch.setattr(s, "_setup_project", lambda: None)
    monkeypatch.setattr(s, "_git", lambda *a: "")
    reviews = iter([
        {"verdict": "revise", "summary": "x", "findings": [{"at": "A.cs:1", "severity": "blocking", "rule": "R1", "want": "fly"}]},
        {"verdict": "revise", "summary": "x", "findings": [{"at": "A.cs:2", "severity": "blocking", "rule": "R2", "want": "stop"}]},
        {"verdict": "revise", "summary": "nit", "findings": [{"at": "A.cs:3", "severity": "judgement", "rule": "style", "want": "rename"}],
         "note_to_producer": "😊 Gần xong rồi"},
    ])
    calls = []

    def fake_gpt(prompt, schema, label, images=None):
        if schema is st.PROMPT_SCHEMA:
            return {"prompt_for_dev": "1. làm A", "done_when": ["R1_x passes"], "complexity": "normal", "note_to_producer": "Bắt đầu nhé"}
        return {**next(reviews), "feedback_for_dev": "", "question": "", "options": []}

    def fake_claude(prompt, label, resume=False, agent="claude"):
        calls.append({"resume": resume, "model": getattr(s, "_model_override", None), "prompt": prompt})
        s.state["sessions"]["claude"] = "sid"
        return {"text": "ok\n```\nRESULT\nstatus: done\nfriction: [tool chậm]\n```"}

    monkeypatch.setattr(s, "_gpt", fake_gpt)
    monkeypatch.setattr(s, "_claude", fake_claude)
    s.resume()
    _wait(s)
    task = s.state["plan"][0]
    assert task["status"] == "done" and task["done_when"] == ["a", "R1_x passes"]
    assert "```\nTASK" in calls[0]["prompt"] and "FIX" in calls[1]["prompt"] and "severity: blocking" in calls[1]["prompt"]
    assert calls[2]["resume"] is False and calls[2]["model"] == "opus" and "prior:" in calls[2]["prompt"]  # fresh retry
    lessons = (s.dir / "lessons.md").read_text(encoding="utf-8")
    assert "tool chậm" in lessons and "blocking: fly (R1)" in lessons and "gợi ý: rename" in lessons
    texts = [m["text"] for m in s.messages()]
    assert "Bắt đầu nhé" in texts and "😊 Gần xong rồi" in texts


def test_proposals_must_be_answered_before_acting(ws, monkeypatch):
    import importlib
    s = st.Studio(ws)
    s.state.update(phase="work", plan=[{"id": 4, "title": "T", "goal": "g", "acceptance": ["a"], "status": "doing"}])
    s._save()
    monkeypatch.setenv("CONVERTGAME_STUDIO_DIR", str(s.dir))
    monkeypatch.setenv("CONVERTGAME_AGENT", "gpt")
    import convertgame.studio_mcp as m
    m = importlib.reload(m)
    out = m.propose_solution("claude", "nút đè tim", "shot_2", "dời nút sang phải", "R5_Layout pass")
    pid = out.split("#")[1].split(".")[0]
    monkeypatch.setenv("CONVERTGAME_AGENT", "claude")
    m = importlib.reload(m)
    assert "decision must be" in m.respond_proposal(pid, "maybe", "vì sao đó rất dài", "x")
    assert "concrete reason" in m.respond_proposal(pid, "agree", "ok", "làm theo đề xuất")
    assert "No proposal" in m.respond_proposal("zzzzz", "agree", "lý do đủ dài ở đây", "kế hoạch đủ dài")
    ctx = s._team_context("claude")
    assert f"#{pid}" in ctx and "CHƯA trả lời" in ctx and "respond_proposal" in ctx
    s._check_responses(s.state["plan"][0], "claude")
    assert "chưa trả lời đề xuất" in s.messages()[-1]["text"] and "chưa trả lời đề xuất" in (s.dir / "lessons.md").read_text(encoding="utf-8")
    assert m.respond_proposal(pid, "counter", "dời nút làm lệch ảnh gốc ref_01", "thu nhỏ khung tim như ảnh gốc").startswith("Recorded")
    msg = s.messages()[-1]
    assert msg["kind"] == "response" and msg["data"]["decision"] == "counter" and "Mình có cách khác" in msg["text"]
    assert "bạn đã trả lời" in s._team_context("claude")
    assert "CHƯA trả lời" not in s._team_context("claude")
    assert "dời nút làm lệch ảnh gốc" not in s._team_context("claude")
    count = len(s.messages())
    assert m.respond_proposal(pid, "agree", "lý do mới đủ dài", "kế hoạch mới đủ dài").startswith("Already recorded")
    assert len(s.messages()) == count
    # The response sharing a pid must never replace the original PM as its author.
    monkeypatch.setenv("CONVERTGAME_AGENT", "tester")
    m = importlib.reload(m)
    assert "another agent" in m.respond_proposal(pid, "agree", "lý do đủ dài rồi", "kế hoạch đủ dài rồi")
    monkeypatch.setenv("CONVERTGAME_AGENT", "gpt")
    m = importlib.reload(m)
    assert "own proposal" in m.respond_proposal(pid, "agree", "lý do đủ dài rồi", "kế hoạch đủ dài rồi")
    assert f"#{pid}" not in s._team_context("gpt").split("Phản hồi của Dev/Tester")[0]
    assert "Phản hồi của Dev/Tester" in s._team_context("gpt") and "thu nhỏ khung tim" in s._team_context("gpt")
    n = len(s.messages())
    s._check_responses(s.state["plan"][0], "claude")
    assert len(s.messages()) == n  # answered: no reminder


def test_broadcast_response_keeps_original_author(ws, monkeypatch):
    import importlib
    s = st.Studio(ws)
    s.state["plan"] = [{"id": 1, "status": "doing"}]
    s._save()
    monkeypatch.setenv("CONVERTGAME_STUDIO_DIR", str(s.dir))
    monkeypatch.setenv("CONVERTGAME_AGENT", "gpt")
    import convertgame.studio_mcp as m
    m = importlib.reload(m)
    pid = m.propose_solution("all", "fix layout", "reference evidence", "restore exact assets", "capture ref_01").split("#")[1].split(".")[0]
    for agent in ("claude", "tester"):
        monkeypatch.setenv("CONVERTGAME_AGENT", agent)
        m = importlib.reload(m)
        assert m.respond_proposal(pid, "agree", "Original assets match reference", "Check actual scene wiring").startswith("Recorded")
        assert "của PM" in s.messages()[-1]["text"]
        assert s.messages()[-1]["data"]["to"] == "gpt"
    assert len([x for x in s.messages() if x["kind"] == "response"]) == 2


def test_batch_keeps_active_task_all_criteria_and_approval_gate(ws):
    s = st.Studio(ws)
    active = {"id": 8, "status": "doing", "title": "UI", "prompt": "existing prompt"}
    s.state["plan"] = [active,
        {"id": 13, "status": "todo", "title": "Visual", "goal": "restore", "acceptance": ["same assets"],
         "reference_ids": ["ref_01"], "visual_delivery": True},
        {"id": 9, "status": "todo", "title": "Challenge", "goal": "finish", "acceptance": ["save progress"]},
        {"id": 12, "status": "todo", "title": "Quảng cáo/IAP — producer duyệt", "acceptance": ["ask producer"]}]
    s.batch_remaining_tasks()
    assert s.state["plan"][0] is active and active["prompt"] == "existing prompt"
    assert [t["id"] for t in s.state["plan"]] == [8, 13, 12]
    task = s.state["plan"][1]
    assert task["batched"] and task["visual_delivery"] and task["reference_ids"] == ["ref_01"]
    assert len(task["acceptance"]) == 2 and "same assets" in task["acceptance"][0]
    assert [t["id"] for t in task["source_tasks"]] == [13, 9]
    s.batch_remaining_tasks()
    assert len(s.state["plan"]) == 3
