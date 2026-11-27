// Added by ConvertGame. Runs once inside the Unity Editor after the real packages are imported:
//  - re-points scene/prefab/asset references from removed stub DLLs to the package scripts
//  - re-assigns materials whose shader was a broken exported copy of a package shader
//  - sets the URP asset in Graphics/Quality settings
// Re-run any time: menu ConvertGame > Fix project references. Batch: -executeMethod ConvertGameFixer.RunBatch
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

[InitializeOnLoad]
public static class ConvertGameFixer
{
    const string DataPath = "Assets/ConvertGame/convertgame_fix.json";
    const string ReportPath = "Assets/ConvertGame/fix_report.txt";
    const string DoneFlag = "ProjectSettings/ConvertGameFixed.txt";
    static readonly string[] TextExt = { ".unity", ".prefab", ".asset", ".mat", ".controller", ".anim",
        ".overrideController", ".playable", ".spriteatlas", ".mask", ".physicsMaterial2D", ".lighting" };

    [Serializable] class ScriptRef { public long fileID; public string guid; public string assembly; public string @class; }
    [Serializable] class ShaderRef { public string guid; public string name; }
    [Serializable] class Data { public ScriptRef[] scripts; public ShaderRef[] shaders; }

    static ConvertGameFixer() { EditorApplication.delayCall += AutoRun; }

    static void AutoRun()
    {
        if (File.Exists(DoneFlag) || !File.Exists(DataPath)) return;
        if (EditorApplication.isCompiling || EditorApplication.isUpdating) { EditorApplication.delayCall += AutoRun; return; }
        Run();
    }

    static bool batch, waitingForTmp;

    public static void RunBatch()
    {
        batch = true;
        try
        {
            Run();
            if (!waitingForTmp) { EditorApplication.Exit(0); return; }
            var deadline = EditorApplication.timeSinceStartup + 600;  // TMP import runs after this method returns
            EditorApplication.update += () =>
            {
                if (waitingForTmp && EditorApplication.timeSinceStartup > deadline)
                { Debug.LogError("[ConvertGame] TMP import timed out"); EditorApplication.Exit(1); }
            };
        }
        catch (Exception e) { Debug.LogException(e); EditorApplication.Exit(1); }
    }

    static void OnTmpImported(string packageName)
    {
        AssetDatabase.importPackageCompleted -= OnTmpImported;
        waitingForTmp = false;
        AssetDatabase.Refresh();
        Run();  // second pass: TMP shaders now exist
        if (batch) EditorApplication.Exit(0);
    }

