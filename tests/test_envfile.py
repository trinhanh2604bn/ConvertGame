from __future__ import annotations

import os

from convertgame.envfile import load_env


def test_load_env(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# comment\nCG_A=hello\nCG_B=\"quoted value\"\nexport CG_C=x # note\nCG_EMPTY=\nCG_KEEP=file\n",
                 encoding="utf-8")
    for k in ("CG_A", "CG_B", "CG_C", "CG_EMPTY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CG_KEEP", "terminal")
    loaded = load_env(f)
    assert os.environ["CG_A"] == "hello" and os.environ["CG_B"] == "quoted value" and os.environ["CG_C"] == "x"
    assert "CG_EMPTY" not in os.environ          # empty = feature off
    assert os.environ["CG_KEEP"] == "terminal"   # real environment wins
    assert sorted(loaded) == ["CG_A", "CG_B", "CG_C"]
    for k in loaded:
        monkeypatch.delenv(k)
