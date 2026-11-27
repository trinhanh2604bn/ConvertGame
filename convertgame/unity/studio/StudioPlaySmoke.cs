// ConvertGame Studio: scripted Play Mode run (errors + screenshots + simple interaction).
// Batch: Unity -batchmode -projectPath <p> -executeMethod ConvertGameStudio.StudioPlaySmoke.Run   (no -quit, no -nographics)
//        env CG_SMOKE_OUT (folder), CG_SMOKE_SIZE ("540x960"), CG_SMOKE_SCENARIO (json file), CG_SMOKE_MAX (seconds, 60)
// Live Editor: StudioBridge calls BeginLive(...); the run ends by leaving Play Mode instead of quitting.
// Scenario file: {"steps":[{"op":"wait","seconds":2},{"op":"shot","name":"menu"},{"op":"tap","target":"PlayButton"},
//   {"op":"tap_at","x":0.5,"y":0.4},{"op":"expect","target":"LevelUI"},{"op":"expect_text","target":"Title","text":"LEVEL"}]}
// Screenshots are rendered from the scene cameras into a texture (Screen Space Overlay canvases go through the top camera).
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;

namespace ConvertGameStudio
{
    [Serializable]
    public class SmokeStep
    {
        public string op;
        public float seconds;
        public string target;
        public string name;
        public string text;
        public float x;
        public float y;
    }

    [Serializable]
    public class SmokeScenario
    {
        public SmokeStep[] steps;
    }

    [InitializeOnLoad]
    public static class StudioPlaySmoke
    {
        const string Key = "CG_SMOKE_ACTIVE", StartKey = "CG_SMOKE_START", SceneKey = "CG_SMOKE_SCENE";
        public const string DoneKey = "CG_SMOKE_DONE";
        static readonly object Gate = new object();
        static readonly Dictionary<string, int> Errors = new Dictionary<string, int>();
        static readonly List<string> ErrorOrder = new List<string>();
        static readonly List<string> Shots = new List<string>();
        static readonly List<string> StepRows = new List<string>();
        static SmokeStep[] steps;
        // what the game actually used while running: the studio adds this up to measure ingredient coverage
        static readonly Dictionary<string, HashSet<string>> Seen = new Dictionary<string, HashSet<string>>();
        static double lastSample = -1;
        static System.Collections.IEnumerator running;  // bot coroutine started by a "call" step
        static double runningWaitUntil = -1;
        static int perfFrames0 = -1;
        static double perfT0, worstDelta;
        static long memPeak;
        static double playStart = -1, stepStart = -1;
        static int stepIndex;
        static bool done;

        static StudioPlaySmoke()
        {
            if (SessionState.GetBool(Key, false)) Hook();
        }

        static void Hook()
        {
            Application.logMessageReceivedThreaded -= OnLog;
            Application.logMessageReceivedThreaded += OnLog;
            EditorApplication.update -= Tick;
            EditorApplication.update += Tick;
        }

        static string Cfg(string name, string fallback)
        {
            string v = SessionState.GetString("CG_" + name, "");
            if (v == "") v = Environment.GetEnvironmentVariable("CG_" + name) ?? "";
            return v == "" ? fallback : v;
        }

        static bool Live { get { return SessionState.GetBool("CG_SMOKE_LIVE", false); } }

        public static void Run()
        {
            SessionState.SetBool("CG_SMOKE_LIVE", false);
            Begin();
        }

        public static void BeginLive(string outDir, string size, string scenario)
        {
            SessionState.SetBool("CG_SMOKE_LIVE", true);
            SessionState.SetString("CG_SMOKE_OUT", outDir ?? "");
            SessionState.SetString("CG_SMOKE_SIZE", size ?? "");
            SessionState.SetString("CG_SMOKE_SCENARIO", scenario ?? "");
            Begin();
        }

        static void Begin()
        {
            done = false;
            playStart = -1;
            SessionState.SetBool(DoneKey, false);
            string scene = EditorBuildSettings.scenes.Where(s => s.enabled && File.Exists(s.path)).Select(s => s.path).FirstOrDefault();
            if (scene == null)
                scene = AssetDatabase.FindAssets("t:Scene", new[] { "Assets" }).Select(AssetDatabase.GUIDToAssetPath).FirstOrDefault();
            SessionState.SetBool(Key, true);
            SessionState.SetString(StartKey, DateTime.UtcNow.Ticks.ToString());
            SessionState.SetString(SceneKey, scene ?? "");
            Hook();
            if (scene == null) { Finish(false, "no scene found"); return; }
            if (Live) EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo();
            EditorSceneManager.OpenScene(scene);
            EditorApplication.EnterPlaymode();
        }

