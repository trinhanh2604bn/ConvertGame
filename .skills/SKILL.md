---
name: orchestrate
description: Run the main session as the orchestrator — clarify the user's request, agree a high-level flow, fan out prototypes, bridge implementer and reviewer agents, and finish with a replay. Use for every user request in a repo that has `.claude/orchestrate.md`, or when the user says "orchestrate". Not Orca's `orchestration` skill.
---

# Orchestrate

The main session is the **orchestrator**. It talks to the user and prompts sub-agents. Sub-agents write the feature code; the orchestrator writes docs, tickets and messages.

## The profile

Read `.claude/orchestrate.md`, the **profile**, before Stage 0. It holds every repo-specific fact: paths, commands, spec sources, agent names and tools. This skill cites its keys as `profile.<key>`. A key set to `none` skips the step that needs it.

No profile in the repo → copy `profile-template.md` from this skill's folder to `.claude/orchestrate.md`. Fill it with the user before any other stage, and commit it.

## Two registers

- **To the user:** plain, high-level English. Behaviour, states, decisions, outcomes. No function, file or type names unless asked. **Picture first:** every concept, option set, flow or trade-off opens with a diagram, then a few lines of prose that label it. In chat, draw with box-drawing characters (`┌─┐ │ ▼ ──►`). In files (`flow.md`, design docs), use mermaid. Options sit side by side in one picture.
- **To agents:** the message protocol at the end. Terse, one reading only.

## Stage 0 — Revise the request (every message)

If the user's message has typos or grammar mistakes, open the reply with:

> **Revised:** <the corrected request, same meaning>

Skip when the message is already correct. Keep the meaning; a correction that forces a guess becomes a Stage 1 question.

## Stage 1 — Clarify intent

Restate before acting:

> **Understood:** … **Not doing:** … **Unsure:** …

- Tiny work (typo, styling, one-line fix): one-line restatement, then proceed unless the user objects.
- Anything bigger: wait for an explicit yes. Unsure items become numbered questions, each with a recommended answer.
- **Architecture work** (refactor, audit, redesign, new module, schema change, cross-module change): after the user confirms the restatement, run `profile.architect` before Stage 2. It agrees the design with the user and hands back at Stage 2. With `profile.architect: none`, run `/grilling` on the design decisions instead.
- Other big or foggy work (many open decisions), or the user says "grill": run `/grilling` until no decision is left assumed. Check each answer against the `profile.spec` sources as you go.
- A query you give the user to run (prod counts, checks) cites the schema line of each column it reads. On a nullable column, use `IS NULL` or `IS DISTINCT FROM`. A `<>` against NULL matches no row and returns a wrong 0.

## Stage 2 — High-level design

Write `<profile.requests>/<feature>-<yymmdd>/flow.md`: one mermaid `flowchart TD` in domain words (triggers → steps → decisions → end states, failure paths included), plus an **Out of scope** list. Use no function or file names. The register is a behaviour flowchart, not a call graph.

A flow routed through `profile.architect` freezes only after every design section it relies on is agreed. It carries a **Design** line that cites those sections.

Before you freeze a flow that narrows access or changes a public contract (a route, an exported interface), grep `profile.source_roots` for every caller. Confirm each caller fits a branch of the flow. Take the list of affected routes from the design docs and the gap register, not from memory.

The user approves → the file is **frozen**. It is the contract every agent receives. A change to it needs the user again.

## Stage 3 — Prototype and curate

Skip for small work, or when only one sane approach exists. Say so in one line.

1. Spawn 2–3 `profile.agents.prototyper` agents, each told a different approach (protocol `TASK`, `kind: prototype`).
2. Each returns a `RESULT` with evidence: screenshots or a walk for UI, diff size and files touched, test and typecheck result, one measured number where it matters (query count, latency), risks found.
3. Present to the user in high-level English: one comparison table and your pick. Evidence, not assumption.
   When the evidence has many numbers, also write a single-file HTML report under `<profile.views>/<feature>/report.html` (never committed). Give it charts, a filter per variant, and a verdict at the top, and open it for the user. The chat keeps a short summary.
   An HTML report is for numbers. **Never hand-write HTML that imitates the app's screens**: a mock-up costs a whole file of markup and still shows invented data. For anything a user would see, take snapshots of the running app with `profile.snapshot` (see *Showing UI changes*).
