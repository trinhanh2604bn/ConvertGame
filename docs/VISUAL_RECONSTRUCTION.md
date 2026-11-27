# Restore the original game's appearance

## Audit findings (2026-11-11)

Kitty Jam's original ref_01 shows Level 4 with a green HUD, target baskets and
five buffer dishes above a wooden board with large coloured multi-cat baskets.
The supplied runtime t8_r3_3 image is a fail/tutorial state with very different
framing and board content. These are different states and cannot be scored as an
equivalent pair. The board and assets nevertheless visibly need investigation.
The source images used here are the original video frame and the runtime PNG,
not the browser modal, its border, title or close button.

The existing pipeline used a 36×64 blurred similarity heuristic and cumulative
best matches. It sometimes selected an alternate state for scoring but passed
the main reference image to review. Optional judgement findings could also
turn a requested revise into approve. Those mechanisms do not certify fidelity.

## Integrated workflow

1. PM assigns screen + ref id + level/state and observable fidelity criteria.
2. Prompt Writer names the visual reconstruction skill and evidence pointers.
3. Dev identifies original assets using paginated contact sheets + manifest ids,
   confirms GUID/prefab/material references, records element boxes and restores
   camera/world-space board before refining Canvas UI. Never use a screenshot as
   a playable board or force world-space assets into a UGUI reconstruction.
4. Tester reproduces the same state using real interactions, settles animations,
   captures named ref_XX shots at reference aspect and additional supported sizes.
5. Studio records the actual matched state path and creates ORIGINAL/CURRENT/DIFF
   evidence without stretching images. A separate current-run JSON avoids
   confusing cumulative best scores with latest evidence.
6. PM reports match/different/unverified plus concrete differences. For visual
   tasks with original references, different or unverified evidence is blocking.
   Numerical similarity alone and unlabelled random screenshots are insufficient.

## Mandatory delivery task

`POST /api/jobs/{id}/studio/visual-reconstruction` queues an idempotent technical
restoration task immediately after the current task, preserving earlier accepted
work and pending producer decisions. It explicitly includes inherited visual
defects in scope and lists every original reference id. PM must confirm match
with named captures for every required id; one matching popup is insufficient.

At the end of the plan, Studio checks this task before emitting done. If absent,
it queues it automatically instead of asking whether visual fidelity is optional.
If skipped or not verified, delivery stays paused. If later tasks changed the
committed project, a new final visual pass is queued: an earlier accepted render
cannot certify a newer commit. Ordinary task budget and bounded recovery remain.

Original criteria and producer decisions remain authoritative. Existing accepted
gameplay is preserved. Added visual work is coordinated through the running
Studio's producer messages; prior task statuses are not rewritten by this patch.

`visual_audit.py` uses existing Pillow only; regional absolute error is a diagnostic,
not perceptual equivalence, not a pixelmatch implementation and not a proof that
the same level/state was captured. PM must verify state and semantic differences.
Contact sheets are generated from manifest paths, without scanning Unity caches.

## Open-source research and integration choices

- [Image-To-UI](https://github.com/XuToWei/Image-To-UI), MIT (license inspected):
  image measurement, hierarchy, asset inventory/contact sheets, explicit states,
  and iterative comparison. Its UGUI export requires UnityAgentBridge and new
  packages. We integrate those workflow principles via an original Studio skill
  and local evidence helpers, rather than replace recovered scenes or install a
  second editor bridge. The board also contains world-space content.
- [UnitySnapshotTesting](https://github.com/m4rtint/UnitySnapshotTesting):
  scene → settled frame → screenshot → baseline comparison. Studio already owns
  its Unity harness, so this sequence is applied there without importing a second
  test runner. No code from this repository was copied.
- [pixelmatch](https://github.com/mapbox/pixelmatch): comparison artifacts and
  same-dimension requirements; useful for deterministic regression baselines.
  Pixel-level differences have limitations for moving gameplay. No JavaScript
  dependency or copied algorithm is added to this Python application.
- [Unity Graphics Tests Framework](https://github.com/Unity-Technologies/com.unity.testframework.graphics):
  reference-image management and render comparisons reinforce the need to bind
  evidence to scene/state and renderer configuration. Its test-runner lifecycle
  differs from Studio's custom harness; no incompatible NUnit/coroutine package
  is imported as a substitute for real Studio Play Mode captures.

The new skill is `convertgame/playbooks/unity-visual-reconstruction/SKILL.md`;
Studio installs it in both provider skill folders. No upstream code is vendored.