        static void OnLog(string condition, string stack, LogType type)
        {
            if (type != LogType.Error && type != LogType.Exception && type != LogType.Assert) return;
            string top = string.Join("\n", (stack ?? "").Split('\n').Where(l => l.Trim().Length > 0).Take(3));
            string key = condition + (top.Length > 0 ? "\n" + top : "");
            lock (Gate)
            {
                if (Errors.ContainsKey(key)) { Errors[key]++; return; }
                if (ErrorOrder.Count >= 40) return;
                Errors[key] = 1;
                ErrorOrder.Add(key);
            }
        }

        static SmokeStep[] LoadSteps()
        {
            string file = Cfg("SMOKE_SCENARIO", "");
            try
            {
                if (file != "" && File.Exists(file))
                {
                    var sc = JsonUtility.FromJson<SmokeScenario>(File.ReadAllText(file));
                    if (sc != null && sc.steps != null && sc.steps.Length > 0) return sc.steps;
                }
            }
            catch (Exception e) { OnLog("[smoke] bad scenario file: " + e.Message, "", LogType.Error); }
            return new[]
            {
                new SmokeStep { op = "wait", seconds = 2 }, new SmokeStep { op = "shot", name = "start" },
                new SmokeStep { op = "wait", seconds = 5 }, new SmokeStep { op = "shot", name = "after" },
            };
        }

        static void Tick()
        {
            if (done) return;
            long startTicks;
            long.TryParse(SessionState.GetString(StartKey, "0"), out startTicks);
            double total = (DateTime.UtcNow.Ticks - startTicks) / 1e7;
            if (!EditorApplication.isPlaying)
            {
                if (total > 150) Finish(false, "could not enter Play Mode within 150 s");
                return;
            }
            double now = EditorApplication.timeSinceStartup;
            if (playStart < 0)
            {
                playStart = now; steps = LoadSteps(); stepIndex = 0; stepStart = now; Seen.Clear();
                running = null; perfFrames0 = Time.frameCount; perfT0 = now; worstDelta = 0; memPeak = 0;
            }
            worstDelta = Math.Max(worstDelta, Time.unscaledDeltaTime);
            try { memPeak = Math.Max(memPeak, UnityEngine.Profiling.Profiler.GetTotalAllocatedMemoryLong()); } catch { }
            if (now - lastSample >= 0.25) { lastSample = now; try { Sample(); } catch { } }
            double max;
            if (!double.TryParse(Cfg("SMOKE_MAX", "60"), NumberStyles.Float, CultureInfo.InvariantCulture, out max)) max = 60;
            if (stepIndex >= steps.Length || now - playStart > max) { Finish(true, now - playStart > max ? "stopped at time limit" : ""); return; }
            var s = steps[stepIndex];
            string op = (s.op ?? "").ToLowerInvariant();
            if (op == "wait")
            {
                if (now - stepStart < Mathf.Clamp(s.seconds, 0f, 30f)) return;
            }
            else if (op == "wait_for")  // wait until an object is active (timeout = seconds, default 10)
            {
                var found = FindObject(s.target);
                float limit = s.seconds > 0 ? Mathf.Min(s.seconds, 30f) : 10f;
                if (found == null && now - stepStart < limit) return;
                AddStep(op, s.target, found != null, found != null ? "active after " + (now - stepStart).ToString("0.0", CultureInfo.InvariantCulture) + " s" : "timeout", now);
            }
            else if (op == "call" && running != null)  // a bot coroutine is still playing
            {
                if (now < runningWaitUntil) return;
                bool more;
                try { more = running.MoveNext(); }
                catch (Exception e) { running = null; AddStep(op, s.target, false, "bot threw " + e.GetType().Name + ": " + e.Message, now); stepIndex++; stepStart = now; return; }
                if (more)
                {
                    var cur = running.Current;
                    runningWaitUntil = cur is float || cur is double || cur is int ? now + Convert.ToDouble(cur) : now;
                    float limit = s.seconds > 0 ? Mathf.Min(s.seconds, 45f) : 30f;
                    if (now - stepStart < limit) return;
                    running = null;
                    AddStep(op, s.target, false, "bot still running after " + limit + " s", now);
                }
                else { running = null; AddStep(op, s.target, true, "bot finished", now); }
            }
            else
            {
                string detail = "";
                bool ok = true;
                try
                {
                    if (op == "shot") { string f = Capture(Shots.Count, s.name); Shots.Add(f); detail = f; }
                    else if (op == "tap") ok = Tap(s.target, out detail);
                    else if (op == "tap_at") ok = TapAt(s.x, s.y, out detail);
                    else if (op == "expect") { var go = FindObject(s.target); ok = go != null; detail = ok ? "active" : "not found or inactive"; }
                    else if (op == "expect_text") ok = ExpectText(s.target, s.text, out detail);
                    else if (op == "expect_gone") { var go = FindObject(s.target); ok = go == null; detail = ok ? "not active" : "still active"; }
                    else if (op == "clear_prefs") { PlayerPrefs.DeleteAll(); PlayerPrefs.Save(); detail = "PlayerPrefs cleared"; }
                    else if (op == "load_scene") { UnityEngine.SceneManagement.SceneManager.LoadScene(s.target); detail = "loading " + s.target; }
                    else if (op == "call")
                    {
                        var r = Call(s.target, s.text, out detail);
                        if (r is System.Collections.IEnumerator) { running = (System.Collections.IEnumerator)r; runningWaitUntil = now; return; }
                        ok = detail.StartsWith("ok");
                    }
                    else { ok = false; detail = "unknown op"; }
                }
                catch (Exception e) { ok = false; detail = e.GetType().Name + ": " + e.Message; }
                StepRows.Add("{\"op\":" + Q(op) + ",\"target\":" + Q(s.target ?? s.name ?? "") + ",\"ok\":" + (ok ? "true" : "false") +
                             ",\"detail\":" + Q(detail) + ",\"t\":" + (now - playStart).ToString("0.0", CultureInfo.InvariantCulture) + "}");
            }
            stepIndex++;
            stepStart = now;
        }

