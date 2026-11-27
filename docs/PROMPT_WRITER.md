# Studio Prompt Writer

Flow: approved PM plan → Prompt Writer → Dev → Tester → Unity → PM review.
Prompt Writer replaces the existing task-instruction model call, so this adds no
extra model call per task. Existing in-progress prompts are preserved; the role
is used when the next task needs its first prompt. Review/recovery remain with PM.

The maintained skill is `convertgame/playbooks/studio-prompt-writer/SKILL.md`,
installed in both provider skill folders. Studio supplies its body directly to a
fresh read-only Codex invocation. PM session IDs and usage remain separate.
The writer receives the approved task, recent lessons and producer decisions,
without PM_ROLE, full chat, code maps or inherited reviewer history. Its own
ConvertGame MCP server is disabled to avoid unnecessary tool schemas. It is
instructed to transform supplied data without tool calls.

Studio attaches the original goal and every original acceptance condition
outside the generated instructions. The writer cannot compress those away.
The generated prose is not duplicated into the TASK block's numbered steps.
The 150–300 word target is soft; no hard truncation may remove requirements.
UI reports Prompt Writer separately, including CLI-reported token usage.
This is a design to reduce context; actual savings depend on task/model and
must be measured from real usage, not claimed as a fixed percentage.

Research (2026-11-11):

- [Anthropic context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents):
  curate small, relevant context and retrieve details only when needed.
- [Anthropic prompt engineering tutorial](https://github.com/anthropics/prompt-eng-interactive-tutorial):
  explicit roles, clear instructions, separating data, and avoiding hallucinations.
  The tutorial uses an older model; this integration adopts general principles,
  not its historic model recommendations or a large copied prompt library.

The repository-specific skill is original, concise guidance adapted to Studio's
TASK/RESULT protocol, evidence sources and role boundaries; no third-party pack
is executed or installed.
