---
name: unity-visual-reconstruction
description: Restore Unity game screens from original reference images and recovered assets, with measured layout, asset identity and same-state visual verification. Use for UI, camera, gameplay board, popup, tutorial and visual review tasks.
---

# Restore the original screen

Read the assigned ref_XX image and its state, not just its AI description. Start
with context_pack.md and narrow asset searches. This skill applies to UGUI AND
world-space SpriteRenderer/mesh/camera content. Do not flatten a game board into
UGUI or use a reference screenshot as a playable background.

## Before implementation

1. Identify screen, level, sublevel, popup/tutorial state, viewport dimensions and
   safe area. A failure overlay and normal gameplay are different baselines.
2. Record a compact element table: element, normalized bbox [x,y,w,h], parent,
   layer/order, original prefab/asset path + GUID/fileID, renderer, confidence.
   Use unknown when evidence is missing. Do not guess an asset from its name.
3. Inspect a contact sheet of candidate existing assets, then original prefab and
   material wiring. Include meshes/materials/camera, not only sprites. Reuse exact
   existing references, pivots, atlas regions, 9-slice borders, fonts and curves.
4. Trace camera projection/size/FOV, transform, sorting layers, CanvasScaler and
   anchors. Distinguish wrong camera framing from wrong world geometry. Preserve
   serialized values unless runtime evidence proves a missing initialization.

Keep the table in the Dev handoff/RESULT; agents do not need full asset inventories
in every prompt. If a reusable table is added to the game, use the allowed Assets/
scope; Docs/ConvertGame is maintained by Studio and remains read-only to agents.

## Implement and inspect

- Fix the largest mismatches first: camera/board silhouette → container layout →
  exact cat/basket assets → HUD/popup placement → text/font → lighting/shadows.
- Restore serialized scene/prefab dependencies; never add procedural or self-made art substitutes.
  Do not replace multi-cat baskets with bubbles, empty circles or arbitrary grids.
  Missing art comes only from MCP request_asset (NodeCanvas), never from assets you draw or build.
- Do not regenerate existing artwork to hide wrong wiring. Request new artwork
  only after asset/prefab/material/atlas search proves the source is absent.
- Use the original state and level setup. A Level 1 screenshot cannot prove the
  Level 4 board layout. Preserve gameplay and input while adjusting rendering.
- Test native reference aspect first, then long portrait/safe-area variants.
  Letterboxing, stretching and cropping are defects unless present in the original.

## Measured pins (OpenCV) and version check

- reference.md lists, per ref_XX, the original sprites that OpenCV located on the
  video frame: `sprite @ [x0,y0,x1,y1]` normalised. These are measurements, not
  guesses: place that sprite's RectTransform/Transform so its box lands there.
- Shots are captured at the reference video's aspect (e.g. 441x960 for a
  720x1568 phone). Never judge layout on a 9:16 capture of a taller phone.
- unity_check on a shot named ref_XX prints `UI SO VỚI ref_XX`: per element
  dx/dy in px of a 1080-wide screen, size ratio, missing elements, plus a
  composite `uicmp_*.png` (original | rebuild | diff, green = in place,
  orange = off, red = missing). Fix the listed deltas, re-run, repeat until all
  pinned elements are in place (±12 px, ±12 %).
- A PHIÊN BẢN KHÁC warning is evidence of a possible source mismatch, not permission
  to deliver the APK's different appearance. The producer selected the reference
  appearance and authorized NodeCanvas for missing art: preserve gameplay, map the
  gaps, crop each missing visual component and call request_asset with ref/bbox.
  Keep transparency and separate movable objects; never bake a whole playable
  board into one image. Report failed requests as blockers; do not claim identity
  or ask the producer to choose the already-authorized route again.

## Clean implementation and strict approval

Use a coherent prefab hierarchy and one authoritative layout/configuration path.
Remove superseded visual overrides when replacing them; do not accumulate duplicate
Canvases, magic offsets and emergency patches over a visibly incorrect layout.
Stage repairs from camera/board to containers/HUD and then fine details. Every
stage must retain functional input and the approved gameplay rules.

The original reference controls appearance even when recovered serialized art
belongs to another version. Existing assets may be reused only when they match
the reference component. NodeCanvas output still needs visual inspection after
import/wiring. Approval requires visual_review=match AND no visual_differences;
an asset request, a generated file or compile/test success alone is insufficient.

## Tester and PM gate

Tester drives the real scene to the requested state, waits for settled animation,
and captures a scenario shot named ref_XX. Keep interactions before the shot so
it is reproducible. Add separate shots for gameplay, fail/win and tutorial.
Do not disable overlays merely to fake a matching screenshot.

Studio creates ORIGINAL | CURRENT | ABS DIFF sheets and regional diagnostics.
Inspect them visually. Pixel differences include animation/compression; they are
not semantic pass/fail. Coarse similarity and historical best scores never certify
equivalence. Record same-state confirmation, bbox/scale/asset/font/layer differences,
owner, proposed correction and next verification. UI discrepancies are blocking
producer requirements, not optional taste. If evidence is missing, report unverified
and assign the missing capture; do not claim an identical final game.

The mandatory visual-delivery task owns inherited art/layout mismatches, even if
earlier functional tasks deferred them. Cover every reference_id in that task;
matching only a popup cannot certify the gameplay board. Later implementation
commits require a new final visual pass before Studio can report completion.
