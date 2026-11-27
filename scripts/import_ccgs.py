"""Import specialist knowledge from Claude-Code-Game-Studios (MIT) into the game-specialists playbook.

    python scripts/import_ccgs.py <path to a clone of https://github.com/Donchitos/Claude-Code-Game-Studios>

The upstream agents are written for an interactive session (they ask the user before writing any file). Studio
agents run unattended under ConvertGame roles, so only the domain sections are kept: interactive workflow,
delegation and reporting-line sections are dropped, and Godot/Unreal-only subsections are removed. Output goes to
convertgame/playbooks/game-specialists/references/<agent>.md with the upstream licence and commit.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "convertgame" / "playbooks" / "game-specialists" / "references"
AGENTS = ["unity-specialist", "unity-ui-specialist", "gameplay-programmer", "ui-programmer", "technical-artist",
          "sound-designer", "level-designer", "economy-designer", "performance-analyst", "localization-lead",
          "qa-lead", "qa-tester", "release-manager"]
DROP = re.compile(r"(?i)^(collaboration protocol|implementation workflow|drafting workflow|question-first workflow|"
                  r"collaborative mindset|structured decisions|delegation map|sub-specialist orchestration|reports to|"
                  r"coordinates with|escalates to|implements specs from|registry awareness|when consulted|"
                  r"test evidence routing|qa workflow integration|godot\b.*|unreal\b.*)")


def sections(text: str) -> list[tuple[int, str, list[str]]]:
    out: list[tuple[int, str, list[str]]] = [(0, "", [])]
    fence = False
    for line in text.splitlines():
        if line.strip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else re.match(r"^(#{2,4})\s+(.*)$", line)
        if m:
            out.append((len(m.group(1)), m.group(2).strip(), [line]))
        else:
            out[-1][2].append(line)
    return out


def convert(text: str) -> str:
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    keep, skip_level = [], None
    for level, title, lines in sections(text):
        if skip_level is not None and level > skip_level:
            continue
        skip_level = None
        if title and DROP.match(re.sub(r"[`*:]", "", title)):
            skip_level = level
            continue
        keep.append("\n".join(lines))
    body = "\n".join(keep).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    # placeholders such as subject.[Method]([args]) read as Markdown links to skill validators
    body = re.sub(r"\[([A-Za-z_]+)\]\(\[([A-Za-z_]+)\]\)", r"<\1>(<\2>)", body)
    return body


def main(clone: Path) -> None:
    commit = subprocess.run(["git", "-C", str(clone), "log", "-1", "--format=%h %cs"], capture_output=True,
                            text=True).stdout.strip() or "unknown"
    DEST.mkdir(parents=True, exist_ok=True)
    for name in AGENTS:
        src = clone / ".claude" / "agents" / f"{name}.md"
        body = convert(src.read_text(encoding="utf-8"))
        header = (f"<!-- Imported from Claude-Code-Game-Studios (MIT, {commit}), .claude/agents/{name}.md, by "
                  f"scripts/import_ccgs.py. Interactive approval steps removed: in ConvertGame Studio the assigned "
                  f"role, brief.md and the faithful-clone skill take precedence over this text. -->\n\n")
        (DEST / f"{name}.md").write_text(header + body + "\n", encoding="utf-8")
        print(f"{name}: {len(body)} chars")
    lic = (clone / "LICENSE").read_text(encoding="utf-8")
    (DEST / "LICENSE-claude-code-game-studios.txt").write_text(lic, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