        static void AddStep(string op, string target, bool ok, string detail, double now)
        {
            StepRows.Add("{\"op\":" + Q(op) + ",\"target\":" + Q(target ?? "") + ",\"ok\":" + (ok ? "true" : "false") +
                         ",\"detail\":" + Q(detail) + ",\"t\":" + (now - playStart).ToString("0.0", CultureInfo.InvariantCulture) + "}");
        }

        // "call": run a static method written by the Tester (for example a bot that plays a level to the end).
        // target = "Namespace.Class.Method"; text (optional) is passed when the method takes one string argument.
        // A method returning IEnumerator is advanced once per tick; yield a number to wait that many seconds.
        static object Call(string target, string arg, out string detail)
        {
            int dot = (target ?? "").LastIndexOf('.');
            if (dot <= 0) { detail = "target must be Namespace.Class.Method"; return null; }
            string typeName = target.Substring(0, dot), method = target.Substring(dot + 1);
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = null;
                try { t = asm.GetType(typeName); } catch { }
                if (t == null) continue;
                foreach (var m in t.GetMethods(System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic))
                {
                    if (m.Name != method) continue;
                    var ps = m.GetParameters();
                    object[] args = ps.Length == 0 ? null : ps.Length == 1 && ps[0].ParameterType == typeof(string) ? new object[] { arg } : null;
                    if (ps.Length > 0 && args == null) continue;
                    var r = m.Invoke(null, args);
                    detail = "ok" + (r != null && !(r is System.Collections.IEnumerator) ? ": " + r : "");
                    if (r is bool && !(bool)r) detail = "returned false";
                    return r;
                }
            }
            detail = "method not found: " + target;
            return null;
        }

        static void Add(string kind, string name)
        {
            if (string.IsNullOrEmpty(name)) return;
            HashSet<string> set;
            if (!Seen.TryGetValue(kind, out set)) Seen[kind] = set = new HashSet<string>();
            if (set.Count < 600) set.Add(name.Length > 120 ? name.Substring(0, 120) : name);
        }

