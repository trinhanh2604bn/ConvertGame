---
name: convertgame-maintenance
description: Modify or debug the ConvertGame Python/FastAPI application, web UI, asset pipeline, Studio agent routing or skill installation. Use inside the ConvertGame tool repository; not for implementing gameplay in a generated Unity build project.
---

# Maintain ConvertGame

Read the relevant README section, pyproject.toml and [repo map](references/repo-map.md).
Determine whether the defect belongs to extraction, web UI/API, Studio orchestration or the Unity runner.
Keep generated workspace data separate from maintained source. Real project artifacts may supply evidence;
do not re-extract or reset them as an incidental debugging step.

## Diagnose and change

- Locate the responsible module with rg, then read the narrow call path and existing relevant tests.
  The web client is one inline-script HTML file, not a Node/React app.
- Preserve existing manifest fields, asset identity/origin and endpoint behavior. Source and AI-regenerated
  assets have distinct origins. NodeCanvas output can cost quota to regenerate; preserve it.
- Studio roles are independent of provider: Codex PM is read-only, Codex Dev can edit game code,
  Tester is limited to Tests/. Skills do not enforce sandbox permissions by themselves.
- For routing/CLI failures inspect JSON events and result/error fields, not exit code or display text alone.
  Claude may report quota with exit 0/subtype success. Keep PM and coding sessions separate; preserve
  in-progress files and producer decisions across fallback. Do not reuse reviewer sessions as Dev.
- The orchestrator owns staging, commits, quota retry and pending producer cards. Do not fix a UI symptom
  by clearing studio.json, fabricating test results or silently answering an existing producer decision.
- Technical collaboration uses propose_solution and next-turn handoff, with PM assigning evidence-backed
  repairs to Dev/Tester. Preserve role, task, budget and bounded recovery limits. Do not turn routine
  implementation failures into producer decisions; changes of scope/permissions/cost still need authorization.
- Public tests use synthetic fixtures. Reproduce provider failures with fake process output rather than
  paid live calls unless the user specifically needs a live integration check.
- Load settings through existing mechanisms. Never print .env/token content or include credentials in fixtures.

## Skills and instructions

Maintained Unity skill sources live in convertgame/playbooks/<name>/. Extra trusted packs live in
skills/<name>/. Studio installs them into each generated project's .claude/skills/ and .agents/skills/.
Update sources first, then sync existing relevant projects. Do not edit only a generated copy.
Keep name/description frontmatter portable and references relative to the skill directory.
Do not put Claude-only shell injection or permission grants into shared instructions.

## Verify and report

Use the installed .venv/Scripts/python.exe or uv run; do not install dependencies when already available.
Run focused pytest modules for changed behavior. For inline JavaScript, extract the script to a temporary
file and run node --check; use a real browser check when browser tooling is available and layout changed.
For media endpoints check content type, valid bytes and Range support where relevant.
For skill changes run scripts/validate_skills.py, then installation/role/routing tests as appropriate.
Use an unused workspace/_... directory as pytest basetemp if the system temporary folder is inaccessible.

Report what changed, checks actually executed and any external/native behavior not verified.
Do not claim Unity/gameplay correctness based solely on mocked Python tests.
