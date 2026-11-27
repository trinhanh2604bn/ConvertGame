---
name: unity-editor-tests
description: Write or repair behavioral tests and Play Mode scenarios for ConvertGame Studio's custom StudioTest harness. Use for acceptance verification in the Tester role; this is not NUnit or Unity Test Framework.
---

# Verify the assigned criteria

Read the task, producer brief and relevant original evidence before implementation details.
Read [harness contract and examples](references/harness.md) before writing tests/scenarios.
Only Tester creates/edits Assets/Editor/ConvertGameStudio/Tests/. Dev and PM/reviewer report coverage needs
through their workflow. Do not edit Core/harness or game code to make tests pass.

## Choose observations

- Pure rules, capacity, ordering and transitions: static synchronous StudioTest methods.
- Serialized wiring and initial values: inspect real prefabs/components.
- Frames, coroutines, input, visual state and scene lifecycle: supported Play Mode scenario.
- Device haptics/store behavior or unsupported interactions: disclose coverage gaps.

Map in-scope criteria to discriminating checks that fail relevant empty/incorrect stubs.
Existence-only checks cover wiring, not completed gameplay. Use evidence-backed numbers.
Do not turn component counts into rules or solvability claims.

## Keep execution bounded and isolated

The harness invokes tests synchronously by reflection, not through an async/coroutine runner.
Do not return IEnumerator/Task, sleep waiting for frames, or spin coroutines whose time never advances.
Use deterministic logic or the Play Mode scenario.
Initialize required dependencies explicitly; ordinary Edit Mode differs from a running scene.
Clean temporary objects/prefab contents in finally; restore static state/settings you changed.
Avoid source-asset or save-data mutations during setup.

Tests should be short and independent. Keep evidence-backed assertions when production behavior is
wrong; report the defect. Correct a mistaken test with a reason, not by loosening it to hide failure.

## Run and report

Use MCP unity_check after a coherent change. Confirm discovered test names/counts and actual outcomes.
Zero tests is missing coverage. A splash-only scenario does not establish level functionality.
Inspect steps/images; a successful synthetic tap may dispatch no effective gameplay handler.
Report criterion -> test/scenario -> observed result and remaining limitations.

## Claude quota handoff

Confirmed Claude quota/rate-limit errors cause Studio to continue with Codex in the Tester role,
without another producer approval. Preserve unfinished tests/scenarios. Codex reads this skill and
the harness reference, uses its own coding invocation and edits only the Tests directory.
Do not treat a quota message as a completed test report. Failed assertions, missing references or
compile errors alone do not establish provider quota: diagnose them and propose a technical fix.
The orchestrator owns fallback and retries Claude after cooldown; do not start another agent yourself.
If Codex also exhausts quota, pause with the actual reason; do not fake test results or relax assertions.

Windows helper_unknown_error/setup refresh failures happen before commands start. They are environment
failures, not quota, gameplay defects or successful testing. Report the exact tool failure and preserve
unfinished work. Studio must restore the configured sandbox before retrying; do not switch to full access
or use another tool to bypass a failed permission boundary. Confirm skill/harness reads succeed in the
same Tester invocation before writing tests, then verify actual discovered tests and outcomes.
