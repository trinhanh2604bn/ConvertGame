---
name: unity-il2cpp-restore
description: Rebuild missing Unity game logic in AssetRipper/Il2CppDumper projects while preserving serialized prefab and scene references. Use for recovered C# stubs and their dependencies, not APK extraction or ConvertGame server changes.
---

# Restore recovered Unity logic

Apply the current Studio role: Dev implements; PM/reviewer reads; Tester writes tests only.
This skill does not change roles or tool permissions.

## Establish the evidence

Read Docs/ConvertGame/context_pack.md, the assigned task and producer decisions first.
The approved brief.md governs intended behavior; serialized data records original configuration.
Inspect relevant rule/GDD passages and their confidence before treating suggestions as requirements.
Use MCP game_context with class:<Name>, level:<name>, digest:<keyword> or assets:<words> for narrow queries.
Full digest/code map files may deliberately be absent from Docs.

Recovered signatures, names and RVA values locate code; they do not prove original behavior.
An empty body or missing callback is a hypothesis to investigate through callers and serialized data.
Do not claim to recover original method bodies. Label implementation inferences.

## Preserve the serialized contract

- Keep script identity, namespace, class names, .meta GUIDs and existing serialized field names/types.
  Preserve enum numeric values and array/index meaning; do not regenerate metadata to fix references.
- Find the component's .meta GUID in relevant prefab/scene YAML. Inspect its enclosing component,
  fileID links and object values. Preserve UnityEvent m_MethodName, animation event targets and
  methods referenced by Invoke/SendMessage.
- Add private runtime fields/helpers as needed; avoid incidental renaming, migrations or architecture rewrites.
- Dev does not edit Assets/Editor/ConvertGameStudio/; Tester has the narrower Tests scope.

## Implement the assigned path

1. Trace entry point -> dependencies -> state change -> callback/UI. Read only classes on that path.
2. Identify the smallest dependency stubs blocking this task; implement bottom up.
3. Initialize owned state explicitly. Do not assume arbitrary cross-object Awake ordering or call Awake twice.
4. Complete coroutine/callback paths, including cancellation, restart and teardown. Prevent duplicate
   subscriptions, repeated rewards and callbacks acting on a destroyed level.
5. Inspect kit.md/plugin evidence before relying on DOTween/Odin/SDK calls. Compiling stub DLLs may do nothing.
   Use approved adapters/fallbacks; do not silently simulate purchases or rewards as successful.
6. Run MCP unity_check after a coherent change. Inspect compile, meaningful tests, scenario and screenshots
   separately. Missing Unity or zero tests is not a successful gameplay check.

Investigate technical uncertainty through docs/callers before escalating. Ask producer when a materially
different game rule or scope decision is actually required. Report files, evidence, remaining stubs and checks.

## Sources

- [Unity serialization](https://docs.unity3d.com/2022.3/Documentation/Manual/script-Serialization.html)
- [Asset metadata](https://docs.unity3d.com/2022.3/Documentation/Manual/AssetMetadata.html)

Use ProjectSettings/ProjectVersion.txt for version-specific APIs; these links are the 2022.3 baseline.
