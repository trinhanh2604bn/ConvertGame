from __future__ import annotations

from pathlib import Path

from convertgame.digest import _component_fields, compact_row
from convertgame.extractors.il2cpp import is_game_assembly, parse_dump

DUMP = """\
// Image 0: mscorlib.dll - 0
// Image 1: Assembly-CSharp.dll - 2
// Image 2: DOTween.dll - 4

// Namespace: System
public class Object // TypeDefIndex: 0
{
}

// Namespace:
public class HeartManager : MonoBehaviour // TypeDefIndex: 2
{
\t// Fields
\tpublic int totalHeartCount; // 0x18
\tprivate static HeartManager instance; // 0x0
\tpublic const int MAX = 5; // Metadata offset 0x123
\t// Methods
\t// RVA: 0x15EE61C Offset: 0x15EE61C VA: 0x15EE61C
\tprivate void Start() { }
\t// RVA: 0x15EE668 Offset: 0x15EE668 VA: 0x15EE668
\tpublic void AddHeart(int count) { }
}

// Namespace:
public enum ItemColor // TypeDefIndex: 3
{
\t// Fields
\tpublic int value__; // 0x0
\tpublic const ItemColor Red = 1;
}

// Namespace: DG.Tweening
public class Tweener // TypeDefIndex: 4
{
}
"""


def test_parse_dump_assigns_assemblies(tmp_path: Path):
    p = tmp_path / "dump.cs"
    p.write_text(DUMP, encoding="utf-8")
    parsed = parse_dump(p)
    by = {c["name"]: c for c in parsed["classes"]}
    assert by["HeartManager"]["assembly"] == "Assembly-CSharp.dll"
    assert by["Tweener"]["assembly"] == "DOTween.dll"
    assert by["HeartManager"]["bases"] == ["MonoBehaviour"]
    assert [f["name"] for f in by["HeartManager"]["fields"]] == ["totalHeartCount", "instance", "MAX"]
    m = by["HeartManager"]["methods"]
    assert [x["name"] for x in m] == ["Start", "AddHeart"] and m[1]["rva"] == "0x15EE668"
    assert is_game_assembly("Assembly-CSharp.dll") and not is_game_assembly("DOTween.dll")
    assert not is_game_assembly("UnityEngine.CoreModule.dll")


def test_component_fields_flatten_and_skip_refs():
    body = """MonoBehaviour:
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: abc, type: 3}
  skinPrefab: {fileID: 1140, guid: ee98, type: 2}
  ContainerSize: 2
  animCurve:
    serializedVersion: 2
    m_Curve:
    - time: 0
  ContainerItemsInfo:
  - itemColor: 5
    itemCount: 4
  targets:
  - {fileID: 114822859127950464}
  empty: []
"""
    fields = _component_fields(body)
    assert fields == ["ContainerSize=2", "ContainerItemsInfo[itemColor=5 itemCount=4]"]


def test_compact_row_histogram():
    comps = [("ItemContainerSetup", ["ContainerItemsInfo[itemColor=5 itemCount=4]"]),
             ("ItemContainerSetup", ["ContainerItemsInfo[itemColor=5 itemCount=2]"]),
             ("EmptyArea", [])]
    row = compact_row(comps)
    assert row.startswith("ItemContainerSetup×2 {itemColor=5:2")
    assert "EmptyArea×1" in row
