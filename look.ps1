# Codex Chat Mover, step "look": a read-only look at this PC before anything is changed.
$base = '__BASE__'
$oldHome = '__OLD_HOME__'
$work = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = New-Object System.Collections.Generic.List[string]
function Say($m) { $out.Add([string]$m); Write-Host $m }

Say "user folder on this PC: $env:USERPROFILE"
$version = (Get-AppxPackage OpenAI.Codex -ErrorAction SilentlyContinue).Version
if ($version) { Say "Codex app: version $version" } else { Say 'Codex app: not found. Install it, open it once, sign in, then quit it.' }
if (-not (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.codex'))) { Say 'Codex folder: missing. Open Codex once on this PC, sign in, then quit it.' }
if (Get-Process ChatGPT, codex -ErrorAction SilentlyContinue) { Say 'Codex is RUNNING: quit it before the next steps.' } else { Say 'Codex is not running: good.' }
Get-PSDrive -PSProvider FileSystem | ForEach-Object { Say ("drive {0}: {1:N1} GB free" -f $_.Name, ($_.Free / 1GB)) }

# Would anything already on this PC be in the way of the folders to copy?
$planFile = Join-Path $work 'plan.txt'  # saved and read as UTF-8, so names with non-English letters arrive intact
& curl.exe -sS -f -m 600 -o $planFile "$base/plan"
$plan = if ($LASTEXITCODE -eq 0) { @(Get-Content -LiteralPath $planFile -Encoding UTF8) } else { Say 'could not get the list of folders from the old PC'; @() }
foreach ($line in $plan) {
    $name, $dest, $chunks, $files, $bytes = $line -split "`t"
    $dest = $dest.Replace('%HOME%', $env:USERPROFILE)
    $want = "$files files, $([math]::Round($bytes / 1GB, 2)) GB"
    if (-not (Test-Path -LiteralPath ($dest.Substring(0, 2) + '\'))) { Say "NO DRIVE  $dest  ($want): this PC has no drive $($dest.Substring(0, 2)), so this folder will be skipped" }
    elseif (Test-Path -LiteralPath $dest) { Say "EXISTS    $dest  ($want): files with the same name will be replaced" }
    else { Say "free      $dest  ($want)" }
}

if ($oldHome.TrimEnd('\') -eq $env:USERPROFILE.TrimEnd('\')) { Say 'folder link: not needed, the user folder has the same path on both PCs' }
elseif (Test-Path -LiteralPath $oldHome) { Say "folder link: $oldHome already exists here" }
else { Say "folder link: needed, step 'link' will make $oldHome point to $env:USERPROFILE" }

$tmp = Join-Path $work 'report.tmp'
[System.IO.File]::WriteAllLines($tmp, $out, (New-Object System.Text.UTF8Encoding($false)))
& curl.exe -sS -m 120 -X POST --data-binary "@$tmp" "$base/report/look" | Out-Null
