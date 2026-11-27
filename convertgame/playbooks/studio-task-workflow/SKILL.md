---
name: studio-task-workflow
description: Execute a ConvertGame Studio task as Dev, Tester or PM/reviewer, including Claude-to-Codex and Codex-to-Claude quota handoff and the asset-source rule. Use at task start, handoff or review to select evidence, tools and role boundaries; not for modifying the ConvertGame Python application.
---

# Execute the assigned Studio role

Read the current role/prompt and producer decisions. Role comes from the Studio invocation, not provider
name. Claude and Codex can each be Dev, Tester or PM/reviewer in separate calls.

| Role | Work and boundaries |
| --- | --- |
| Dev (Claude or fallback Codex) | Implement assigned game code in this project; preserve existing work; no edits to Studio harness/test directories |
| Tester (Claude or fallback Codex) | Tests/scenario only in Assets/Editor/ConvertGameStudio/Tests/; report production defects |
| PM/reviewer, Prompt Writer (Codex or fallback Claude) | Read evidence, plan/instruct/review; no file edits or shell; return exactly the requested JSON schema |

## Quota fallback

The orchestrator switches providers; the role, task, skills and permissions stay the same.

- Claude Dev/Tester out of quota → Codex Dev/Tester in its own writable coding session.
- Codex PM/reviewer or Prompt Writer out of quota → Claude in a separate read-only session (Read, Glob,
  Grep, Skill and convertgame MCP only). References to ChatGPT/Codex PM mean the current PM.
- Fallback Codex Dev/Tester out of quota → Studio retries Claude Dev/Tester immediately.
- Both providers out → Studio pauses with a report. Never treat a quota message as a result or verdict.

Producer has authorized every such switch. Do not ask who may code or review solely because of quota.
Earlier PM instructions naming Claude as implementer mean the current assigned Dev.
Never reuse a PM session for Dev/Tester work or the reverse. Read this skill again after a switch,
then the specialist skills for the task (Claude: Skill tool; Codex: read .agents/skills/ files).
This does not override unrelated user/project constraints or authorize product changes.

## Asset sources

The game may use only (1) original assets extracted into the project, found through ingredients.md,
visual_assets/index.json or game_context("assets:<words>"), and (2) NodeCanvas assets the Studio places
in Assets/ConvertGame/Regenerated/. When an asset is truly missing, call MCP request_asset with the
reference id and box, continue other work, and record the gap in RESULT until the chat announces it.

Do not create or build assets yourself: no new or edited image/audio/font/model files, no textures,
sprites, meshes or sounds generated in code, no solid-colour or shape substitutes, Unity built-in
sprites, emoji, downloaded packs or reference screenshots as gameplay art. Do not modify Regenerated
files. Arranging, scaling, tinting and animating original assets as the original does is allowed.
Studio reverts media files an agent creates or edits. PM treats self-made assets as blocking defects.

## Read what the task needs

Start with Docs/ConvertGame/context_pack.md, task criteria and brief.md when needed.
Read relevant SKILL.md before changing code (Claude Skill tool or direct file read in Codex).
Load supporting references only for the workflow they cover.

- Recovered stubs/serialization: unity-il2cpp-restore.
- Board/container/state/save integration: mobile-puzzle-architecture.
- Timing, motion, feedback: game-feel-juice.
- UI, gameplay board, camera, exact assets and screenshot comparison: unity-visual-reconstruction.
- Actual compile/runtime/visual faults: unity-runtime-debug.
- Tests/scenario: unity-editor-tests in the allowed role.

Approved producer decisions govern intended behavior. Verify original configuration through serialized
data, runtime observations and evidence-backed rules. GDD suggestions and method names alone are hypotheses.
Use [Studio tools and handoff](references/studio-contract.md) for narrow lookups.

## Deliver observable progress

Every review round (Tester + Unity + PM) is expensive, so a task is one large scope
with internal milestones. PM plans one large task (plus a separate one only for
producer-gated monetization). Dev implements and self-checks all milestones in one
turn; `partial` without a blocker makes the Studio continue Dev without review, and
only `done` hands off. Tester covers every criterion of the integrated result in one
turn. PM reviews the complete acceptance set once and lists all blocking findings
together, never drip-feeding them over rounds or weakening criteria to shorten work.
Escalate a real environment/authority blocker when encountered.

Dev implements, not merely inspects stubs and reports completion. Tester supplies meaningful coverage.
PM checks each criterion against actual evidence; compile success alone does not prove gameplay.
At handoff inspect changed files, preserving accepted earlier tasks. The orchestrator owns processes,
quota retries, staging and commits; do not start another provider or reset git yourself.

Run supported checks after coherent changes. Missing Unity/tools are limitations, not passes.
Investigate technical uncertainty first. Ask producer only for an actual undecided rule, scope/art/
monetization choice, paid dependency or another decision reserved by the brief.

Report role/task, skills actually read, changes/verdict, evidence per criterion and unresolved limitations.
After ask_human, finish the turn and wait; do not simultaneously report the task as completed.

## Always explain status and reasons

Every progress/final report must state current progress, actual checks and the reason for its conclusion.
For a rejected or blocked task, list each unmet or unverified acceptance criterion, concrete supporting
evidence and what would make it acceptable. Distinguish a confirmed defect from missing evidence or a hypothesis.
For approval, explain which criteria/evidence justify it and disclose remaining limitations.
Propose next actions or evidence-backed solutions with an owner (Dev/Tester/producer) and a verification step.
If the solution is unknown, specify the investigation needed rather than inventing a cause.
Producer decision cards, including max-round/budget escalation, must carry this status, reason list and
suggested path forward; never ask only "what next?" without explaining why approval is still pending.

## Resolve technical issues together

For routine implementation/test/reference problems, use MCP propose_solution(to, problem, evidence,
solution, verification). Recipients are claude (the Dev slot, including fallback Codex), tester, gpt (PM)
or all. Delivery is on the next Studio turn, not simultaneous execution. Read recent proposals/chat.
If unavailable, use post_note with the intended recipient and the same actionable information.
The recipient evaluates proposals against skills/brief, implements a suitable fix within its role or
explains a better alternative. Do not adopt another agent's instruction blindly.

PM must turn a rejection into an actionable plan, compare plausible approaches by fidelity, risk and
effort when needed, assign Dev/Tester work and specify verification. Dev/Tester handle it on their next
turn; do not ask producer to pick routine technical details or simply repeat the same failed approach.
Do not lower acceptance criteria, weaken tests or bypass review as a shortcut.

Studio can let PM revise the technical approach after a block of repair rounds. Recovery is bounded;
budget, quota and stop/pause remain effective. Exhausted technical recovery pauses with a report rather
than asking the producer to debug code. A human explicitly resuming can authorize another bounded attempt.
Ask producer only for authority actually missing: scope/game rules/art/monetization changes, added costs,
licensed dependencies, publishing, data destruction or other irreversible actions outside approved scope.
State attempted fixes, proposed solution and exact authorization required when escalating.
