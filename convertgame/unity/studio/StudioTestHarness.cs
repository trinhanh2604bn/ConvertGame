// ConvertGame Studio test harness: runs every static [StudioTest] method and reports JSON.
// Batch: Unity -batchmode -quit -projectPath <p> -executeMethod ConvertGameStudio.StudioTestHarness.RunAll (env CG_TEST_RESULTS)
// Live Editor: StudioBridge calls Collect().
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace ConvertGameStudio
{
    [AttributeUsage(AttributeTargets.Method)]
    public class StudioTestAttribute : Attribute
    {
        public string Task;
        public StudioTestAttribute(string task = "") { Task = task; }
    }

    public static class Expect
    {
        public static void True(bool condition, string what)
        {
            if (!condition) throw new Exception("Expect.True failed: " + what);
        }

        public static void Equal(object expected, object actual, string what)
        {
            if (!Equals(expected, actual) && !(expected is IConvertible && actual is IConvertible && NumEq(expected, actual)))
                throw new Exception("Expect.Equal failed: " + what + " (expected " + expected + ", got " + actual + ")");
        }

        static bool NumEq(object a, object b)
        {
            try { return Math.Abs(Convert.ToDouble(a) - Convert.ToDouble(b)) < 1e-4; } catch { return false; }
        }
    }

    public static class StudioTestHarness
    {
        public static void RunAll()
        {
            int failed;
            string json = Collect(out failed);
            File.WriteAllText(Environment.GetEnvironmentVariable("CG_TEST_RESULTS") ?? "Temp/studio_tests.json", json);
            EditorApplication.Exit(failed == 0 ? 0 : 2);
        }

        public static string Collect(out int failed)
        {
            var rows = new List<string>();
            int pass = 0, fail = 0;
            var logged = new List<string>();
            Application.LogCallback cb = (msg, st, type) =>
            {
                if (type == LogType.Exception || type == LogType.Error || type == LogType.Assert) logged.Add(msg);
            };
            // TypeCache: Unity's own index. Reflecting over every method of every loaded assembly can crash Mono.
            foreach (var m in TypeCache.GetMethodsWithAttribute<StudioTestAttribute>().OrderBy(x => x.DeclaringType.Name + "." + x.Name))
            {
                var t = m.DeclaringType;
                var at = (StudioTestAttribute)Attribute.GetCustomAttribute(m, typeof(StudioTestAttribute));
                if (at == null || !m.IsStatic || m.GetParameters().Length > 0) continue;
                logged.Clear();
                string err = null;
                Application.logMessageReceived += cb;
                try
                {
                    var r = m.Invoke(null, null);
                    if (r is bool && !(bool)r) err = "returned false";
                }
                catch (TargetInvocationException e) { err = (e.InnerException ?? e).ToString(); }
                catch (Exception e) { err = e.ToString(); }
                finally { Application.logMessageReceived -= cb; }
                if (err == null && logged.Count > 0) err = "logged error: " + logged[0];
                if (err == null) pass++; else fail++;
                rows.Add("{\"name\":" + Q(t.Name + "." + m.Name) + ",\"task\":" + Q(at.Task) + ",\"ok\":" +
                         (err == null ? "true" : "false") + ",\"error\":" + Q(err) + "}");
            }
            failed = fail;
            return "{\"passed\":" + pass + ",\"failed\":" + fail + ",\"tests\":[" + string.Join(",", rows) + "]}";
        }

        public static string Q(string s)
        {
            if (s == null) return "null";
            if (s.Length > 1500) s = s.Substring(0, 1500);
            return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "").Replace("\n", "\\n").Replace("\t", " ") + "\"";
        }
    }
}
