# Codex Chat Mover, step "link": makes the old PC's user-folder path work on this PC.
# Chats store full paths such as C:\Users\OldName\... This makes C:\Users\OldName a folder link to this PC's
# own user folder, so those paths keep working. Creating anything in C:\Users needs admin rights, so Windows
# asks once (UAC prompt) for the single mklink command. Not needed when both PCs use the same user name.
# Usage: link.ps1                         (the real thing)
#        link.ps1 <link> <target> user    (rehearsal in a temp folder, no admin)
param([string]$Link = '__OLD_HOME__', [string]$Target = $env:USERPROFILE, [string]$Mode = 'admin')
$base = '__BASE__'
$out = @("link=$Link target=$Target")
if ($Link.TrimEnd('\') -eq $Target.TrimEnd('\')) { $out += 'RESULT: OK, not needed: the user folder has the same path on both PCs' }
else {
    if (Test-Path -LiteralPath $Link) { $out += 'already there, nothing created' }
    else {
        $run = @{ FilePath = 'cmd.exe'; ArgumentList = "/c mklink /J `"$Link`" `"$Target`""; Wait = $true; WindowStyle = 'Hidden' }
        if ($Mode -eq 'admin') { $run.Verb = 'RunAs' }
        try { Start-Process @run } catch { $out += "could not run mklink: $($_.Exception.Message)" }
    }
    # Read it back instead of trusting an exit code.
    $item = Get-Item -LiteralPath $Link -Force -ErrorAction SilentlyContinue
    if (-not $item) { $out += 'RESULT: FAILED, the link is not there' }
    elseif ($item.LinkType -ne 'Junction' -or (@($item.Target)[0].TrimEnd('\') -ne $Target.TrimEnd('\'))) { $out += "RESULT: FAILED, $Link exists but is not a link to $Target (type=$($item.LinkType) target=$($item.Target))" }
    else {
        $a = @(Get-ChildItem -LiteralPath $Link -Force -Name).Count
        $b = @(Get-ChildItem -LiteralPath $Target -Force -Name).Count
        $out += "RESULT: OK, folder link to $($item.Target); $a items seen through the link, $b in the target"
    }
}
$out | ForEach-Object { Write-Host $_ }
if ($base -like 'http*') {
    $tmp = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'report.tmp'
    [System.IO.File]::WriteAllText($tmp, ($out -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
    & curl.exe -sS -m 60 -X POST --data-binary "@$tmp" "$base/report/link" | Out-Null
}
