from __future__ import annotations

import re

from PIL import Image

from convertgame.manifest import Asset, Manifest
from convertgame.pack import pack_path, unity_sprite_meta
from convertgame.postprocess import sprite_sequences


def test_unity_sprite_meta_keeps_pivot_border_ppu():
    text = unity_sprite_meta("Sprites/btn.png", {"pivot": [0.5, 0], "border": [10, 4, 10, 6], "ppu": 200})
    assert re.search(r"^guid: [0-9a-f]{32}$", text, re.M)
    assert "spriteMode: 1" in text and "textureType: 8" in text
    assert "spritePivot: {x: 0.5, y: 0}" in text
    assert "spriteBorder: {x: 10, y: 4, z: 10, w: 6}" in text
    assert "spritePixelsToUnits: 200" in text
    assert unity_sprite_meta("a", {}) != unity_sprite_meta("b", {})  # stable, unique guids


def test_sprites_grouped_by_atlas():
    from pathlib import Path
    a = {"type": "sprite", "meta": {"atlas": "UI Atlas"}}
    assert pack_path(a, Path("x/btn.png")) == "Sprites/UI Atlas/btn.png"
    solo = {"type": "sprite", "meta": {"texture": "btn"}}
    assert pack_path(solo, Path("x/btn.png")) == "Sprites/btn.png"


def test_sprite_sequence_gif(tmp_path):
    m = Manifest(tmp_path)
    d = m.output / "unity" / "sprites"
    d.mkdir(parents=True)
    for i in range(1, 5):
        p = d / f"Coin_{i:02d}.png"
        Image.new("RGBA", (16 + i, 16), (255, 200, 0, 255)).save(p)
        m.add(Asset("sprite", m.rel(p), "test"))
    p = d / "Lonely_1.png"
    Image.new("RGBA", (8, 8)).save(p)
    m.add(Asset("sprite", m.rel(p), "test"))

    assert sprite_sequences(m, log=lambda *_: None) == 1
    gif = next(a for a in m.assets if a.subtype == "sprite_frames")
    assert gif.meta["frames"] == [f"Coin_{i:02d}.png" for i in range(1, 5)]
    img = Image.open(m.output / gif.path)
    assert img.n_frames == 4
