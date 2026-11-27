---
name: mobile-puzzle-architecture
description: Implement or review board, container, selection, restart, progression and save logic in a recovered mobile puzzle game. Use when connecting gameplay systems; preserve original classes and prefabs rather than imposing a new architecture.
---

# Connect mobile puzzle systems

Use the assigned role/task, existing class layout, serialized references and producer brief.
Do not invent managers, currency rules, target frame rates or providers just because they are common.

## Resolve a player action consistently

Trace input -> validate -> reserve destination -> mutate model -> animate view -> release reservation ->
evaluate completion. Put ownership in an appropriate existing controller.

- Derive valid selection, matching, capacity and ordering from evidence, not class names alone.
- Prevent reentrant input from moving items twice or consuming reserved slots. Preserve original input
  queuing behavior; do not introduce a global animation input lock without evidence.
- Keep item/container/target references consistent. Failed actions must not partially consume capacity,
  currency or queue contents. Evaluate win/lose when the relevant state is settled.
- Separate logical completion from presentation where feasible. Empty tween stubs must not permanently
  block the task; an absent animation is not permission to simulate rewarded ads or purchases as success.
- Preserve original level indices and ordering. Level content should remain data-driven.

## Restart and lifecycle

Reset level-owned collections, reservations, coroutines, views and transient callbacks. Remove subscriptions
at matching lifecycle boundaries. Verify repeated restart and scene re-entry; static state may survive
Play Mode depending on reload settings. Do not reset persistent progression as a shortcut.

For save/economy work only when assigned: inspect existing keys/formats, handle missing/malformed data,
make grants idempotent and use approved initial values. Do not migrate save keys incidentally.

## Mobile constraints

Cache repeated lookups in hot paths and reuse existing pools. Avoid per-frame LINQ/allocations where the
code actually runs per frame; do not rewrite setup code without evidence. Follow the project's renderer,
canvas and platform settings. Profile before changing quality or frame caps. Distinguish unavailable,
simulated and real ads/IAP providers according to the brief.

## Verify

Exercise successful/rejected actions, last item, full destinations, rapid repeated input, restart and
duplicate callbacks where relevant. Object counts alone do not establish solvability. A capped solver
that finds no solution is inconclusive unless it exhausts the defined state space under verified rules.
Report transitions, evidence and criteria checked; keep unrelated systems outside scope.
