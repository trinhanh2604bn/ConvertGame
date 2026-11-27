param(
    [Parameter(Mandatory=$true)][string]$ProjectPath,
    [Parameter(Mandatory=$true)][string]$BackupPath
)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath $ProjectPath).Path
$skillRoot = (Resolve-Path -LiteralPath (Join-Path $projectRoot '.agents')).Path
if ((Split-Path -Parent $skillRoot) -ne $projectRoot -or (Split-Path -Leaf $skillRoot) -ne '.agents') {
    throw 'Target must be the .agents directory directly inside the selected project.'
}
if ((Get-Item -LiteralPath $skillRoot).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Refusing to modify ownership of a reparse point.'
}
$aclBefore = Get-Acl -LiteralPath $skillRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ($identity.Name -match 'CodexSandbox') { throw 'Run this helper as the real Windows user, outside the agent sandbox.' }
if (Test-Path -LiteralPath $BackupPath) { throw 'Choose a new backup path; existing backups are preserved.' }
@{ target=$skillRoot; owner=$aclBefore.Owner; sddl=$aclBefore.Sddl; newOwner=$identity.Name } |
    ConvertTo-Json | Set-Content -LiteralPath $BackupPath -Encoding UTF8
# Only restore ownership of this one directory. Preserve all allow/deny ACL entries and children.
& icacls.exe $skillRoot /setowner $identity.Name
if ($LASTEXITCODE -ne 0) { throw 'Owner repair failed. Windows administrator approval may be required; ACL backup was saved.' }
$ownerAfter = (Get-Acl -LiteralPath $skillRoot).Owner
if ((New-Object Security.Principal.NTAccount($ownerAfter)).Translate([Security.Principal.SecurityIdentifier]).Value -ne $identity.User.Value) {
    throw 'Owner verification failed.'
}
Write-Output "Restored owner of $skillRoot to $ownerAfter. Existing ACL rules were preserved."
