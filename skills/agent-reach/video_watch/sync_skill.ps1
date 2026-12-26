param(
    [switch]$RestoreSkill
)

$ErrorActionPreference = 'Stop'
$Canonical = "$env:USERPROFILE\.agents\skills\agent-reach"
$BackupSkill = Join-Path $Canonical "video_watch\SKILL.backup.md"
$LiveSkill = Join-Path $Canonical "SKILL.md"

if ($RestoreSkill) {
    if (-not (Test-Path $BackupSkill)) {
        throw "Backup SKILL.md not found at $BackupSkill"
    }
    Copy-Item -Path $BackupSkill -Destination $LiveSkill -Force
    Write-Host "[sync] Restored $LiveSkill from $BackupSkill"
} else {
    if (Test-Path $LiveSkill) {
        Copy-Item -Path $LiveSkill -Destination $BackupSkill -Force
        Write-Host "[sync] Saved backup to $BackupSkill"
    }
}

# Target skill directories across T3 Code agents/harnesses.
# Note: Codex reads ~/.agents/skills/ natively (so we do NOT duplicate it in ~/.codex/skills/).
$Targets = @(
    "$env:USERPROFILE\.gemini\config\skills\agent-reach",
    "$env:USERPROFILE\.config\opencode\skills\agent-reach",
    "$env:USERPROFILE\.claude\skills\agent-reach",
    "$env:USERPROFILE\.dsh\skills\agent-reach"
)

foreach ($target in $Targets) {
    $parent = Split-Path -Parent $target
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    if (Test-Path $target) {
        $item = Get-Item $target -Force
        if ($item.LinkType -eq 'Junction' -and ($item.Target -contains $Canonical)) {
            Write-Host "[sync] OK junction: $target -> $Canonical"
            continue
        }
        # Remove stale copy or broken link before creating canonical junction.
        if ($item.LinkType) {
            [System.IO.Directory]::Delete($target)
        } else {
            Remove-Item -Recurse -Force $target
        }
    }
    New-Item -ItemType Junction -Path $target -Target $Canonical | Out-Null
    Write-Host "[sync] Linked junction: $target -> $Canonical"
}

# Verify agent-watch.cmd launcher in ~/.local/bin
$LocalBin = "$env:USERPROFILE\.local\bin"
$Launcher = Join-Path $LocalBin "agent-watch.cmd"
if (-not (Test-Path $LocalBin)) {
    New-Item -ItemType Directory -Force -Path $LocalBin | Out-Null
}
$LauncherBody = "@echo off`r`ncall `"$Canonical\video_watch\watch.cmd`" %*`r`nexit /b %ERRORLEVEL%`r`n"
Set-Content -Path $Launcher -Value $LauncherBody -Encoding ASCII
Write-Host "[sync] Verified launcher: $Launcher"
