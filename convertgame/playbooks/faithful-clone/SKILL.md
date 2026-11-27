---
name: faithful-clone
description: Rebuild a recovered mobile game so it is identical to the original, using every extracted ingredient (reference screens from the gameplay video, assets, rules, AI analyses, GDD, feel data). Use for every Dev, Tester or PM/reviewer task in a ConvertGame Studio build; it defines what "done" means.
---

# Build an identical copy of the original game

The goal is not a game inspired by the original. It is the same game: same screens, same rules, same numbers,
same timings, same sounds, same assets. Anything that differs from the original is a defect unless the producer
changed it in `Docs/ConvertGame/brief.md`.

## Evidence, in priority order

1. `brief.md`: producer decisions (changed rules, numbers, scope). Overrides everything below.
2. Serialized data in the project (prefabs, scenes, ScriptableObjects): original numbers, curves, wiring.
3. `feel_checklist.md` + `feel.md`: every measured timing, curve, clip, sound event and video feel moment.
4. `reference.md` + `reference/ref_XX.jpg`: screens captured from the original gameplay video.
5. `video_analysis.md`: AI observation of the video (rules seen in play, feel moments with durations, UI flow).
6. `rules_spec.md`: extracted rules with ids R1… and evidence. `gdd.md`, `kit.md`: design, UI texts, SDKs.
7. MCP `game_context`: class:<Name>, level:<name>, digest:<keyword>, assets:<words> for precise slices.

When two sources disagree, use the higher one and say so in the report. Do not fill gaps from genre conventions.

## Follow the ingredients, never invent values

`Docs/ConvertGame/sources.md` lists every prepared source with an id (Asset, Checklist nguyên liệu, Rule & Feel,
Code & GDD, Ảnh → Asset, gameplay video). Every id belongs to a task (`sources:` in the TASK block). Read each
assigned source before coding, implement it as written, and list it in RESULT `sources_used`. An assigned source not
used or used differently is a blocking finding (rule `source:<id>`).

The ingredients were prepared so the build can follow them. Every number, rule, timing, curve, position, size,
colour, text, asset and screen flow in the game must come from one of the sources above. Do not compute, estimate,
tune or "balance" a value yourself, and do not pick a value because it looks right or is common in the genre.

- Copy values exactly (same units, same precision). Derive a value only by a formula that the ingredients state,
  and cite the source (file + field/line, ref_XX, rule id) in the code comment or RESULT.
- A value no ingredient gives is missing evidence, not a design choice: stop on that item, call MCP
  `request_ingredient` (remeasure | rules | screens | video | ask) and continue with other work. Never ship a guess
  as a placeholder.
- PM/reviewer: any value without a cited ingredient is a blocking finding (rule `ingredient-source`), even if the
  game plays fine.

## Use every ingredient

`ingredients.md` lists every sound, sprite, VFX, animation, UI text, font and level. Each must appear in the game
where the original used it. Use the original asset files already in the project; never draw placeholders or
substitute similar assets. The studio measures at runtime which ingredients were played or shown.

## Make each screen identical to its reference

1. Open `reference/ref_XX.jpg` (and `_sN` state images) with Read before building or changing a screen.
2. List every element: position (as fraction of screen), size, colour, text, font, layering, which asset it is.
3. Match element by element. Reuse the original prefab/canvas; fix wiring and code rather than rebuilding UI.
4. Tester names the screenshot step after the reference (`{"op":"shot","name":"ref_02"}`); the studio scores
   similarity. PM lists each visible difference in the review.

## Missing asset

If a reference screen shows something with no matching asset in the project (search `ingredients.md` and
`game_context("assets:<words>")` first), call MCP `request_asset` with the reference id, a normalised box
`[x0, y0, x1, y1]` around the object in that reference image, a name and a short description. The studio crops
the reference, generates a clean asset with NodeCanvas and puts it in `Assets/ConvertGame/Regenerated/`. Continue
with other work; use the asset when it arrives (the chat announces it).

Only these two sources are allowed: extracted original assets and NodeCanvas output. Never create or build an
asset yourself (new image/audio/font files, textures or sprites drawn in code, colour blocks or shapes standing
in for art, Unity built-in sprites, downloaded art). The studio reverts self-made media files.

## Copy the game feel completely

- Every value in `feel_checklist.md` must stay identical in serialized data (the studio compares with the
  original automatically) and must be read by the code that animates. Do not hard-code a different number.
- Use the serialized AnimationCurve / clip, never a hand-written easing in its place.
- Sound events: play the listed clip at the matching gameplay event. Video feel moments give the expected order
  and approximate duration (for example basket lid closes and slides away in about 600 ms).
- Haptics, particles, screen shake, scale punches: as recorded; same frame as the triggering event.

## Tests that prove fidelity (Tester)

- One test per rule id, name starting with the id: `R3_BasketClosesAtSixCats`.
- One test per group of feel values, name starting with `FEEL_`: assert the serialized value and that the code uses it.
- Scenario shots named `ref_XX` for each reference screen the task produces.

## Report

State which evidence was used, which reference elements now match and which still differ, which ingredients
were wired, which feel values were checked, and any asset requested. Never claim identical without evidence.
