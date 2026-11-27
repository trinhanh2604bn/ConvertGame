---
name: game-specialists
description: Specialist knowledge for a ConvertGame Studio task (Unity, UI, gameplay, technical art and VFX, audio, levels, economy, performance, localization, QA, release), with shared Unity scene and test rules. Use when a task touches one of these areas; the Studio names the matching references in the task prompt.
---

# Specialist knowledge for the assigned task

The references are the domain sections of the Claude-Code-Game-Studios agents (MIT, see
references/LICENSE-claude-code-game-studios.txt). Read only the ones the Studio prompt names, or the row of the
table below that matches the task. They give the expert checklist; they do not change your role.

| Task touches | Read |
| --- | --- |
| Unity architecture, C#, memory, prefabs, input | [unity-specialist](references/unity-specialist.md) |
| Screens, popups, canvas, HUD | [unity-ui-specialist](references/unity-ui-specialist.md), [ui-programmer](references/ui-programmer.md) |
| Core loop, rules, state machines | [gameplay-programmer](references/gameplay-programmer.md) |
| VFX, shaders, materials, sprites, juice | [technical-artist](references/technical-artist.md) |
| Sounds, music, haptics | [sound-designer](references/sound-designer.md) |
| Level data, progression, difficulty | [level-designer](references/level-designer.md) |
| Coins, prices, rewards, shop, ads, IAP | [economy-designer](references/economy-designer.md) |
| Frame time, memory, GC, loading | [performance-analyst](references/performance-analyst.md) |
| Texts, languages, fonts | [localization-lead](references/localization-lead.md) |
| Tests, scenarios, bugs, regression | [qa-tester](references/qa-tester.md), [qa-lead](references/qa-lead.md) |
| Release identity, build, store, versioning | [release-manager](references/release-manager.md) |

## Precedence in a recovered-game rebuild

The references describe how to build a new game well. This project is a faithful copy of an existing game:

1. Producer brief and the faithful-clone skill win. Keep the original architecture, class names, singletons,
   serialized values and UI system (UGUI here) even where a reference prefers another pattern.
2. Apply reference advice to new code you write and to defects you fix, not as a reason to refactor working
   original structure.
3. "Ask the user / get approval" steps do not apply: Studio roles, producer cards (`ask_human`) and the PM
   review are the approval path.

## Shared rules adopted from the upstream rules

- Unity scene and asset files (`.unity`, `.prefab`, `.asset`): when a Unity Editor has the project open, do not
  hand-edit their YAML; change them through code, or report the needed Editor step. With no Editor open, keep
  every `fileID` and `guid`, never invent a GUID, never edit or delete a `.meta` file, and confirm the scene
  still loads with `unity_check`.
- Tests: name says scenario and expected result; arrange, act, assert; deterministic, no shared mutable state;
  performance assertions state a threshold. A regression test for a bug must be seen failing on the unfixed
  code before it is trusted.
- Data: JSON stays valid; every number has a documented meaning (feel_checklist.md, rules_spec.md, brief.md).
- Gameplay: frame-rate independent timing (delta time) unless the original deliberately uses fixed steps.

## Reports the PM can ask for

- Playtest report: build, scenario, what was observed per flow, issues with severity S1–S4, screenshots.
- Smoke check: boots, no runtime errors, core loop reachable, main screens open.
- Consistency check: rules, numbers and texts agree across brief, rules_spec, GDD, feel checklist and code.
- Bug: id, severity, system, steps, expected vs actual, evidence; the fix comes with a failing-first regression test.
