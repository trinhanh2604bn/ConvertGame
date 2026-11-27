# Studio tools and handoff

## Actual MCP contract

| Tool | Use |
| --- | --- |
| game_context(topic) | Bounded original-game evidence, topics below |
| read_chat(last_n=20) | Recent producer/team messages, bounded 1..100 |
| post_note(text) | Short progress, not a final completion signal |
| propose_solution(to, problem, evidence, solution, verification) | Technical handoff to claude (Dev), tester, gpt (PM) or all; delivered on next recipient turn |
| ask_human(question, options, why) | Producer decision card; finish the turn afterwards |
| unity_check(playtest=true) | Compile, custom synchronous tests, scenario and screenshots |
| request_asset(name, description, ref, box) | The only way to obtain a missing asset: Studio crops the reference and generates it with NodeCanvas |

Start with game_context("index") when unsure. Narrow topics include class:<Name>, digest:<keyword>,
gdd:<keyword>, kit:<keyword>, level:<name>, assets:<words>. levels returns the level index.
Full gdd/kit/digest/code_map queries intentionally direct you to slices. No evidence means investigate,
not invent a result.

Claude coding has no shell. Codex has its supplied sandbox. Skills guide tools without granting
permissions. Use the connected tool schemas (client prefixes vary); do not require network/browser
access inside a coding invocation that has none.

## Handoff record

- Task/role, assigned scope and acceptance criteria.
- Relevant producer decisions.
- Changed files and uncommitted work; earlier accepted behavior to preserve.
- Skills actually read and evidence for implementation choices.
- Last actual compile/test/scenario outcomes and checks not yet run.
- Next concrete change/check, or a specific blocking fact/producer decision.

Do not assume access to the other provider's conversation. Use local files, task instruction and chat.
Legacy role key claude denotes the Dev slot even when Codex is the provider.
The orchestrator detects quota failures and dispatches fallback in both directions: Codex for Claude
Dev/Tester, read-only Claude for Codex PM/reviewer/Prompt Writer. It periodically retries the preferred provider.
Do not implement an agent-level provider loop or edit studio.json to bypass decisions.

Technical proposals do not create producer decision cards. PM receives proposals from every role;
Dev/Tester receive proposals addressed to their slot or all for the active task. The most recent three
proposals are attached to the next invocation; older discussion remains accessible through read_chat.
Proposal delivery does not start another provider or edit code automatically.
