# ConvertGame tool repository

For maintenance of this Python/FastAPI tool, read
`.claude/skills/convertgame-maintenance/SKILL.md` and only its relevant references.
This explicit file reference supports agents without native `.claude/skills/` discovery.

The Unity game skills are maintained in `convertgame/playbooks/` and installed by Studio into
each build project's `.claude/skills/` and `.agents/skills/`. Generated build projects have
their own role-specific instructions. Do not apply a generated game's PM-only role to this tool repository.

Preserve existing game work, producer decisions, asset origin and credentials. Avoid broad searches of
workspace Unity Library/package caches. See `README.md` and `docs/SKILL_RESEARCH.md` for workflow and sources.