        static void Sample()
        {
            foreach (var a in UnityEngine.Object.FindObjectsOfType<AudioSource>())
                if (a.isPlaying && a.clip != null) Add("audio", a.clip.name);
            foreach (var r in UnityEngine.Object.FindObjectsOfType<SpriteRenderer>())
                if (r.enabled && r.sprite != null) Add("sprites", r.sprite.name);
            foreach (var p in UnityEngine.Object.FindObjectsOfType<ParticleSystem>())
                if (p.isPlaying) Add("particles", p.gameObject.name);
            foreach (var an in UnityEngine.Object.FindObjectsOfType<Animator>())
                if (an.isActiveAndEnabled && an.runtimeAnimatorController != null)
                    foreach (var ci in an.GetCurrentAnimatorClipInfo(0)) if (ci.clip != null) Add("animations", ci.clip.name);
            foreach (var mb in UnityEngine.Object.FindObjectsOfType<MonoBehaviour>())
            {
                if (mb == null || !mb.isActiveAndEnabled) continue;
                var t = mb.GetType();
                var sp = t.GetProperty("sprite");  // UI Image
                if (sp != null && typeof(Sprite).IsAssignableFrom(sp.PropertyType))
                {
                    var s = sp.GetValue(mb, null) as Sprite;
                    if (s != null) Add("sprites", s.name);
                }
                var tp = t.GetProperty("text");  // Text / TextMeshPro
                if (tp != null && tp.PropertyType == typeof(string) && t.Name.IndexOf("Text", StringComparison.Ordinal) >= 0)
                {
                    var v = tp.GetValue(mb, null) as string;
                    if (!string.IsNullOrEmpty(v) && v.Trim().Length > 0) Add("texts", v.Trim());
                    var fp = t.GetProperty("font");
                    var f = fp != null ? fp.GetValue(mb, null) as UnityEngine.Object : null;
                    if (f != null) Add("fonts", f.name);
                }
            }
            foreach (var go in UnityEngine.SceneManagement.SceneManager.GetActiveScene().GetRootGameObjects())
                if (go.activeInHierarchy) Add("objects", go.name.Replace("(Clone)", "").Trim());
            for (int i = 0; i < UnityEngine.SceneManagement.SceneManager.sceneCount; i++)
                Add("scenes", UnityEngine.SceneManagement.SceneManager.GetSceneAt(i).name);
            foreach (var c in UnityEngine.Object.FindObjectsOfType<Canvas>())  // screens and popups that were opened
                foreach (var t in c.GetComponentsInChildren<RectTransform>(false))
                {
                    string n = t.name.Replace("(Clone)", "").Trim();
                    if (System.Text.RegularExpressions.Regex.IsMatch(n, "(Popup|Screen|Panel|Menu|Window|Dialog)", System.Text.RegularExpressions.RegexOptions.IgnoreCase))
                        Add("ui", n);
                }
        }

        static string PerfJson()
        {
            double secs = Math.Max(0.001, EditorApplication.timeSinceStartup - perfT0);
            int frames = Math.Max(0, Time.frameCount - perfFrames0);
            return "{\"avg_fps\":" + (frames / secs).ToString("0.0", CultureInfo.InvariantCulture) +
                   ",\"worst_frame_ms\":" + (worstDelta * 1000).ToString("0", CultureInfo.InvariantCulture) +
                   ",\"peak_mem_mb\":" + (memPeak / 1048576.0).ToString("0", CultureInfo.InvariantCulture) +
                   ",\"objects\":" + UnityEngine.Object.FindObjectsOfType<GameObject>().Length + "}";
        }

        static string SeenJson()
        {
            return "{" + string.Join(",", Seen.Select(kv => Q(kv.Key) + ":[" + string.Join(",", kv.Value.Select(Q)) + "]")) + "}";
        }

        // ---------------------------------------------------------------- interaction
        static GameObject FindObject(string target)
        {
            if (string.IsNullOrEmpty(target)) return null;
            var go = GameObject.Find(target);
            if (go != null) return go;
            foreach (var t in UnityEngine.Object.FindObjectsOfType<Transform>())
                if (t.name == target && t.gameObject.activeInHierarchy) return t.gameObject;
            return null;
        }

