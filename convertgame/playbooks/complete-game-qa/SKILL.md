---
name: complete-game-qa
description: Verify that a rebuilt mobile game is complete and shippable end to end (boot, full level play, win/lose/retry, progression and save, every popup and setting, localization, runtime errors, performance, release identity, playable build). Use for QA tasks and final review in a ConvertGame Studio build.
---

# Make the game complete, not just the current task

A faithful copy is only useful if it can be played from first launch to the last level. Treat every item below
as an acceptance criterion of the final QA task; earlier tasks keep the items they touch working.

## End-to-end flows (Play Mode scenarios + bots)

Write each flow as a Task<id>Scenario.json (see unity-editor-tests/references/harness.md). For levels write a
bot in the Tests folder and run it with `{"op":"call","target":"Ns.Class.Method"}`. The bot must use the real
input path or public gameplay methods (select a container, wait for movement), never set win flags.

| Flow | Must observe |
| --- | --- |
| Fresh install | `clear_prefs` → splash/loading → main screen; starting coins, hearts, level 1 as in brief/rules |
| Play to win | bot solves level 1 → win popup + reward + confetti/sounds → next level opens |
| Lose and retry | bot fills the buffer → FAIL popup (ref screen) → TRY AGAIN restarts cleanly (no duplicated items) |
| Progress saved | after a win, `load_scene` first scene → progress, coins and settings restored |
| Every screen and popup | settings, shop/extender, challenge, tutorial, rate/consent…: open, use, close (`expect_gone`) |
| Settings | sound, music, vibration toggles take effect and persist |
| Localization | every supported language switches all UI texts; no missing terms or overflow |
| Monetization | exactly what brief.md allows: none, simulated adapter, or real SDK; never fake a real purchase |
| Analytics | event names from kit.md fire at the same moments (log adapter if the SDK is a stub) |

## Every level

One Editor test (name `LEVELS_AllLoad`) loads every level prefab and checks required references. A capped bot
or solver checks that early levels are winnable within the move limit. Report levels that cannot be verified.

## Quality gates

- Zero runtime errors and exceptions in every scenario (the studio lists them; repeated errors count once).
- No empty stub left on any path a flow uses. The studio reports restored/remaining stub methods per file;
  embedded open-source libraries (JSON parsers, masking, tweening) are better replaced with the real library
  after producer approval than rewritten by hand.
- Performance from the run report: no sustained drop, no growing memory across restart; Editor numbers are
  indicative, real devices decide.
- Original data intact: serialized values and feel values identical unless brief.md changed them.

## Release identity and build

App name, package id, version, icon, orientation, splash and supported resolutions come from brief.md (release
fields) and kit.md. The studio builds a playable Windows or Android player on request; a build failure is a
defect to fix like a compile error. Android needs the Android Build Support module installed by the producer.

## Report

For each flow: scenario file, observed result, screenshots, remaining gaps. Never mark a flow done from code
reading alone; device-only checks (haptics feel, thermal, store review) are listed as not verified.

## Sources

- [Unity Test Framework command line](https://docs.unity3d.com/Packages/com.unity.test-framework@1.4/manual/reference-command-line.html)
- [Unity BuildPipeline.BuildPlayer](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/BuildPipeline.BuildPlayer.html)
