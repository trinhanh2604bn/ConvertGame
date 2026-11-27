---
name: unity-runtime-debug
description: Diagnose Unity compile or Play Mode failures, missing references, blank or pink screens, stuck loading and restart errors in Studio builds. Use with logs, scenario results or screenshots; do not hide faults by disabling components.
---

# Diagnose the failing execution path

Start from current errors, stack frames, scenario and screenshots, not the entire project.
Distinguish compile, tests, scenario and visual results. Check ProjectVersion.txt and assembly/package
context before choosing version-specific APIs.

| Symptom | Investigate |
| --- | --- |
| NullReference in Awake/Start | Null reference, serialized wiring, initialization owner, stub returns |
| Missing script/reference | .meta GUID, fileID, class/namespace and assembly compilation; preserve component |
| Invalid enum/cast | Original numeric values, serialized types, caller assumptions |
| Restart/exit exception | Duplicate subscriptions, stale static state, callbacks and destroyed singletons |
| Stuck loading | State transition, callback source and stub SDK/tween dependency |
| Blank view | Loaded scene/prefab, active camera, layers, canvas wiring and scenario target |
| Pink rendering | Render pipeline, packages/shaders and materials; avoid blanket replacements |

Scene-loaded objects have lifecycle guarantees, but arbitrary object Awake order and runtime instantiation
do not provide a global dependency order. Initialize deliberately; moving everything into Start or changing
Script Execution Order is not a general fix.

Do not remove required components, swallow all exceptions, force win flags or mark unavailable SDK
operations successful to obtain a clean smoke run. Use already-approved optional service adapters.
Investigate technical causes before escalating a real scope decision.

## Reproduce and verify

Dev makes the smallest cause-focused change. Tester reports production defects without editing game
code; PM/reviewer requests corrections without writing files.
Call MCP unity_check after a relevant fix. Inspect failed steps and images: tap dispatch success does not
prove the expected action happened. A fallback camera or clean splash does not verify the required level.
Unavailable Unity, skipped checks or timeouts are limitations, not a pass.
Report cause -> changed file -> reproduced outcome -> remaining risk.

[Unity lifecycle reference](https://docs.unity3d.com/2022.3/Documentation/Manual/ExecutionOrder.html)
