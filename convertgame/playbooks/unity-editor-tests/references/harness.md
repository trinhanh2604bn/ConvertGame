# Studio harness contract

Verified against ConvertGame's StudioTestHarness.cs, StudioPlaySmoke.cs, unity_run.py and studio_mcp.py.
These are local conventions, not NUnit/Unity Test Framework APIs.

## Editor tests

Place Task<id>Tests.cs inside Assets/Editor/ConvertGameStudio/Tests/. Existing assembly definitions expose
ConvertGameStudio. Do not add packages/asmdefs for an ordinary task.

Discovery uses TypeCache.GetMethodsWithAttribute<StudioTestAttribute>(). Methods must be static with no
parameters. Invocation is synchronous. Exceptions, logged Error/Exception/Assert and returned false fail.
Task/IEnumerator are not awaited/advanced. Prefer void methods with explicit assertions.

~~~csharp
using ConvertGameStudio;
using UnityEditor;
using UnityEngine;

public static class Task1Tests
{
    [StudioTest("1")]
    static void LevelPrefabKeepsRequiredCamera()
    {
        // Example wiring criterion only: use the task's actual prefab and requirement.
        var root = PrefabUtility.LoadPrefabContents("Assets/Resources/prefabs/levels/Level 1.prefab");
        try
        {
            Expect.True(root.GetComponentInChildren<Camera>(true) != null,
                        "assigned level prefab retains its camera");
        }
        finally { PrefabUtility.UnloadPrefabContents(root); }
    }
}
~~~

Do not copy this criterion unless the actual task requires a camera inside the prefab.
Expect.Equal(expected, actual, message) accepts equality or numeric difference below 1e-4.
Use an explicit tolerance when another tolerance is required. Test model transitions separately.

## Play Mode scenarios

Place Task<id>Scenario.json beside the tests. Selection is this task's scenario, else the latest earlier
one. Verify the returned scenario filename; an earlier scenario may not cover the current task.

~~~json
{
  "steps": [
    {"op": "wait", "seconds": 2},
    {"op": "tap", "target": "PlayButton"},
    {"op": "wait", "seconds": 1},
    {"op": "expect", "target": "LevelScreen"},
    {"op": "expect_text", "target": "LevelLabel", "text": "1"},
    {"op": "shot", "name": "level-ready"}
  ]
}
~~~

Use real, unambiguous active object names from prefab/scene data, not assumed example names.

| Operation | Fields and actual behavior |
| --- | --- |
| wait | seconds, clamped 0..30 per step; elapsed Editor time, not an assertion |
| shot | name; capture a frame and return its path |
| tap | target; active name/path; dispatch pointer handlers or OnMouse messages |
| tap_at | x,y in 0..1; top-left origin; UI then 2D/3D physics fallback |
| expect | target; active object found, not model correctness |
| expect_text | target,text; substring search of text properties in child components |

| wait_for | target, seconds (timeout, default 10, max 30); passes when the object becomes active |
| expect_gone | target; passes when the object is not active (popup closed, level cleared) |
| clear_prefs | deletes PlayerPrefs; use as the first step for a deterministic fresh-install run |
| load_scene | target scene name; use to simulate an app restart and check saved progress |
| call | target "Namespace.Class.Method" (static, no args or one string arg from text). Runs a Tester-written helper in Play Mode, e.g. a bot that plays a level to the end. An IEnumerator method is advanced once per tick (yield a number to wait that many seconds); seconds = timeout (default 30, max 45) |

Put bots/helpers in the Tests folder (Editor assembly, can reference game code). A bot must use the game's
real input path or public gameplay methods, never set win flags directly. Swipe and held input are not supported.

The run also reports perf (avg fps, worst frame ms, peak allocated MB, object count; Editor timing, indicative only),
scenes and UI screens/popups (objects named *Popup/*Screen/*Panel/*Menu/*Window/*Dialog) that were active.
End with a meaningful shot; keep waits within the Studio task's roughly 40-second budget (runner default
maximum 60 seconds). Time-limit completion may omit planned assertions: inspect completed steps.
Without a scenario, the runner waits and captures two frames of the first scene.

Tap success means dispatch ran; OnMouse fallback can succeed without a gameplay handler.
Follow interactions with observations and inspect screenshots instead of accepting taps alone.

## Results through MCP

unity_check(playtest=true) compiles, runs discovered Editor tests and attempts the selected scenario,
using a live Editor bridge when available, otherwise batch mode.
Distinguish compile errors, failed tests, runtime errors, failed steps and screenshot paths.
Open relevant images with the current agent's image-reading tool.
If ran=false, tests are absent or Play Mode was skipped, corresponding criteria remain unverified.
