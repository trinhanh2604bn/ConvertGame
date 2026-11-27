"""Load KEY=VALUE pairs from a .env file into os.environ (no extra dependency).

Values already set in the real environment win, so a key typed in the terminal overrides the file.
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_env(*paths: Path) -> list[str]:
    """Load the first existing files among `paths` (default: ./.env, then the project's .env). Returns keys set."""
    candidates = list(paths) or [Path.cwd() / ".env", PROJECT_ROOT / ".env"]
    loaded: list[str] = []
    seen: set[Path] = set()
    for p in candidates:
        p = p.resolve()
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        for raw in p.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            elif " #" in value:  # inline comment
                value = value.split(" #", 1)[0].rstrip()
            if not key or not value or key in os.environ:
                continue  # empty = feature off; real environment wins
            os.environ[key] = value
            loaded.append(key)
    return loaded
