# Codex Chat Mover, step "switch": puts the chat history from the old PC in place on this PC.
# Nothing is replaced or deleted: if Codex is running here, or a name is already taken in the Codex folder,
# it stops before moving anything. Pictures that were pasted into chats go to this PC's temp folder,
# which is where the chats expect them.
# Usage: switch.ps1                     (the real thing)
#        switch.ps1 <from> <to> test    (rehearsal in a temp folder; skips the "is Codex running" check)
param([string]$From = (Join-Path $env:USERPROFILE '.codex-from-old-pc'), [string]$To = (Join-Path $env:USERPROFILE '.codex'), [string]$Mode = '')
$base = '__BASE__'
$out = @("from=$From to=$To")
$running = @()
if ($Mode -ne 'test') { $running = @(Get-Process -Name ChatGPT, codex -ErrorAction SilentlyContinue | ForEach-Object { $_.Name } | Sort-Object -Unique) }
$items = @(Get-ChildItem -LiteralPath $From -Force -ErrorAction SilentlyContinue)
$clash = @($items | Where-Object { Test-Path -LiteralPath (Join-Path $To $_.Name) } | ForEach-Object { $_.Name })
$ok = $false
if ($running.Count) { $out += "RESULT: STOPPED, nothing moved. Codex is running on this PC ($($running -join ', ')): quit it first." }
elseif (-not (Test-Path -LiteralPath $To)) { $out += "RESULT: STOPPED, nothing moved. There is no Codex folder at $To. Open Codex once on this PC, sign in, quit it, then run 'get aside'." }
elseif (-not $items.Count) { $out += "RESULT: STOPPED, nothing moved. Nothing is waiting in $From. Run 'get pull all' first." }
elseif ($clash.Count) { $out += "RESULT: STOPPED, nothing moved. Already in the Codex folder: $($clash -join ', '). Run 'get aside' first." }
else {
    $files = @(Get-ChildItem -LiteralPath $From -Force -Recurse -File).Count
    $failed = @()
    foreach ($i in $items) {
        try { Move-Item -LiteralPath $i.FullName -Destination (Join-Path $To $i.Name) -ErrorAction Stop }
        catch { $failed += "$($i.Name): $($_.Exception.Message)" }
    }
    $left = @(Get-ChildItem -LiteralPath $From -Force).Count
    $arrived = 0
    foreach ($i in $items) {
        $p = Join-Path $To $i.Name
        if (Test-Path -LiteralPath $p -PathType Container) { $arrived += @(Get-ChildItem -LiteralPath $p -Force -Recurse -File).Count }
        elseif (Test-Path -LiteralPath $p) { $arrived++ }
    }
    if ($failed.Count -or $left -or $arrived -ne $files) { $out += "RESULT: FAILED. $files files to move, $arrived arrived, $left items left behind."; $out += $failed }
    else {
        Remove-Item -LiteralPath $From  # empty now; fails harmlessly if it is not
        $out += "RESULT: OK, the chat history ($files files) is in $To. Open Codex and sign in with the account you used on the old PC."
        $ok = $true
    }
}

# Pasted pictures: into the temp folder, never replacing a file that is already there.
$pics = "$From-pictures"
if ($ok -and (Test-Path -LiteralPath $pics)) {
    $temp = if ($Mode -eq 'test') { "$To-temp" } else { Join-Path $env:LOCALAPPDATA 'Temp' }
    New-Item -ItemType Directory -Force -Path $temp | Out-Null
    $moved = 0
    foreach ($f in Get-ChildItem -LiteralPath $pics -Force -File) {
        if (-not (Test-Path -LiteralPath (Join-Path $temp $f.Name))) { Move-Item -LiteralPath $f.FullName -Destination $temp; $moved++ }
    }
    if (-not @(Get-ChildItem -LiteralPath $pics -Force).Count) { Remove-Item -LiteralPath $pics }
    $out += "pasted pictures moved into ${temp}: $moved"
}

$out | ForEach-Object { Write-Host $_ }
if ($base -like 'http*') {
    $tmp = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'report.tmp'
    [System.IO.File]::WriteAllText($tmp, ($out -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
    & curl.exe -sS -m 60 -X POST --data-binary "@$tmp" "$base/report/switch" | Out-Null
}
