"""Validate local skill packs and linked resources without modifying them.

Usage: python scripts/validate_skills.py [skill-root ...]
A root may be a skill folder or a folder containing immediate skill folders.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

REPO = Path(__file__).resolve().parents[1]
FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def validate(path: Path) -> list[str]:
    problems = []
    content = (path / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", content, re.S)
    if not match:
        return ["missing YAML frontmatter"]
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return [f"invalid YAML: {exc}"]
    if not isinstance(data, dict):
        return ["frontmatter must be a mapping"]
    if set(data) - FIELDS:
        problems.append(f"nonportable fields: {sorted(set(data) - FIELDS)}")
    name = data.get("name")
    if (not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
            or len(name) > 64 or name != path.name):
        problems.append("name must match folder, lowercase hyphen form, 1..64 characters")
    desc = data.get("description")
    if not isinstance(desc, str) or not desc.strip() or len(desc) > 1024:
        problems.append("description must be nonempty and at most 1024 characters")
    if "compatibility" in data and (not isinstance(data["compatibility"], str)
                                    or not 1 <= len(data["compatibility"]) <= 500):
        problems.append("compatibility must be 1..500 characters")
    if "metadata" in data and (not isinstance(data["metadata"], dict) or
                               any(not isinstance(k, str) or not isinstance(v, str)
                                   for k, v in data["metadata"].items())):
        problems.append("metadata must map string keys to string values")
    if not content[match.end():].strip():
        problems.append("empty instructions")
    for doc in path.rglob("*.md"):
        text = doc.read_text(encoding="utf-8")
        if "[TODO:" in text:
            problems.append(f"unfinished scaffold in {doc.name}")
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            parsed = urlsplit(target)
            if parsed.scheme or not parsed.path:
                continue
            resource = (doc.parent / unquote(parsed.path)).resolve()
            if not resource.is_relative_to(path.resolve()) or not resource.exists():
                problems.append(f"missing/outside skill reference in {doc.name}: {target}")
    return problems


def main(args: list[str]) -> int:
    roots = [Path(p) for p in args] if args else [REPO / "convertgame/playbooks", REPO / ".claude/skills", REPO / "skills"]
    skills = []
    errors = []
    for root in roots:
        if not root.is_dir():
            errors.append(f"missing skill root: {root}")
            continue
        skills.extend([root] if (root / "SKILL.md").is_file() else
                      sorted(p.parent for p in root.glob("*/SKILL.md")))
    for path in skills:
        errors.extend(f"{path}: {message}" for message in validate(path))
    if not skills:
        errors.append("no skills found")
    if errors:
        print("\n".join(errors))
        return 1
    print(f"Validated {len(skills)} skills: portable frontmatter, names, bodies and local references")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