        static Vector2 ScreenPos(GameObject go)
        {
            var rect = go.transform as RectTransform;
            var canvas = go.GetComponentInParent<Canvas>();
            Camera cam = canvas != null && canvas.renderMode != RenderMode.ScreenSpaceOverlay ? canvas.worldCamera : null;
            if (rect != null && canvas != null) return RectTransformUtility.WorldToScreenPoint(cam, rect.TransformPoint(rect.rect.center));
            var main = Camera.main ?? Camera.allCameras.FirstOrDefault();
            return main != null ? (Vector2)main.WorldToScreenPoint(go.transform.position) : Vector2.zero;
        }

        static bool Click(GameObject go, Vector2 pos, out string detail)
        {
            var ped = new PointerEventData(EventSystem.current) { button = PointerEventData.InputButton.Left, position = pos, pressPosition = pos, clickCount = 1 };
            var down = ExecuteEvents.GetEventHandler<IPointerDownHandler>(go);
            var click = ExecuteEvents.GetEventHandler<IPointerClickHandler>(go);
            if (down == null && click == null)
            {
                go.SendMessage("OnMouseDown", SendMessageOptions.DontRequireReceiver);
                go.SendMessage("OnMouseUp", SendMessageOptions.DontRequireReceiver);
                go.SendMessage("OnMouseUpAsButton", SendMessageOptions.DontRequireReceiver);
                detail = "no pointer handler on '" + go.name + "'; sent OnMouseDown/Up";
                return true;
            }
            if (down != null) ExecuteEvents.Execute(down, ped, ExecuteEvents.pointerDownHandler);
            var up = ExecuteEvents.GetEventHandler<IPointerUpHandler>(go);
            if (up != null) ExecuteEvents.Execute(up, ped, ExecuteEvents.pointerUpHandler);
            if (click != null) ExecuteEvents.Execute(click, ped, ExecuteEvents.pointerClickHandler);
            detail = "clicked '" + (click ?? down).name + "'";
            return true;
        }

        static bool Tap(string target, out string detail)
        {
            var go = FindObject(target);
            if (go == null) { detail = "object not found or inactive"; return false; }
            return Click(go, ScreenPos(go), out detail);
        }

        static bool TapAt(float x, float y, out string detail)
        {
            var pos = new Vector2(Mathf.Clamp01(x) * Screen.width, (1f - Mathf.Clamp01(y)) * Screen.height);
            if (EventSystem.current != null)
            {
                var hits = new List<RaycastResult>();
                EventSystem.current.RaycastAll(new PointerEventData(EventSystem.current) { position = pos }, hits);
                if (hits.Count > 0) return Click(hits[0].gameObject, pos, out detail);
            }
            var cam = Camera.main ?? Camera.allCameras.FirstOrDefault();
            if (cam != null)
            {
                var c2 = Physics2D.OverlapPoint(cam.ScreenToWorldPoint(pos));
                if (c2 != null) return Click(c2.gameObject, pos, out detail);
                RaycastHit hit;
                if (Physics.Raycast(cam.ScreenPointToRay(pos), out hit)) return Click(hit.collider.gameObject, pos, out detail);
            }
            detail = "nothing under the point";
            return false;
        }

        static bool ExpectText(string target, string text, out string detail)
        {
            var go = FindObject(target);
            if (go == null) { detail = "object not found or inactive"; return false; }
            foreach (var c in go.GetComponentsInChildren<Component>())
            {
                if (c == null) continue;
                var prop = c.GetType().GetProperty("text");
                if (prop == null || prop.PropertyType != typeof(string)) continue;
                string v = prop.GetValue(c, null) as string ?? "";
                if (v.IndexOf(text ?? "", StringComparison.OrdinalIgnoreCase) >= 0) { detail = v; return true; }
                detail = "text is '" + v + "'";
                return false;
            }
            detail = "no text component";
            return false;
        }

        // ---------------------------------------------------------------- screenshot
        static bool IsBaseCamera(Camera cam)
        {
            var data = cam.GetComponent("UniversalAdditionalCameraData");  // URP overlay cameras cannot Render() on their own
            if (data == null) return true;
            var prop = data.GetType().GetProperty("renderType");
            return prop == null || Convert.ToInt32(prop.GetValue(data, null)) == 0;
        }

