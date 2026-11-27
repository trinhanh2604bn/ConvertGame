from __future__ import annotations

import json
from pathlib import Path

from convertgame import unity_fix
from convertgame.md4 import md4, unity_script_file_id

DUMP = """\
// Image 0: UnityEngine.UI.dll - 0
// Image 1: Assembly-CSharp.dll - 2

// Namespace: UnityEngine.UI
public class Image : MaskableGraphic // TypeDefIndex: 0
{
}

// Namespace: UnityEngine.UI
public class Button : Selectable // TypeDefIndex: 1
{
}

// Namespace:
public class GameManager : MonoBehaviour // TypeDefIndex: 2
{
}
"""


def test_md4_and_known_unity_file_ids():
    assert md4(b"").hex() == "31d6cfe0d16ae931b73c59d7e0c089c0"
    assert md4(b"abc").hex() == "a448017aaf21d8525fc10ae87aa6729d"
    # well-known values Unity writes for uGUI components
    assert unity_script_file_id("UnityEngine.UI", "Image") == -765806418
    assert unity_script_file_id("UnityEngine.UI", "Button") == 1392445389
    assert unity_script_file_id("UnityEngine.EventSystems", "EventSystem") == -619905303


def _project(tmp: Path) -> Path:
    p = tmp / "proj"
    (p / "Assets" / "Plugins").mkdir(parents=True)
    (p / "Assets" / "Shader").mkdir(parents=True)
    (p / "Packages").mkdir()
    (p / "ProjectSettings").mkdir()
    (p / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.50f1\n")
    (p / "Packages" / "manifest.json").write_text(json.dumps({"dependencies": {"com.unity.modules.ui": "1.0.0"}}))
    ui_guid = "d3e719b59ab71ba3f6b398058c866280"
    (p / "Assets" / "Plugins" / "UnityEngine.UI.dll").write_bytes(b"MZ")
    (p / "Assets" / "Plugins" / "UnityEngine.UI.dll.meta").write_text(f"fileFormatVersion: 2\nguid: {ui_guid}\n")
    (p / "Assets" / "Plugins" / "DOTween.dll").write_bytes(b"MZ")
    (p / "Assets" / "Plugins" / "DOTween.dll.meta").write_text("fileFormatVersion: 2\nguid: " + "1" * 32 + "\n")
    (p / "Assets" / "Shader" / "urp.shader").write_text('Shader "Universal Render Pipeline/Particles/Unlit" {\n}\n')
    (p / "Assets" / "Shader" / "urp.shader.meta").write_text("guid: " + "a" * 32 + "\n")
    (p / "Assets" / "Shader" / "mine.shader").write_text('Shader "UI/Additive" {\n}\n')
    (p / "Assets" / "Shader" / "mine.shader.meta").write_text("guid: " + "b" * 32 + "\n")
    img = unity_script_file_id("UnityEngine.UI", "Image")
    (p / "Assets" / "Main.unity").write_text(
        "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n"
        f"  m_Script: {{fileID: {img}, guid: {ui_guid}, type: 3}}\n")
    return p


def test_fix_project(tmp_path, monkeypatch):
    monkeypatch.setattr(unity_fix, "find_editor", lambda v: None)
    monkeypatch.setattr(unity_fix, "pick_version", lambda pkg, v: "9.9.9")
    p = _project(tmp_path)
    dump = tmp_path / "dump.cs"
    dump.write_text(DUMP, encoding="utf-8")
    r = unity_fix.fix_project(p, dump, log=lambda *_: None)

    # stub package DLL moved out, third-party stub kept
    assert not (p / "Assets" / "Plugins" / "UnityEngine.UI.dll").exists()
    assert (p / "_convertgame_removed" / "Assets" / "Plugins" / "UnityEngine.UI.dll").exists()
    assert (p / "Assets" / "Plugins" / "DOTween.dll").exists() and "DOTween.dll" in r["kept_dlls"]
    # ugui is a core package: version from the LTS table, not the registry
    deps = json.loads((p / "Packages" / "manifest.json").read_text())["dependencies"]
    assert deps["com.unity.ugui"] == "1.0.0" and deps["com.unity.modules.ui"] == "1.0.0"
    # package shader removed, own shader kept
    assert not (p / "Assets" / "Shader" / "urp.shader").exists()
    assert (p / "Assets" / "Shader" / "mine.shader").exists()
    data = json.loads((p / "Assets" / "ConvertGame" / "convertgame_fix.json").read_text())
    assert data["shaders"] == [{"guid": "a" * 32, "name": "Universal Render Pipeline/Particles/Unlit"}]
    assert data["scripts"] == [{"fileID": -765806418, "guid": "d3e719b59ab71ba3f6b398058c866280",
                                "assembly": "UnityEngine.UI", "class": "UnityEngine.UI.Image"}]
    assert (p / "Assets" / "ConvertGame" / "Editor" / "ConvertGameFixer.cs").exists()
    assert (p / "Assets" / "ConvertGame" / "Editor" / "ConvertGame.Editor.asmdef").exists()
    assert (p / "CONVERTGAME_README.md").exists()


def test_textmeshpro_folds_into_ugui_on_unity6(tmp_path, monkeypatch):
    monkeypatch.setattr(unity_fix, "find_editor", lambda v: None)
    monkeypatch.setattr(unity_fix, "pick_version", lambda pkg, v: "2.0.0")
    p = _project(tmp_path)
    (p / "Assets" / "Plugins" / "Unity.TextMeshPro.dll").write_bytes(b"MZ")
    r = unity_fix.fix_project(p, None, unity_version="6000.0.30f1", log=lambda *_: None)
    assert "com.unity.textmeshpro" not in r["packages"] and "com.unity.ugui" in r["packages"]
