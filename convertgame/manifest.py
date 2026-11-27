"""Manifest: one record per exported asset, written to manifest.json."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class Asset:
    type: str  # image | sprite | audio | mesh | text | data | font | video | animation | model | other
    path: str  # relative to workspace/output
    source: str  # where it came from (file path, bundle#PathID)
    subtype: str | None = None  # e.g. voice/sfx/bgm, spine, live2d
    origin: str = "extracted"  # extracted | regenerated
    meta: dict = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = hashlib.sha1(f"{self.source}|{self.path}".encode()).hexdigest()[:12]


class Manifest:
    def __init__(self, workspace: str | Path):
        self.workspace = Path(workspace)
        self.output = self.workspace / "output"
        self.output.mkdir(parents=True, exist_ok=True)
        self.assets: list[Asset] = []
        self.errors: list[dict] = []

    def add(self, asset: Asset) -> Asset:
        self.assets.append(asset)
        return asset

    def error(self, source: str, message: str) -> None:
        self.errors.append({"source": source, "error": message})

    def rel(self, path: Path) -> str:
        return path.relative_to(self.output).as_posix()

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for a in self.assets:
            key = a.type if not a.subtype else f"{a.type}/{a.subtype}"
            counts[key] = counts.get(key, 0) + 1
        return {"total": len(self.assets), "by_type": dict(sorted(counts.items())), "errors": len(self.errors)}

    def save(self, extra: dict | None = None) -> Path:
        data = {
            **(extra or {}),
            "summary": self.summary(),
            "assets": [asdict(a) for a in self.assets],
            "errors": self.errors,
        }
        path = self.workspace / "manifest.json"
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return path
