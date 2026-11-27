"""API + GamePack tests using the synthetic APK from test_pipeline."""

from __future__ import annotations

import io
import time
import zipfile

from fastapi.testclient import TestClient

from convertgame.pipeline import run
from convertgame.server import create_app
from tests.test_pipeline import make_apk


def _client_with_job(tmp_path):
    root = tmp_path / "ws"
    run(make_apk(tmp_path / "game.apk"), root / "demo", use_assetripper=False, log=lambda *_: None)
    return TestClient(create_app(root))


def test_jobs_assets_and_files(tmp_path):
    c = _client_with_job(tmp_path)
    jobs = c.get("/api/jobs").json()
    assert [j["id"] for j in jobs] == ["demo"] and jobs[0]["state"] == "done"
    detail = c.get("/api/jobs/demo").json()
    assert detail["fingerprint"]["engine"] == "unity"
    assets = c.get("/api/jobs/demo/assets").json()
    cats = {a["category"] for a in assets}
    assert {"music", "voice", "sfx", "textures", "animations"} <= cats
    img = next(a for a in assets if a["ext"] == ".png")
    r = c.get(f"/api/jobs/demo/file/{img['id']}?download=true")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert "attachment" in r.headers["content-disposition"]


def test_gamepack_ogg_default(tmp_path):
    from convertgame.audio import ffmpeg_exe
    c = _client_with_job(tmp_path)
    names = zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/demo/pack").content)).namelist()
    if ffmpeg_exe():
        assert "GamePack/Audio/Music/bgm_main.ogg" in names
    else:
        assert "GamePack/Audio/Music/bgm_main.wav" in names


def test_relabel_audio(tmp_path):
    c = _client_with_job(tmp_path)
    hit = next(a for a in c.get("/api/jobs/demo/assets").json() if a["name"] == "hit.wav")
    r = c.post(f"/api/jobs/demo/assets/{hit['id']}/label", json={"label": "ui"})
    assert r.json()["category"] == "ui_audio"
    again = next(a for a in c.get("/api/jobs/demo/assets").json() if a["id"] == hit["id"])
    assert again["category"] == "ui_audio" and again["label_by"] == "user"
    names = zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/demo/pack?audio=wav").content)).namelist()
    assert "GamePack/Audio/UI/hit.wav" in names  # cache was invalidated by the relabel
    assert c.post(f"/api/jobs/demo/assets/{hit['id']}/label", json={"label": "nope"}).status_code == 400
    assert c.post("/api/jobs/demo/ai/label-audio", json={}).status_code in (200, 400)  # 400 without key


def test_gamepack_layout(tmp_path):
    c = _client_with_job(tmp_path)
    r = c.get("/api/jobs/demo/pack?audio=wav")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "GamePack/Audio/Music/bgm_main.wav" in names
    assert "GamePack/Audio/Voice/vo_hero_01.wav" in names
    assert "GamePack/Audio/SFX/hit.wav" in names
    assert "GamePack/Textures/icon.png" in names
    assert "GamePack/Animations/spine/hero.skel" in names
    assert "GamePack/assets.csv" in names and "GamePack/README.txt" in names

    only_music = zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/demo/pack?categories=music&audio=wav").content)).namelist()
    assert [n for n in only_music if n.endswith(".wav")] == ["GamePack/Audio/Music/bgm_main.wav"]

    ids = [a["id"] for a in c.get("/api/jobs/demo/assets").json() if a["category"] == "sfx"]
    sel = zipfile.ZipFile(io.BytesIO(c.post("/api/jobs/demo/zip", json={"ids": ids, "audio": "wav"}).content)).namelist()
    assert "GamePack/Audio/SFX/hit.wav" in sel


def test_guards(tmp_path):
    c = _client_with_job(tmp_path)
    assert c.get("/api/jobs/..%2F..%2Fetc").status_code in (400, 404)
    assert c.get("/api/jobs/demo/file/doesnotexist").status_code == 404
    assert c.post("/api/jobs/from-path", json={"path": str(tmp_path / "nope.apk")}).status_code == 400


def test_all_ingredients_download_is_fresh_and_excludes_account_state(tmp_path):
    c = _client_with_job(tmp_path)
    ws = tmp_path / "ws" / "demo"
    fixtures = {
        "gdd.md": "Design", "rules_spec.json": '{"rule": 1}',
        "feel.md": "Feel", "brief.md": "Producer decisions",
        "research/ui.md": "Research", "videos/ref_01.jpg": "Reference",
        "build/project/Assets/Scripts/Game.cs": "Current game code",
        "build/project/.agents/skills/game/SKILL.md": "Game skill",
        "build/project/Library/cache": "Cache",
        "build/project/.git/config": "Git config",
        "build/project/.env": "Secret",
        "nodecanvas.json": "OAuth state", "build/studio.json": "Agent state",
    }
    for name, content in fixtures.items():
        path = ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    response = c.get("/api/jobs/demo/ingredients-pack")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "demo_Ingredients.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        for name in fixtures:
            if name.startswith("build/project/Library/") or name.startswith("build/project/.git/") or name in {
                    "build/project/.env", "nodecanvas.json", "build/studio.json"}:
                assert "Ingredients/" + name not in names
            else:
                assert archive.read("Ingredients/" + name).decode() == fixtures[name]
        assert "Ingredients/manifest.json" in names
        assert any(n.startswith("Ingredients/output/") for n in names)
    (ws / "feel.md").write_text("Updated feel", encoding="utf-8")
    with zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/demo/ingredients-pack").content)) as archive:
        assert archive.read("Ingredients/feel.md") == b"Updated feel"
    assert not list((ws / "_downloads").glob("ingredients_*.zip"))


def test_new_job_from_path(tmp_path):
    root = tmp_path / "ws"
    c = TestClient(create_app(root))
    apk = make_apk(tmp_path / "Cute Game.apk")
    job = c.post("/api/jobs/from-path", json={"path": str(apk)}).json()
    assert job["id"].startswith("cute-game-")
    for _ in range(100):
        state = c.get(f"/api/jobs/{job['id']}").json()["state"]
        if state != "running":
            break
        time.sleep(0.1)
    assert state == "done"
