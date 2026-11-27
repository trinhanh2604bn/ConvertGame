# Windows Tester sandbox setup failure

Observed on 10 November 2026: Codex Tester could use the Studio MCP but both PowerShell and Node failed
before reading files with helper_unknown_error: setup refresh had errors. The model still returned a
nonempty final report and exit 0, so Studio incorrectly treated the invocation as a completed coding turn.

The local sandbox log identified the underlying error:

~~~text
deny ACE failed on .../build/project/.agents:
open deny ACL target for update (READ_CONTROL | WRITE_DAC): Access is denied. (os error 5)
~~~

Get-Acl showed .agents was owned by CodexSandboxOffline. The skill directory had been created during
sandboxed skill synchronization. The normal Windows user could modify contents but could not update
the directory's DACL, which the Codex sandbox setup needs to protect instruction directories.
This is evidence for this machine, not a universal cause of this helper error.

## Narrow repair

scripts/repair_studio_skill_owner.ps1 accepts the exact Unity project path and a new ACL backup path.
It verifies .agents is a direct, non-reparse child, backs up owner/SDDL, then restores ownership of that
one directory to the real Windows user using icacls /setowner. It does not change child ownership,
remove deny entries, grant Everyone full control, change the saved Codex configuration or disable sandboxing.
Windows may require administrator/UAC approval when the normal user cannot change ownership.
Do not run the helper as CodexSandboxOffline. Do not apply a recursive ownership reset to the game project.

After repair, verify using Codex's sandbox command, from the Unity project directory, with managed
requirements and the workspace permission profile. Confirm skill/harness reads and a temporary file
write/delete under Tests. Then re-run the actual Tester invocation; shell access alone does not prove
test coverage or gameplay correctness. Existing producer decisions and game diffs must be preserved.

## Studio guard

Studio detects setup errors in failed command/MCP events even when Codex reports exit 0 and writes a
final text file. It pauses with an environment report instead of declaring completion, sending another
gameplay review, or consuming repeated technical-recovery rounds. A later successful shell command can
clear a transient startup failure. Quoted historical errors in ordinary agent messages do not trigger it.

[Official OpenAI Windows sandbox troubleshooting](https://learn.chatgpt.com/docs/windows/windows-sandbox)
documents checking filesystem permissions and preserving sandbox boundaries. The exact ownership diagnosis
and repair above come from this project's local log and ACL inspection.