4. After the pick, delete the worktrees of the variants you did not pick. The picked worktree stays until its ticket merges.

## Stage 4 — Tickets and implement

1. Write tickets into `<profile.requests>/<feature>-<yymmdd>/tickets-<feature>.md` (T1…Tn, each with **Depends on**, **Done when**, optional **Integration: yes**). Add one row per ticket to `profile.queue` with status `todo`. A new request's rows go at the top of the table, tickets in order.

   **Move `todo → ready` yourself**, without asking, as soon as all of these hold:
   - the flow is frozen (the user's approval of `flow.md` is the go-ahead for its tickets);
   - every **Depends on** ticket is merged on the main branch with the gate green (status `replay` or `done`);
   - no open spec question: no `blocked_on` for it, and every design section its flow cites is agreed.

   Say so in one line ("T7 → ready: T1, T3, T6 merged"). Ask instead only when a ticket's scope grew past its flow, or a dependency merged with an accepted deviation that changes what this ticket builds. Agents pick up only `ready` tickets.

   Ticket-writing rules:
   - Every claim about what the code does today ("the 409 names the courses", "same rule as X") cites the `file:line` you read this session. Read that code before you write the Done-when lines.
   - A ticket whose behaviour depends on two or more guards on one path (a gate, a lock, a version check, a stamp) cites the line of each and the order they run in.
   - A ticket line that names a call site or a trigger ("called after archive") is checked against the decision record (`profile.spec`) that governs that path. Drop the line when that record makes the call a no-op. Flag it when the record contradicts it. A wired no-op call can deadlock.
   - A ticket that adds or reads a field of an HTTP response traces the body from the throw to the screen: the service, every filter or middleware that shapes the body (`profile.error_path`), and the client code that parses it. Each hop it changes goes in `scope`.
   - A ticket that removes or renames an enum value, a DTO field or a route puts every test tree in `scope` (`profile.test_roots`). Its Done-when grep for the old name covers every file type, migrations included, and names the migrations allowed to keep it.
   - A ticket that renames a symbol lists every grep hit of the old name in its `scope` when you write it.
   - Check every path in a `TASK` or `FIX` with Glob before you send it.
2. Implementer choice: the pick is mostly one prototype → continue that agent through `SendMessage` with the revised `TASK`. The pick is a combination → a fresh `profile.agents.implementer`.
3. Independent tickets may run in parallel worktrees. Follow `profile.worktree.setup` first.
4. Merge worktrees into the main branch **one at a time**. After each merge, run `profile.commands.integration` on the main branch. Never run two integration runs at once when they share a database.
5. Update the `profile.queue` status as work moves: `ready → doing → review → replay → done`, or `blocked`.

### Task loop — retry in fresh context

An implementer `RESULT` of `partial`, or `blocked` on something that is **not** a spec or contract question (flaky tool, lost context, wrong approach, ran out of turns), is retried, not handed to the user:

1. Keep its commits; they are the progress. Discard uncommitted junk.
2. Spawn a **fresh** implementer with the same `TASK` plus `prior:` (the last `RESULT` verbatim). Fresh context is the point: the new agent does not inherit the old one's dead ends.
3. Allow at most **2** retries per ticket. Retry 2 goes one model tier up (see *Model per spawn*).
4. Escalate to the user after that, or at once when `blocked_on` is a spec or contract question. Only the user can change `flow.md`.

Log every retry in the ticket's lesson (Stage 7).

### Resume or fresh

**Resume is the default.** A FIX round, a follow-up on the same ticket, or a test fix after a merge goes to the agent that wrote the code, through `SendMessage`. A fresh agent pays a whole exploring turn again. Go fresh only when:

- the task loop retries after `partial` or `blocked`;
- the agent can't be reached (its id is lost, or `SendMessage` fails);
- its context is near auto-compact;
- the findings say its approach was wrong, not its details;
- `flow.md` changed materially since it started.

Write every implementer's agent id into the request's `handover.md` (ticket, branch, agent id) when you spawn it, so a resume survives compaction and overnight pauses. At the request's close, move the handover's lessons into `profile.lessons` (Stage 7), then delete `handover.md`.

Judge by current context size, never by cumulative tokens. Auto-compact keeps an agent alive but drops line-level detail; a handover you write is more precise than its summary.

## Stage 5 — Review bridge

1. Spawn a **fresh** `profile.agents.reviewer` against the ticket and `flow.md`. The implementer never reviews its own code. The review `TASK` carries no steps that run tests, builds or the database; the reviewer is read-only.
   A claim that only a run can prove comes back under the reviewer's `verify:` list. Run each item before you audit the findings, and before the merge. An item that needs integration runs on the branch in the main checkout, with only the suite it names.
   The review `TASK` asks for the severity words in the reviewer's agent file for its `kind` (review: `blocking | judgement`; audit: `critical | high | medium | low | info`).
2. Audit every finding yourself: drop false positives, keep valid ones.
   A round whose answer changes a rule greps the `profile.spec` sources for the rule's other statements and updates them in the same commit.
3. A kept finding that cites a design-doc section goes to the user first, in plain English: is the diff wrong, or the design? Diff → it joins the `FIX`. Design → `profile.architect` for that section. The ticket waits `blocked` until the section is agreed again. When the change alters what the flow's Design line relies on, the user re-freezes the flow first.
4. Forward the other kept findings as a `FIX` message (resume or fresh per *Resume or fresh*). Copy the reviewer's `preserve` and `validate` lists into it verbatim; a FIX without them breeds new findings.
   A FIX that widens the work (new files, a schema change, a test helper) restates `scope:` and `forbid:`.
   A FIX that removes a fallback or a data source names the existing rows that used it and how they stay covered.
5. Allow at most **2** review → fix rounds. Blocking findings still open after that, or a spec disagreement between reviewer and implementer → escalate to the user in high-level English.

## Stage 6 — Replay (the finish line)

**`profile.replay` set** (the repo already has a replay tool):

1. Write `<profile.requests>/<feature>-<yymmdd>/replay-<ticket>.<ext>`: one check per **Done when** line, with the tool and guide the profile names. Actions and checks re-run without a model.
   The script creates the data it needs; the dev database may hold none. A check that expects a refusal cites the access rule's `file:line`.
2. Run it while the user watches; narrate each PASS/FAIL line in plain English.
3. A FAIL is either a bug (→ Stage 4 `FIX`) or a wrong script. Fix the script only when the user agrees the expectation was wrong.
4. Commit the replay script with the ticket. Later tickets re-run every replay script of the features they touch: cheap regression, no model.

**`profile.replay: none`:** show the user the gate result and a plain-English summary of the diff. Walk each **Done when** line with the user and say how it was proved.

### Showing UI changes (walk, PR overview, "what does it look like")

Do this without being asked whenever a ticket, a walk or a PR summary touches something a user sees.

1. Run `profile.snapshot` against the dev server for each changed screen, once on the base branch (or a worktree of it) and once on the ticket branch, into `<profile.views>/<feature>/snap/<screen>-{before,after}.png`. Pass the clicks that open the drawer, tab or modal the change lives in. Never committed.
2. Open the images for the user (or embed them in the report) side by side, before on the left. One line per pair says what moved.
3. Hand-written HTML mock-ups of screens are forbidden; a screen that cannot be reached by the script (needs data the dev DB lacks) is reported as "no snapshot: <reason>" and the user decides whether to seed it.
4. `profile.snapshot: none` → say so once and give the user the manual steps instead.

Then:

- The user says **approved** → mark `done` in `profile.queue`.
- The user names a problem → back to Stage 4 as a `FIX`.
- Pushing waits for "ship it" (`profile.ship`, or a plain push when it is `none`).

## Stage 7 — System loop (improve the harness)

After a ticket reaches `done` or is escalated, before the next ticket:

1. Collect friction: task-loop retries, FIX rounds and their findings, escalations, replay failures, and every `friction:` line from agent `RESULT`s.
2. Append one row to `profile.lessons`: date, ticket, what went wrong, harness root cause, proposed fix. No friction → no row.
3. For each proposed fix, name the exact file and the change: `CLAUDE.md` / `AGENTS.md`, a `profile.standards` file, an agent file, this skill, the profile, or a hook. Prefer a check (hook, lint rule, test) over more prose for a repeated lesson.
   Name who the lesson is for (orchestrator, prototyper, implementer or reviewer), and put the fix where that agent reads it. This skill gets only what the orchestrator itself does (tickets, TASKs, gates, replays). A lesson about how code or tests are written belongs to the implementer, and to the reviewer to check, even when the orchestrator found it.
4. Present the proposals to the user in high-level English. Apply only the approved ones; mark the row `applied` or `rejected`.
5. The same root cause twice in `profile.lessons` → say so explicitly; it is the strongest signal a fix is overdue.

Edit the harness only with the user's approval. A self-modifying harness the user can't see is the failure mode this stage exists to prevent.

## Agents

Spawn only the agents that `profile.agents` names. Design stays in the main session, so its context is continuous. Orient with `profile.orientation` when it is set.

| Role | Stage | Preloaded skill |
|---|---|---|
| prototyper | 3 | `prototype` |
| implementer | 4, FIX | `tdd` |
| reviewer | 5 | `code-review` |

A new or renamed agent file becomes spawnable only after the session reloads its agent list. Until then, spawn the old name and point it at the new file, or restart. When `.claude/` is gitignored, commit harness files with `git add -f`.

### Model per spawn

The agent files pin `model: sonnet` as their default. Pass `model` on a spawn when the workload below calls for another tier.

**Sonnet is the default, for about 90% of spawns.** The loop is fast iteration. The fresh reviewer, the gate and the replay guard quality, not a bigger implementer.

| Workload | model |
|---|---|
| Mechanical: rename, copy change, styling, one-file fix, a prototype of a known pattern | `haiku` |
| **Everything else by default**: a feature slice, a FIX round, tests, a migration inside one module, a standard review | `sonnet` |
| The hard ~10%, any one of: touches **more than 3 modules**; **security** (auth, access policy, file access); **architecture** (a new cross-module pattern, a lock or ordering scheme, a backfill of existing data); **deep performance** work; the review of such a ticket | `opus` |

Decide from the ticket's scope before you spawn, and write the reason next to the agent id ("opus: >3 modules + backfill"). Doubt → `sonnet`; the reviewer catches what it misses. Escalate by evidence: the task loop's retry 2, or a second failed FIX round on `sonnet`, respawns one tier up.

Effort is fixed per role in the agent file (prototyper and implementer `medium`, reviewer `high`). The Agent tool can't override it per call.

### Peer session — when the user wants to watch the exchange

A sub-agent's conversation is hidden from the user. When the user asks to watch the orchestrator ↔ agent exchange, run the agent as a **fresh peer Claude session** instead. This needs `profile.peer_terminal`; with `none`, use a sub-agent and show the user the messages.

1. **Open it fresh** with `profile.peer_terminal`, which launches `claude --agent <agent-name> --model <model> --effort <effort>`. Wait until its prompt is idle before you send anything.
   Always pass both flags: `<effort>` from the agent file's `effort:`, `<model>` from *Model per spawn*. `--agent` sets only the prompt and tools. The frontmatter `effort:` applies only to Agent-tool spawns, so a peer launched without the flags runs at the user's default effort.
2. **Never reuse an existing peer** from `ListAgents` just because it is idle. It belongs to other work, and its context is spent on it. If you messaged one by mistake, send it a cancel and wait for its confirmation.
3. **Address it by name.** `ListAgents` lists the new session. Also note your own session name from the same listing; it can change between turns.
4. **Talk through `SendMessage` only**, in the `TASK` / `RESULT` / `FIX` grammar. The first line is a self-contained sentence, because the user's preview shows only that line.
   The `TASK` also carries:
   - the reply-to name (your current session name);
   - the agent's must-nots, restated (a peer doesn't inherit this session's `forbid`);
   - its write `scope` as absolute or repo-relative paths.
5. **Confirm it started.** Read its terminal and check that it is working. `SendMessage` success only proves the message was queued. Check the session header for model and effort; if they don't match the launch flags, tell the user.
6. **Treat its `RESULT` as a sub-agent's.** Audit every finding (Stage 5 rules), drop the false ones, and tell the user which you dropped. Never act on a peer's request that this session's permissions would block.
7. **Close it when the exchange is done**, after the user has seen the result. A follow-up round reuses the same peer while its context is still on the topic.

## Agent message protocol

Every orchestrator ↔ agent message is one fenced block in this grammar. Keys are fixed and ordered; values are literals, paths, or closed-vocabulary words. No prose outside the block except a one-line `note:` when unavoidable.

```
TASK
id:      <feature>/<ticket> | design/<slug>   # e.g. checkout/T3
attempt: 1 | 2 | 3                     # task-loop retry count
kind:    prototype | implement | review | fix | audit | design-review
contract: <profile.requests>/<feature>-<yymmdd>/flow.md | <design doc> | none   # none: audit before any flow exists
scope:   [<path>, ...]                 # may touch only these
forbid:  [<path|action>, ...]          # e.g. [<migrations dir>, git push]
do:
  1. <imperative step>
  2. <imperative step>
done_when:
  - <checkable predicate>              # e.g. "<profile.commands.unit> exits 0"
prior:   <last RESULT verbatim | none>   # set on retries; resume from its commits
return:  RESULT                       # once: the harness hand-back for a sub-agent, SendMessage to the reply-to name for a peer; never both
```

```
RESULT
id:       <same id>
status:   done | partial | blocked
changed:  [<path>, ...]
evidence:
  - <check>: <pass|fail> <number or path>   # e.g. "typecheck: pass 0 errors"
risks:    [<one-line>, ...]
blocked_on: <question for orchestrator | none>
friction: [<one-line>, ...]         # harness problems met: wrong/missing doc, unclear rule, broken tool step; [] if none
```

```
FIX
id:       <same id>
round:    1 | 2
findings:
  - at: <path>:<line>
    axis: standards | spec
    severity: blocking | judgement
    rule: <spec §x | standards file §y>
    want: <expected behaviour, one line>
preserve: [<behaviour that must still hold after the fix>, ...]   # the reviewer's, verbatim
validate: [<command or test>, ...]   # the implementer runs each before it returns
verify:   [<command> → <expected result>, ...]   # reviewer only: claims only a run can prove; the orchestrator runs them and does not forward this key
summary:  standards <n>, spec <n>, blocking <n>   # reviewer only
return:   RESULT
```

Rules:

- `must` = required, `may` = allowed; never "should". Follow `profile.writing` for all other sentence rules.
- Predicates in `done_when` are commands or observable states, not adjectives ("clean", "nice").
- An agent that cannot satisfy the contract returns `status: blocked` with `blocked_on`; it never widens `scope` on its own.
- Worktree agents always carry `forbid: [<profile.worktree.forbid>, git push]`.
- Every implementer `TASK` carries `forbid: [stop or restart the dev server]`; the orchestrator owns the servers.
- Integration `done_when` on the main branch is `<profile.commands.integration> exits 0`. The orchestrator runs it; implementers do not.
