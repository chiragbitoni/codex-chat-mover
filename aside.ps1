# Codex Chat Mover, step "aside": makes room for the chats from the old PC.
# Nothing is deleted. Everything in this PC's Codex folder moves into a dated backup folder next to it,
# except the sign-in, this PC's own identity and sandbox files, its settings and the downloaded runtime.
# Usage: aside.ps1          (the real thing)
#        aside.ps1 test     (rehearsal; skips the "is Codex running" check)
param([string]$Mode = '')
$base = '__BASE__'
$work = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = New-Object System.Collections.Generic.List[string]
function Say($m) { $out.Add([string]$m); Write-Host $m }

$codex = Join-Path $env:USERPROFILE '.codex'
$old = "$codex-before-move-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
$keep = '.sandbox', '.sandbox-secrets', '.sandbox_migration', 'cap_sid', 'installation_id', 'auth.json', 'auth.json.lock', 'auth.lock', 'config.toml', 'packages'

if ($Mode -ne 'test' -and (Get-Process ChatGPT, codex -ErrorAction SilentlyContinue)) { Say 'STOPPED, nothing moved: Codex is running on this PC. Quit it first.' }
elseif (-not (Test-Path -LiteralPath $codex)) { Say 'STOPPED, nothing moved: there is no Codex folder here. Open Codex once on this PC, sign in, then quit it.' }
else {
    New-Item -ItemType Directory -Path $old | Out-Null
    foreach ($e in Get-ChildItem -LiteralPath $codex -Force) {
        if ($keep -contains $e.Name) { Say "kept    $($e.Name)"; continue }
        try { Move-Item -LiteralPath $e.FullName -Destination $old -ErrorAction Stop; Say "moved   $($e.Name)" }
        catch { Say "left    $($e.Name) (in use: $($_.Exception.Message))" }
    }
    Say "Your previous Codex data is now in $old"
}

$tmp = Join-Path $work 'report.tmp'
[System.IO.File]::WriteAllLines($tmp, $out, (New-Object System.Text.UTF8Encoding($false)))
& curl.exe -sS -m 120 -X POST --data-binary "@$tmp" "$base/report/aside" | Out-Null
