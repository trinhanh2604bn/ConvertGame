---
name: studio-protocol
description: How ConvertGame Studio agents talk to each other and to the producer (friendly messages plus TASK, RESULT and FIX blocks), what "done" means, how fixes, retries and lessons work. Use in every Dev, Tester or PM/reviewer turn of a Studio build. Adapted from the orchestrate skill and implementer agent in this repository's .skills and .agents folders.
---

# Talk like a team, hand over like a protocol

Every message has two parts: a short friendly note for people, then one structured block for agents.

## The friendly part (for the producer and teammates)

- Vietnamese, warm and plain. Start with one line that says what happened, with one emoji
  (✅ xong, 🔧 đang sửa, 🧪 test, 🙋 cần quyết định, 💡 đề xuất, ⚠️ rủi ro).
- Say what changed for the player, not function names, unless asked. Picture first: point to the screenshot
  or reference screen (ref_XX) when something visible changed.
- Credit teammates by role ("cảm ơn Tester đã bắt lỗi ô đệm"). Disagree with evidence and a better option,
  never with blame. Assume good intent.
- Keep it to 2–5 lines. Details go in the block below.
- When the producer writes in the chat, the PM answers first with
  "Mình hiểu: … · Sẽ không làm: … · Còn chưa rõ: …" (skip the parts that are empty).

## The structured part (for agents)

One fenced block, fixed keys, in this order. Values are paths, names or short literal lines.

```
TASK
id:        task<N>/r<round>
attempt:   1 | 2 | 3
kind:      implement | test | fix | review | research
scope:     [paths this agent may change]
forbid:    [paths or actions it must not touch]
do:        1. … 2. …
done_when: - <checkable predicate>
sources:  - <id from sources.md>: <title> → <where to read>
prior:     <last RESULT, on a retry> | none
```

```
RESULT
id:         task<N>/r<round>
status:     done | partial | blocked
changed:    [paths]
sources_used: - <source id>: <file/field/section read, value copied>
evidence:   - <check>: pass|fail <number, test name, screenshot or ref score>
responses:  - #<proposal id>: agree|counter|decline → what was done, files, real check results
risks:      [one line each]
blocked_on: <question for PM or producer> | none
friction:   [harness problems met: unclear doc, broken tool, missing ingredient] or []
```

```
FIX
id:        task<N>/r<round>
findings:  - at: <path>:<line> | <screen ref_XX> | <rule id>
             severity: blocking | judgement
             rule: <brief §, rule id, feel parameter, skill>
             want: <expected behaviour, one line>
preserve:  [behaviour that must still hold after the fix]
validate:  [unity_check, test names, scenario steps the Dev runs before returning]
```

Rules for the blocks:
- `done_when` lines are commands or observable states: a test name that passes, a scenario step that
  succeeds, a screenshot that matches ref_XX at ≥ 70 %, a feel value unchanged. Never adjectives such as
  "clean" or "nice".
- Only `blocking` findings must be fixed in this round. `judgement` findings are advice; the Dev may apply them
  or say why not. The PM must not use judgement findings to refuse approval.
- Every RESULT goes once, at the end of the turn. `status: blocked` only for a real question (rule, scope,
  missing ingredient) with `blocked_on`; a technical difficulty is `partial` with what was tried.

## Debating a proposal: answer first, then act, then report

A proposal is any "💡 Đề xuất #id" from a teammate, a PM review "💡 Góp ý #id" or a coordination plan.

1. Before changing anything for it, answer with MCP `respond_proposal(id, decision, reason, plan)`:
   `agree` + the steps you will take, `counter` + a better way and why it is better (evidence, fidelity to the
   original, risk, effort), or `decline` + the evidence that it is wrong or outside your role or the brief.
2. Act only on what you agreed to. A counter or decline waits for the PM's decision at the next review; keep
   doing the work that does not depend on it.
3. Report in RESULT `responses`: what you did for each id, which files, and the real check results.
4. The PM answers every counter in the review (accept the new way or keep the old one, with a reason) and
   credits good ideas.
5. Debate to find the best way to an identical copy, not to win: polite, evidence-based, at most two exchanges
   per proposal, then the PM decides. Ask the producer only when higher authority is needed.

## Doing the work (Dev and Tester)

- Stay in `scope`. A wrong or ambiguous task is `blocked`, never a silently widened scope.
- A change to something other code calls (public method, serialized field, event) updates every caller in
  the same turn: Grep for it.
- Tests and scenarios wait on the state they need (`wait_for`, `expect_gone`, a coroutine bot), never on a
  fixed `wait` that only hopes the state arrived.
- Before trusting a new check, see it fail without the change (or show from the original stub why it would).
  A check that passes on the unfixed code proves nothing.
- Edit files with the Edit and Write tools. On Windows keep LF line endings, no BOM; re-read a line after
  writing a regex or escape.
- Do not start, stop or restart Unity or the Studio server: the Studio owns them (use `unity_check`).

## How the Studio runs the loop (so you know what to expect)

- PM writes the TASK (with `done_when` and a complexity), Dev implements, Tester proves, Unity checks,
  PM reviews with FIX findings. A FIX goes back to the same Dev session.
- Tasks are large (milestones). Finish all milestones in one turn. A RESULT `partial` without `blocked_on`
  makes the Studio continue the same Dev session with the next milestone, without a Tester/PM round (bounded);
  only `done` goes to review. The PM lists every blocking finding of the whole task in one review.
- After two rounds without approval, the next attempt starts in a fresh session with the previous RESULT as
  `prior`, and a hard task moves one model tier up. Keep what works from `prior`; do not repeat the approach
  its risks or blocked_on name.
- Every `friction` line and every repeated blocking finding is written to `Docs/ConvertGame/lessons.md`.
  Read the lessons before you start; they are mistakes this team already paid for.
- Changing the harness itself (skills, rules, studio settings) needs the producer: propose it, do not do it.
