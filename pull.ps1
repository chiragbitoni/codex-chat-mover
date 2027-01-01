# Codex Chat Mover, step "pull": copies the chat history and the chat folders from the old PC,
# checks every file by SHA-256 against what the old PC sent, and fetches again whatever differs.
# Safe to run again: parts that already arrived are skipped, and the check runs every time.
# Usage: pull.ps1 <all | set,set> [keep]
#   keep = never replace a file that is already on this PC (differences are only reported)
param([string]$Sets = 'all', [string]$Opt1 = '')
$opts = @($Opt1)
$base = '__BASE__'
$work = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $work 'pull.log'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$epoch = New-Object DateTime 1970, 1, 1, 0, 0, 0, ([DateTimeKind]::Utc)
$parallel = 6

Add-Type -Namespace Win32 -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
function Awake { [Win32.Power]::SetThreadExecutionState(2147483649) | Out-Null }  # 0x80000001: asks Windows not to sleep while this runs; changes no setting

function Log($m) {
    $line = '{0:HH:mm:ss} {1}' -f (Get-Date), $m
    Write-Host $line
    [System.IO.File]::AppendAllText($log, $line + "`r`n", $utf8)
}
function Report($name, $text) {
    $tmp = Join-Path $work 'report.tmp'
    [System.IO.File]::WriteAllText($tmp, $text, $utf8)
    & curl.exe -sS -m 120 -X POST --data-binary "@$tmp" "$base/report/$name" | Out-Null
}
function Wait-OldPc {
    # If the old PC stops answering (sleep, Wi-Fi drop), wait for it instead of burning through the parts.
    for ($n = 1; $n -le 60; $n++) {
        Awake
        if ((& curl.exe -s -m 10 "$base/ping") -eq 'pong') { return }
        if ($n -eq 1) { Log 'the old PC is not answering, waiting up to 30 minutes' }
        Start-Sleep -Seconds 30
    }
    throw 'the old PC did not answer for 30 minutes'
}
function Get-Lines($url, $name) {
    # Saved to a file and read as UTF-8, so folder names with non-English letters arrive intact.
    $file = Join-Path $work $name
    & curl.exe -sS -f -m 600 -o $file $url
    if ($LASTEXITCODE -ne 0) { return $null }
    return @(Get-Content -LiteralPath $file -Encoding UTF8)
}
function Hash-Tree($root, $outFile) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $w = New-Object System.IO.StreamWriter($outFile, $false, $utf8)
    $top = '\\?\' + $root.TrimEnd('\')  # long-path form, so deep folders can be read
    $cut = $top.Length + 1
    $n = 0
    $stack = New-Object System.Collections.Stack
    $stack.Push($top)
    while ($stack.Count -gt 0) {
        $dir = $stack.Pop()
        try { $dirs = [System.IO.Directory]::GetDirectories($dir); $files = [System.IO.Directory]::GetFiles($dir) }
        catch { Log "cannot read folder $dir"; continue }
        foreach ($d in $dirs) {
            # Folder links are not entered: they can point anywhere, even back at their own parent.
            if (-not ([System.IO.File]::GetAttributes($d) -band [System.IO.FileAttributes]::ReparsePoint)) { $stack.Push($d) }
        }
        foreach ($p in $files) {
            try {
                $s = [System.IO.File]::Open($p, 'Open', 'Read', 'ReadWrite')
                try { $h = [System.BitConverter]::ToString($sha.ComputeHash($s)).Replace('-', '').ToLower(); $len = $s.Length } finally { $s.Close() }
            } catch { $h = 'error'; $len = -1 }
            $w.WriteLine("$h`t$len`t" + $p.Substring($cut).Replace('\', '/'))
            $n++
            if (($n % 1000) -eq 0) { Awake }
        }
    }
    $w.Close()
    return $n
}

$results = @()
try {
    Log "start: sets=$Sets options=$($opts -join ' ')"
    $plan = Get-Lines "$base/plan" 'plan.txt'
    if (-not $plan) { throw 'cannot reach the old PC' }
    $want = if ($Sets -eq 'all') { $null } else { $Sets -split ',' }
    $tarFlags = if ($opts -contains 'keep') { '-xkf' } else { '-xf' }

    foreach ($line in $plan) {
        $name, $dest, $chunks, $files, $bytes = $line -split "`t"
        if ($want -and ($want -notcontains $name)) { continue }
        $dest = $dest.Replace('%HOME%', $env:USERPROFILE)
        Log "== $name -> $dest ($files files, $([math]::Round($bytes / 1GB, 2)) GB, $chunks parts)"
        $drive = $dest.Substring(0, 2)
        if (-not (Test-Path -LiteralPath "$drive\")) {
            Log "SKIPPED ${name}: this PC has no drive $drive"
            $results += "SUMMARY set=$name SKIPPED this PC has no drive $drive ($dest)"
            continue
        }
        if (-not (Test-Path (Join-Path $work "done-$name-0"))) {
            $free = (Get-PSDrive -Name $drive.Substring(0, 1)).Free
            if ($free -lt ([double]$bytes + 5GB)) {
                Log "SKIPPED ${name}: not enough free space on drive $drive"
                $results += "SUMMARY set=$name SKIPPED not enough free space on drive $drive ($dest)"
                continue
            }
        }
        New-Item -ItemType Directory -Force -Path $dest | Out-Null

        # Several parts at once: antivirus checks every small file on both PCs, so one stream is too slow.
        $todo = New-Object System.Collections.Queue
        for ($i = 0; $i -lt [int]$chunks; $i++) { if (-not (Test-Path (Join-Path $work "done-$name-$i"))) { $todo.Enqueue(@{ i = $i; try = 1 }) } }
        $running = @()
        $finished = 0
        while ($todo.Count -gt 0 -or $running.Count -gt 0) {
            while ($running.Count -lt $parallel -and $todo.Count -gt 0) {
                $job = $todo.Dequeue()
                Wait-OldPc
                $job.err = "$work\curl-err-$name-$($job.i).log"
                Remove-Item -LiteralPath $job.err -ErrorAction SilentlyContinue
                # cmd does the pipe so the bytes reach tar untouched (PowerShell would treat them as text)
                # --speed-time: give up on a stream that stays under 1 KB/s for 2 minutes (a dead connection), then retry it
                $line = "/c curl.exe -sS -f --connect-timeout 30 --speed-limit 1024 --speed-time 120 $base/tar/$name/$($job.i) 2>>`"$($job.err)`" | tar.exe $tarFlags - -C `"$dest`" 2>>`"$work\tar-err-$name-$($job.i).log`""
                $job.p = Start-Process -FilePath cmd.exe -ArgumentList $line -NoNewWindow -PassThru
                $null = $job.p.Handle  # without this PowerShell loses the exit code
                $running += $job
            }
            Start-Sleep -Milliseconds 500
            Awake
            $still = @()
            foreach ($job in $running) {
                if (-not $job.p.HasExited) { $still += $job; continue }
                $finished++
                # The exit code is tar's. If curl could not connect, tar gets an empty stream and calls that a success,
                # so a part only counts when curl also left no error message.
                $curlFailed = (Test-Path -LiteralPath $job.err) -and (Get-Item -LiteralPath $job.err).Length -gt 0
                if ($job.p.ExitCode -eq 0 -and -not $curlFailed) {
                    New-Item -ItemType File -Path (Join-Path $work "done-$name-$($job.i)") | Out-Null
                    Log "$name part $($job.i + 1)/$chunks ok"
                    if (($finished % 4) -eq 0) { Report 'progress' "$name part $($job.i + 1)/$chunks" }
                }
                elseif ($job.try -lt 4) { Log "$name part $($job.i + 1)/$chunks failed (try $($job.try)), will retry"; $job.try++; $todo.Enqueue($job); Start-Sleep -Seconds 15 }
                else { Log "$name part $($job.i + 1)/$chunks GAVE UP, the check below will fetch what is missing" }
            }
            $running = $still
        }

        # Check: hash everything that is here now, let the old PC compare, fetch again what differs.
        $round = 0
        $summary = ''
        while ($true) {
            $round++
            Report 'progress' "$name checking (round $round)"
            $list = Join-Path $work "hashes-$name.txt"
            $count = Hash-Tree $dest $list
            Wait-OldPc
            $answerFile = Join-Path $work "verify-$name.txt"
            & curl.exe -sS -f -m 3600 -X POST --data-binary "@$list" -o $answerFile "$base/verify/$name"
            if ($LASTEXITCODE -ne 0) { $summary = "SUMMARY set=$name CHECK FAILED: the old PC did not answer. Run this step again."; Log $summary; break }
            $answer = @(Get-Content -LiteralPath $answerFile -Encoding UTF8)
            $summary = $answer[0]
            $redo = @($answer | Where-Object { $_.StartsWith("R`t") })
            # In the two staging folders a file the old PC no longer has is stale (Codex renamed or packed it).
            # It must not travel into the Codex folder next to its replacement. Your own folders are never cleaned.
            $stale = @()
            if ($name -eq 'store' -or $name -eq 'pasted') { $stale = @($answer | Where-Object { $_.StartsWith("X`t") }) }
            Log "$name check $round ($count files here): $summary"
            if (($redo.Count -eq 0 -and $stale.Count -eq 0) -or ($opts -contains 'keep') -or $round -ge 3) { break }
            foreach ($x in $stale) {
                Remove-Item -LiteralPath (Join-Path $dest $x.Substring(2).Replace('/', '\')) -Force -ErrorAction SilentlyContinue
                Log "$name removed a stale staged file: $($x.Substring(2))"
            }
            foreach ($r in $redo) {
                $tag, $idx, $mtime, $rel = $r -split "`t", 4
                $target = Join-Path $dest $rel.Replace('/', '\')
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
                & curl.exe -sS -f --connect-timeout 30 --speed-limit 1024 --speed-time 120 -o $target "$base/file/$name/$idx"
                if ($LASTEXITCODE -eq 0) { (Get-Item -LiteralPath $target).LastWriteTimeUtc = $epoch.AddSeconds([double]$mtime) }
                Awake
            }
        }
        $results += $summary
    }

    # Folder links (junctions) are made last so the check above does not walk into them.
    $links = Get-Lines "$base/links" 'links.txt'
    foreach ($l in $links) {
        $set, $link, $target = $l -split "`t"
        if (-not $link -or ($want -and ($want -notcontains $set))) { continue }
        $link = $link.Replace('%HOME%', $env:USERPROFILE)
        $target = $target.Replace('%HOME%', $env:USERPROFILE)
        if (Test-Path -LiteralPath $link) { Log "link already there: $link" }
        else { cmd /c "mklink /J `"$link`" `"$target`"" | Out-Null; Log "link made: $link -> $target (exit code $LASTEXITCODE)" }
    }

    $bad = @($results | Where-Object { $_ -notmatch ' redo=0 ' -or ($_ -match 'set=(store|pasted) ' -and $_ -notmatch ' extra_on_new_pc=0 ') })
    if ($bad.Count) { Log "FINISHED WITH PROBLEMS in $($bad.Count) of $($results.Count) sets. Run this step again." }
    else { Log "FINISHED: all $($results.Count) sets are here and every file matches the old PC. Next: get link, then get switch" }
    Report 'result' (($results -join "`n") + "`n")
}
catch {
    $text = "FAILED: $($_.Exception.Message)`n$($_.ScriptStackTrace)`n" + ($results -join "`n")
    Log $text
    Report 'result' $text
}
