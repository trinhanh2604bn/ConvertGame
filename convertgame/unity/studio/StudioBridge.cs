// ConvertGame Studio: bridge to an OPEN Unity Editor (file based, no network).
// While the Editor has this project open, the studio drops Temp/cg_bridge/request.json:
//   {"id":"abc","smoke":true,"out":"<folder>","size":"540x960","scenario":"<file or empty>"}
// The bridge refreshes assets, waits for compilation, runs [StudioTest] tests, optionally runs the Play Mode
// scenario (StudioPlaySmoke), then writes Temp/cg_bridge/response_<id>.json. Temp/cg_bridge/alive is a heartbeat.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Compilation;
using UnityEngine;

namespace ConvertGameStudio
{
    [Serializable]
    public class BridgeRequest
    {
        public string id;
        public bool smoke;
        public string @out;
        public string size;
        public string scenario;
    }

    [InitializeOnLoad]
    public static class StudioBridge
    {
        const string Dir = "Temp/cg_bridge";
        static readonly List<string> CompileErrors = new List<string>();
        static double lastPoll, lastBeat;

        static StudioBridge()
        {
            if (Application.isBatchMode) return;
            CompilationPipeline.compilationStarted += o => CompileErrors.Clear();
            CompilationPipeline.assemblyCompilationFinished += (asm, messages) =>
            {
                foreach (var m in messages)
                    if (m.type == CompilerMessageType.Error && !CompileErrors.Contains(m.message)) CompileErrors.Add(m.message);
            };
            EditorApplication.update += Tick;
        }

        static string State
        {
            get { return SessionState.GetString("CG_BR_STATE", "idle"); }
            set { SessionState.SetString("CG_BR_STATE", value); }
        }

        static void Tick()
        {
            double now = EditorApplication.timeSinceStartup;
            if (now - lastPoll < 0.4) return;
            lastPoll = now;
            try
            {
                Directory.CreateDirectory(Dir);
                if (now - lastBeat > 2)
                {
                    lastBeat = now;
                    File.WriteAllText(Dir + "/alive", DateTime.UtcNow.Ticks + "\n" + Application.unityVersion + "\n" + State);
                }
                Step();
            }
            catch (Exception e)
            {
                Debug.LogWarning("[ConvertGame bridge] " + e.Message);
                if (State != "idle") { Respond(false, "bridge error: " + e.Message); }
            }
        }

        static void Step()
        {
            switch (State)
            {
                case "idle":
                    string req = Dir + "/request.json";
                    if (!File.Exists(req)) return;
                    var r = JsonUtility.FromJson<BridgeRequest>(File.ReadAllText(req));
                    File.Delete(req);
                    if (r == null || string.IsNullOrEmpty(r.id)) return;
                    SessionState.SetString("CG_BR_ID", r.id);
                    SessionState.SetBool("CG_BR_SMOKE", r.smoke);
                    SessionState.SetString("CG_BR_OUT", r.@out ?? "");
                    SessionState.SetString("CG_BR_SIZE", r.size ?? "");
                    SessionState.SetString("CG_BR_SCENARIO", r.scenario ?? "");
                    if (EditorApplication.isPlaying) EditorApplication.ExitPlaymode();
                    State = "refresh";
                    break;
                case "refresh":
                    if (EditorApplication.isPlayingOrWillChangePlaymode) return;
                    AssetDatabase.Refresh();
                    SessionState.SetString("CG_BR_T", DateTime.UtcNow.Ticks.ToString());
                    State = "compiling";
                    break;
                case "compiling":
                    if (EditorApplication.isCompiling || EditorApplication.isUpdating) return;
                    long t;
                    long.TryParse(SessionState.GetString("CG_BR_T", "0"), out t);
                    if ((DateTime.UtcNow.Ticks - t) / 1e7 < 2.5) return;
                    if (EditorUtility.scriptCompilationFailed) { Respond(false, ""); return; }
                    int failed;
                    File.WriteAllText(Dir + "/tests.json", StudioTestHarness.Collect(out failed));
                    if (SessionState.GetBool("CG_BR_SMOKE", false))
                    {
                        State = "smoke";
                        StudioPlaySmoke.BeginLive(SessionState.GetString("CG_BR_OUT", ""), SessionState.GetString("CG_BR_SIZE", ""),
                            SessionState.GetString("CG_BR_SCENARIO", ""));
                    }
                    else Respond(true, "");
                    break;
                case "smoke":
                    if (SessionState.GetBool(StudioPlaySmoke.DoneKey, false) && !EditorApplication.isPlayingOrWillChangePlaymode)
                        Respond(true, "");
                    break;
                default:
                    State = "idle";
                    break;
            }
        }

        static string ReadOrNull(string file)
        {
            try { return File.Exists(file) ? File.ReadAllText(file) : "null"; } catch { return "null"; }
        }

        static void Respond(bool compileOk, string note)
        {
            string id = SessionState.GetString("CG_BR_ID", "x");
            string smoke = "null";
            if (compileOk && SessionState.GetBool("CG_BR_SMOKE", false))
                smoke = ReadOrNull(Path.Combine(SessionState.GetString("CG_BR_OUT", "Temp/cg_smoke"), "smoke.json"));
            string json = "{\"id\":" + StudioTestHarness.Q(id) + ",\"compile_ok\":" + (compileOk ? "true" : "false") +
                          ",\"note\":" + StudioTestHarness.Q(note) +
                          ",\"errors\":[" + string.Join(",", CompileErrors.Take(60).Select(StudioTestHarness.Q)) + "]" +
                          ",\"tests\":" + (compileOk ? ReadOrNull(Dir + "/tests.json") : "null") + ",\"smoke\":" + smoke + "}";
            State = "idle";
            File.WriteAllText(Dir + "/response_" + id + ".tmp", json);
            string final = Dir + "/response_" + id + ".json";
            if (File.Exists(final)) File.Delete(final);
            File.Move(Dir + "/response_" + id + ".tmp", final);
        }
    }
}
