---
name: game-feel-juice
description: Match recovered Unity movement, easing, animation, audio, haptics and VFX to measured original data and the producer brief. Use for feedback and timing changes, not inventing mechanics or art direction.
---

# Reproduce measured feedback

Read relevant feel.md, brief parameters and serialized component/clip values.
Map each changed parameter to source -> value/unit -> consuming code/component.
Separate measured facts from estimates. A field named Speed is not necessarily measured in seconds.

## Implement

- Reuse serialized AnimationCurve keys, clips, particles and audio. Keep coordinate space, pivot, scale,
  duration and stagger consistent with actual callers and original data.
- Prefer the original curve. A generic cubic/back/bounce function is an approximation, not a recovered
  curve. Do not substitute a standard overshoot constant for measured overshoot without disclosure.
- Handle zero duration, normalized time, final pose and cancellation. Restart must remove effects and
  delayed callbacks belonging to the old level.
- Select scaled/unscaled time from intended pause behavior. Do not change timing policy globally.
- Synchronize feedback with actual actions; do not prescribe all haptics/sounds on every tap.
  Respect sound/vibration settings and platform support. Missing haptics must not block gameplay.
- Verify tween/feedback dependencies are real before relying on callbacks. Use approved fallback behavior
  for stub libraries and explain fidelity that cannot yet be reproduced.
- Reuse existing audio sources/effect pools when appropriate; do not add a framework just for this task.

## Physics feel (physics.md)

Much of the feel of a physics game is the simulation itself: how things fall, slide, settle and collide.
`Docs/ConvertGame/physics.md` lists every original value from serialized data:
Physics2D gravity and solver settings, the TimeManager fixed timestep, physics materials (friction,
bounciness), and grouped Rigidbody/Collider/Joint/Effector configurations. Examples are body type, mass,
linear/angular drag, gravity scale, constraints, collider radius/size and joint frequency/damping.

- Keep ProjectSettings/Physics2DSettings.asset, TimeManager.asset and the physics materials byte-identical.
  Do not "fix" feel by changing gravity, drag, mass, timestep or iterations.
- Instantiate the original prefabs, which already carry the right Rigidbody2D/Collider2D/material. Never
  re-add these components from code with default values. Do not move physics bodies with Transform
  writes while they are simulated. Use the same body type the original uses (dynamic, kinematic, static).
- Runtime forces and velocities set by code were lost in IL2CPP. The physics-named code fields in
  physics.md are where they lived. Take their values from motion.md or ask with request_ingredient
  (remeasure); never invent them.
- Studio compares every physics value of the build with the original (fidelity "feel"). A changed value is a
  blocking finding.

## Audio feel (audio_feel.md)

- The event → clip table comes from the game's own sound table (for example AudioData.entries,
  SoundManager.soundInfos), with event names taken from the code enums. Play exactly that clip on that event.
  Never swap, merge, trim or re-normalise clips.
- Keep relative levels (`relative_db`), pitch, loop and spatial settings of the original AudioSources. Music
  loops when the original loops. A measured BPM is for checking sync, not for retiming.
- Audio middleware (FMOD/Wwise banks) is not in Unity AudioClips. If audio_feel.md flags it, ask with
  request_ingredient instead of substituting other sounds.

## Motion measured from video (motion.md)

Studio tracks moving objects frame by frame in the original gameplay video. For each recurring motion it
records direction, duration, distance, peak speed, the best DOTween ease and its agreement, overshoot, and
for vertical moves the acceleration in px/s² and in Unity units/s².

- Code-driven motion (tweens, flights to targets, popups) uses the measured duration and ease. Cite the
  pattern row in RESULT `sources_used`. Low agreement (< 50%) or rmse > 0.12 is weak evidence: say so and
  prefer an original curve if one exists.
- Physics-driven motion should match without tuning once physics.md is respected. Use the measured
  acceleration only to check (gravity × gravityScale, terminal speed ≈ g·scale/drag), not to tune values.
- Test feel timing with FEEL_ tests (for example FEEL_CatFlightDuration_0_68s), measuring real seconds in
  Play Mode.

## Verify

Use MCP unity_check and a relevant scenario. Inspect screenshots for layout, pose and final state;
screenshots alone do not prove motion timing, audio or haptics. Use relevant tests/runtime measurements
where available and state device-only checks that remain.
Report changed parameters, sources, implementation locations and actual results.
Investigate missing evidence first; material feel/art changes need producer input, not taste-based tuning.