    [MenuItem("ConvertGame/Fix project references")]
    public static void Run()
    {
        var data = JsonUtility.FromJson<Data>(File.ReadAllText(DataPath));
        var log = new StringBuilder();
        var replace = new Dictionary<string, string>();

        // package scripts by full type name, plus by short name when unique (types move between namespaces across versions)
        var scriptGuid = new Dictionary<string, string>();
        var shortName = new Dictionary<string, string>();
        var shortDupes = new HashSet<string>();
        foreach (var g in AssetDatabase.FindAssets("t:MonoScript"))
        {
            var ms = AssetDatabase.LoadAssetAtPath<MonoScript>(AssetDatabase.GUIDToAssetPath(g));
            var t = ms != null ? ms.GetClass() : null;
            if (t == null) continue;
            if (!scriptGuid.ContainsKey(t.FullName)) scriptGuid[t.FullName] = g;
            if (shortName.ContainsKey(t.Name)) shortDupes.Add(t.Name); else shortName[t.Name] = g;
        }
        foreach (var d in shortDupes) shortName.Remove(d);
        int okScripts = 0, missScripts = 0;
        foreach (var s in data.scripts ?? new ScriptRef[0])
        {
            string g = null;
            if (!string.IsNullOrEmpty(s.@class) && !scriptGuid.TryGetValue(s.@class, out g))
                shortName.TryGetValue(s.@class.Substring(s.@class.LastIndexOf('.') + 1), out g);
            if (g != null)
            {
                replace[$"{{fileID: {s.fileID}, guid: {s.guid}, type: 3}}"] = $"{{fileID: 11500000, guid: {g}, type: 3}}";
                okScripts++;
            }
            else { missScripts++; log.AppendLine($"script not found: {s.@class ?? "?"} ({s.assembly}, fileID {s.fileID})"); }
        }

        // TextMeshPro shaders only exist after "TMP Essential Resources" is imported into Assets
        if ((data.shaders ?? new ShaderRef[0]).Any(s => s.name.StartsWith("TextMeshPro/")) && Shader.Find("TextMeshPro/Distance Field") == null)
        {
            foreach (var pkg in new[] { "com.unity.ugui", "com.unity.textmeshpro" })
            {
                var info = UnityEditor.PackageManager.PackageInfo.FindForAssetPath("Packages/" + pkg);
                var path = info != null ? Path.Combine(info.resolvedPath, "Package Resources", "TMP Essential Resources.unitypackage") : null;
                if (path != null && File.Exists(path) && !waitingForTmp)
                {
                    waitingForTmp = true;
                    AssetDatabase.importPackageCompleted += OnTmpImported;  // continue when the import finishes
                    AssetDatabase.ImportPackage(path, false);
                    log.AppendLine("importing TMP Essential Resources from " + pkg + " (shaders are re-mapped after it)");
                    break;
                }
            }
        }

        int okShaders = 0, missShaders = 0;
        foreach (var sh in data.shaders ?? new ShaderRef[0])
        {
            var shader = Shader.Find(sh.name);
            if (shader != null && AssetDatabase.TryGetGUIDAndLocalFileIdentifier(shader, out string g, out long lid))
            {
                int type = AssetDatabase.GetAssetPath(shader).StartsWith("Resources/") ? 0 : 3;
                replace[$"{{fileID: 4800000, guid: {sh.guid}, type: 3}}"] = $"{{fileID: {lid}, guid: {g}, type: {type}}}";
                okShaders++;
            }
            else { missShaders++; log.AppendLine($"shader not found: {sh.name}"); }
        }

        // rewrite YAML assets
        var changed = new List<string>();
        foreach (var path in Directory.GetFiles("Assets", "*", SearchOption.AllDirectories))
        {
            if (!TextExt.Contains(Path.GetExtension(path))) continue;
            var text = File.ReadAllText(path);
            if (!text.StartsWith("%YAML")) continue;
            var orig = text;
            foreach (var kv in replace) if (text.Contains(kv.Key)) text = text.Replace(kv.Key, kv.Value);
            if (!ReferenceEquals(text, orig) && text != orig) { File.WriteAllText(path, text); changed.Add(path.Replace('\\', '/')); }
        }
        AssetDatabase.StartAssetEditing();
        try { foreach (var p in changed) AssetDatabase.ImportAsset(p, ImportAssetOptions.ForceUpdate); }
        finally { AssetDatabase.StopAssetEditing(); }

        // render pipeline asset
        var rp = AssetDatabase.FindAssets("t:RenderPipelineAsset", new[] { "Assets" })
            .Select(g => AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>(AssetDatabase.GUIDToAssetPath(g)))
            .FirstOrDefault(a => a != null);
        if (rp != null)
        {
            GraphicsSettings.defaultRenderPipeline = rp;
            QualitySettings.renderPipeline = rp;
            log.AppendLine($"render pipeline: {AssetDatabase.GetAssetPath(rp)}");
        }

        AssetDatabase.SaveAssets();
        AssetDatabase.Refresh();
        var head = $"ConvertGame fix {DateTime.Now:yyyy-MM-dd HH:mm}\nscripts remapped: {okScripts} (not found {missScripts})\n" +
                   $"shaders remapped: {okShaders} (not found {missShaders})\nfiles changed: {changed.Count}\n\n";
        File.WriteAllText(ReportPath, head + log);
        if (!waitingForTmp) File.WriteAllText(DoneFlag, head);
        Debug.Log("[ConvertGame] " + head.Replace("\n", " | "));
    }
}
#endif
