# ConvertGame repository

This repository is the Python/FastAPI asset-extraction and game-build tool, not a generated Unity game.
For tool changes use `.claude/skills/convertgame-maintenance/SKILL.md` and its repo map.
Read only relevant modules/tests; do not scan generated Unity Library or package caches.

Unity build skills are maintained in `convertgame/playbooks/`; trusted extra packs go in `skills/`.
Studio installs these into generated projects for both Claude and Codex. Preserve generated gameplay work.
Role is assigned per invocation: Dev implements, Tester edits tests only, PM/reviewer is read-only.
Consult README.md and docs/SKILL_RESEARCH.md for the workflow, sources and validation procedure.