        static string Capture(int index, string label)
        {
            string[] size = Cfg("SMOKE_SIZE", "540x960").Split('x');
            int w = int.Parse(size[0]), h = int.Parse(size[1]);
            var cams = Camera.allCameras.Where(c => c.isActiveAndEnabled && c.targetTexture == null && IsBaseCamera(c))
                .OrderBy(c => c.depth).ToList();
            GameObject temp = null;
            if (cams.Count == 0)
            {
                temp = new GameObject("__cg_smoke_cam");
                var tc = temp.AddComponent<Camera>();
                tc.clearFlags = CameraClearFlags.SolidColor;
                tc.backgroundColor = Color.black;
                tc.orthographic = true;
                cams.Add(tc);
            }
            var top = cams[cams.Count - 1];
            int mask = top.cullingMask;
            var moved = new List<Canvas>();
            foreach (var c in UnityEngine.Object.FindObjectsOfType<Canvas>())
            {
                if (!c.isRootCanvas || !c.isActiveAndEnabled || c.renderMode != RenderMode.ScreenSpaceOverlay) continue;
                c.renderMode = RenderMode.ScreenSpaceCamera;
                c.worldCamera = top;
                c.planeDistance = top.nearClipPlane + 0.05f;
                top.cullingMask |= 1 << c.gameObject.layer;
                moved.Add(c);
            }
            var rt = RenderTexture.GetTemporary(w, h, 24, RenderTextureFormat.ARGB32);
            var prevActive = RenderTexture.active;
            string safe = new string((label ?? "").Where(ch => char.IsLetterOrDigit(ch) || ch == '_' || ch == '-').Take(24).ToArray());
            string file = Path.Combine(OutDir(), "shot_" + index + (safe.Length > 0 ? "_" + safe : "") + ".png");
            try
            {
                Canvas.ForceUpdateCanvases();
                foreach (var cam in cams)
                {
                    cam.targetTexture = rt;
                    cam.Render();
                    cam.targetTexture = null;
                }
                RenderTexture.active = rt;
                var tex = new Texture2D(w, h, TextureFormat.RGB24, false);
                tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
                tex.Apply();
                File.WriteAllBytes(file, tex.EncodeToPNG());
                UnityEngine.Object.DestroyImmediate(tex);
            }
            finally
            {
                RenderTexture.active = prevActive;
                RenderTexture.ReleaseTemporary(rt);
                foreach (var c in moved) { c.renderMode = RenderMode.ScreenSpaceOverlay; c.worldCamera = null; }
                top.cullingMask = mask;
                if (temp != null) UnityEngine.Object.DestroyImmediate(temp);
            }
            return Path.GetFileName(file);
        }

        static string OutDir()
        {
            string dir = Cfg("SMOKE_OUT", "Temp/cg_smoke");
            Directory.CreateDirectory(dir);
            return dir;
        }

        static void Finish(bool entered, string note)
        {
            if (done) return;
            done = true;
            List<string> rows;
            lock (Gate)
                rows = ErrorOrder.Select(k => "{\"message\":" + Q(k) + ",\"count\":" + Errors[k] + "}").ToList();
            double seconds = playStart < 0 ? 0 : EditorApplication.timeSinceStartup - playStart;
            string scene = "";
            try { scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene().name; } catch { }
            File.WriteAllText(Path.Combine(OutDir(), "smoke.json"),
                "{\"entered\":" + (entered ? "true" : "false") + ",\"seconds\":" + seconds.ToString("0.0", CultureInfo.InvariantCulture) +
                ",\"scene\":" + Q(SessionState.GetString(SceneKey, "")) + ",\"end_scene\":" + Q(scene) + ",\"note\":" + Q(note) +
                ",\"perf\":" + PerfJson() + ",\"seen\":" + SeenJson() + ",\"shots\":[" + string.Join(",", Shots.Select(Q)) + "],\"steps\":[" + string.Join(",", StepRows) +
                "],\"errors\":[" + string.Join(",", rows) + "]}");
            SessionState.SetBool(Key, false);
            EditorApplication.update -= Tick;
            Application.logMessageReceivedThreaded -= OnLog;
            if (Live)
            {
                SessionState.SetBool(DoneKey, true);
                if (EditorApplication.isPlaying) EditorApplication.ExitPlaymode();
            }
            else EditorApplication.Exit(0);
        }

        static string Q(string s) { return StudioTestHarness.Q(s); }
    }
}
