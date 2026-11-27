from __future__ import annotations

import json

from convertgame import audit
from convertgame.extractors import ripper_media
from convertgame.manifest import Manifest
from tests.test_ripper_audio import _project


def test_rest_import_and_full_coverage(tmp_path):
    proj = _project(tmp_path)
    a = proj / "Assets"
    (a / "Resources" / "levels" / "prod-1").mkdir(parents=True)
    (a / "Resources" / "levels" / "prod-1" / "level_1.json").write_text('{"blocks": []}', encoding="utf-8")
    (a / "Resources" / "config.json").write_text("{}", encoding="utf-8")
    (a / "Material").mkdir()
    (a / "Material" / "Red.mat").write_text("%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Name: Red\n", encoding="utf-8")
    (a / "MonoBehaviour").mkdir()
    (a / "MonoBehaviour" / "Data.asset").write_text("%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Name: Data\n", encoding="utf-8")
    (a / "Shader").mkdir()
    (a / "Shader" / "Toon.shader").write_text("Shader \"Toon\" {}", encoding="utf-8")
    (a / "Scripts").mkdir()
    (a / "Scripts" / "Game.cs").write_text("class Game {}", encoding="utf-8")  # code is not an asset
    man = Manifest(tmp_path)
    stats = ripper_media.import_media(man, proj, log=lambda *_: None)
    assert stats["material"] == 1 and stats["data"] == 4
    subs = {x.subtype for x in man.assets if x.type == "data"}
    assert {"level", "config", "scriptable", "shader"} <= subs
    mat = next(x for x in man.assets if x.type == "material")
    assert (tmp_path / "output" / mat.meta["thumb"]).exists()
    man.save()
    res = audit.build_audit(tmp_path, log=lambda *_: None)
    assert res["covered"] == res["total"] and res["total"] >= 8
    again = ripper_media.import_media(man, proj, log=lambda *_: None)
    assert again["data"] == 0 and again["material"] == 0


def test_outside_apk_signals(tmp_path):
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "dump.cs").write_text(
        "// Image 0: mscorlib.dll\n"
        "// Namespace: TTPluginsAssetBundles\npublic class AssetBundleManager : MonoBehaviour\n{\n\tprivate AssetBundle b;\n}\n"
        "// Namespace: \npublic class TTPOnDemandsResources\n{\n\tAssetBundle x;\n}\n"
        "// Namespace: Game\npublic class LevelLoader : MonoBehaviour\n{\n\tprivate AsyncOperationHandle h; // Addressables\n}\n",
        encoding="utf-8")
    (tmp_path / "code" / "stringliteral.json").write_text(json.dumps(
        [{"value": "https://cdn.mygame.com/bundles/android/catalog_1.json"}, {"value": "https://www.google.com/x"}]), encoding="utf-8")
    out = audit.outside_apk(tmp_path)
    assert out["signals"]["urls"] == ["https://cdn.mygame.com/bundles/android/catalog_1.json"]
    assert out["signals"]["game_code"] == ["Game.LevelLoader"]  # SDK loaders (TTPlugins…) do not count
    assert any("Addressables" in n for n in out["notes"])
