# Repository map and verification routes

Paths below are relative to the ConvertGame repository, not a generated Unity project.

| Concern | Maintained source | Focused tests |
| --- | --- | --- |
| APK/split ingestion and extraction | ingest.py, fingerprint.py, pipeline.py, extractors/ | test_pipeline.py, test_code.py |
| Asset identity/export/audio | manifest.py, pack.py, postprocess.py, audio.py | test_postprocess.py, test_server.py |
| Original game evidence | digest.py, kit.py, feel.py, rules.py, brief.py | test_kit.py, test_rules_feel.py, test_brief.py |
| Web API and inline UI | server.py, web/index.html, web/media/ | test_server.py plus JS syntax/browser inspection |
| Studio task state/roles/quota | studio.py, studio_mcp.py | test_studio.py |
| Unity packages/references | unity_fix.py, unity/ConvertGameFixer.cs | test_unity_fix.py |
| Unity runtime checks | unity_run.py, unity/studio/ | scenario/installation tests in test_studio.py; real Unity for native behavior |
| AI credentials/config | envfile.py, keys.py, ai.py | test_envfile.py, test_keys.py |
| NodeCanvas integration | nodecanvas.py | test_nodecanvas.py |
| Reskin layer pack / web Asset Workshop | layerpack.py, constraints.py, workshop_pack.py, workshop_tools.py | test_layerpack.py, test_workshop_pack.py, test_workshop_tools.py |

Module paths in this table are under convertgame/; test paths are under tests/.

## Data boundaries

- workspace/<job>/ contains extracted evidence, manifests, generated docs and original Unity export.
- workspace/<job>/build/ contains studio.json, chat.jsonl, logs, shots and default project/.
- studio.json project_dir can point to a custom Unity location. Resolve it through Studio.project.
- Source Unity export is not the same as the build copy: preserve accepted game work in the build project.
- Game-local Docs/ConvertGame/context_pack.md is intentionally small. Heavy digest/code maps stay queryable
  through MCP slices and need not exist as full files in that Docs directory.
- .gitignore excludes workspace/, tools/, archives, .venv and .env. Keep maintained helpers in scripts/,
  not the ignored downloaded-tools directory.

## Windows execution

Use PowerShell literal paths for file operations and quote paths with spaces. Keep background helpers hidden.
Do not assume Bash, npm tooling or Unity is available just because Python tests run.
Tests that invoke git create isolated fixture repositories. Avoid pointing tests at the live game project.

Example focused check:

~~~powershell
.venv/Scripts/python.exe -m pytest tests/test_studio.py -q -p no:cacheprovider --basetemp workspace/_studio_check_new
.venv/Scripts/python.exe scripts/validate_skills.py
~~~

Use a new basetemp directory; pytest owns and can clear that directory.
