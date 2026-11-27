// ConvertGame Studio: build a playable player (Windows .exe or Android .apk) in batch mode.
// Unity -batchmode -quit -projectPath <p> -executeMethod ConvertGameStudio.StudioBuild.Run
// env: CG_BUILD_TARGET (android | windows), CG_BUILD_OUT (file path), CG_BUILD_RESULT (json path),
//      CG_BUILD_NAME, CG_BUILD_ID (package), CG_BUILD_VERSION (optional overrides from the producer brief)
using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

namespace ConvertGameStudio
{
    public static class StudioBuild
    {
        public static void Run()
        {
            string target = (Environment.GetEnvironmentVariable("CG_BUILD_TARGET") ?? "windows").ToLowerInvariant();
            string outPath = Environment.GetEnvironmentVariable("CG_BUILD_OUT") ?? "Builds/game";
            string result = Environment.GetEnvironmentVariable("CG_BUILD_RESULT") ?? "Temp/cg_build.json";
            string json;
            try
            {
                string name = Environment.GetEnvironmentVariable("CG_BUILD_NAME");
                string id = Environment.GetEnvironmentVariable("CG_BUILD_ID");
                string version = Environment.GetEnvironmentVariable("CG_BUILD_VERSION");
                if (!string.IsNullOrEmpty(name)) PlayerSettings.productName = name;
                if (!string.IsNullOrEmpty(version)) PlayerSettings.bundleVersion = version;
                var bt = target == "android" ? BuildTarget.Android : BuildTarget.StandaloneWindows64;
                var group = target == "android" ? BuildTargetGroup.Android : BuildTargetGroup.Standalone;
                if (!string.IsNullOrEmpty(id)) PlayerSettings.SetApplicationIdentifier(group, id);
                if (target == "android")
                {
                    EditorUserBuildSettings.buildAppBundle = false;
                    PlayerSettings.Android.targetArchitectures = AndroidArchitecture.ARM64;
                }
                string[] scenes = EditorBuildSettings.scenes.Where(s => s.enabled && File.Exists(s.path)).Select(s => s.path).ToArray();
                if (scenes.Length == 0)
                    scenes = AssetDatabase.FindAssets("t:Scene", new[] { "Assets/Scenes" }).Select(AssetDatabase.GUIDToAssetPath).ToArray();
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outPath)));
                var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
                {
                    scenes = scenes, locationPathName = outPath, target = bt, targetGroup = group, options = BuildOptions.None
                });
                var sum = report.summary;
                var errors = report.steps.SelectMany(s => s.messages).Where(m => m.type == LogType.Error || m.type == LogType.Exception)
                    .Select(m => m.content).Distinct().Take(30).ToArray();
                json = "{\"ok\":" + (sum.result == BuildResult.Succeeded ? "true" : "false") + ",\"result\":" + StudioTestHarness.Q(sum.result.ToString()) +
                       ",\"target\":" + StudioTestHarness.Q(target) + ",\"path\":" + StudioTestHarness.Q(outPath) +
                       ",\"size_mb\":" + (sum.totalSize / 1048576.0).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) +
                       ",\"seconds\":" + ((int)sum.totalTime.TotalSeconds) + ",\"scenes\":" + scenes.Length +
                       ",\"product\":" + StudioTestHarness.Q(PlayerSettings.productName) +
                       ",\"id\":" + StudioTestHarness.Q(PlayerSettings.GetApplicationIdentifier(group)) +
                       ",\"version\":" + StudioTestHarness.Q(PlayerSettings.bundleVersion) +
                       ",\"errors\":[" + string.Join(",", errors.Select(StudioTestHarness.Q)) + "]}";
            }
            catch (Exception e)
            {
                json = "{\"ok\":false,\"result\":\"Exception\",\"errors\":[" + StudioTestHarness.Q(e.ToString()) + "]}";
            }
            File.WriteAllText(result, json);
            EditorApplication.Exit(json.StartsWith("{\"ok\":true") ? 0 : 1);
        }
    }
}
