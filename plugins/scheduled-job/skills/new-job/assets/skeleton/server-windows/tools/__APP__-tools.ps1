<#
.SYNOPSIS
  Operator actions for __APP__, started from the .bat files next to this script
  (same design as seinjob-tools.ps1).
.DESCRIPTION
  -Action Enable    turn the schedule on (the "__APPUPPER__ *" tasks)
  -Action Disable   turn the schedule off and stop what is running
  -Action Run       run the job now in this window, log shown live, optional --force
  -Action Health    version, timezone, tasks, running jobs, last success, today's log
  -Action Trial     show every change a run would make, save nothing;
                    the report is also saved in logs\trial-YYYYMMDD-HHMMSS.txt
  -Action Check     validate __APP__.json, show the effective settings, test both
                    database logins and the target tables
  -Action Settings  open __APP__.json in Notepad, then validate it when Notepad closes
  __APP__.exe is looked up in this folder, then its parent (C:\__APP__\tools -> C:\__APP__).
  Windows PowerShell 5.1+. Every action relaunches itself elevated.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Enable', 'Disable', 'Run', 'Health', 'Trial', 'Check', 'Settings')][string]$Action
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$JobKey = '__JOB_KEY__'

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Find-Exe {
    foreach ($dir in @($PSScriptRoot, (Split-Path -Parent $PSScriptRoot))) {
        $p = Join-Path $dir '__APP__.exe'
        if (Test-Path -LiteralPath $p -PathType Leaf) { return $p }
    }
    throw "__APP__.exe not found in $PSScriptRoot or its parent folder"
}

function Get-ConfigPath([string]$exe) { Join-Path (Split-Path -Parent $exe) '__APP__.json' }

# Reads one top-level setting from __APP__.json ($null when missing/unreadable).
function Get-Setting([string]$exe, [string]$name) {
    try {
        $cfg = Get-Content -LiteralPath (Get-ConfigPath $exe) -Raw | ConvertFrom-Json
        if ($cfg.PSObject.Properties.Name -contains $name) { return $cfg.$name }
    } catch { }
    return $null
}

# Log folder as __APP__ resolves it: logDir, relative to the exe's folder; default "logs".
function Get-LogDir([string]$exe) {
    $dir = Split-Path -Parent $exe
    $logDir = Get-Setting $exe 'logDir'
    if (-not $logDir) { $logDir = 'logs' }
    if ([IO.Path]::IsPathRooted($logDir)) { return $logDir }
    return (Join-Path $dir $logDir)
}

function Get-TodayLog([string]$exe) {
    Join-Path (Get-LogDir $exe) ('__APP__-' + (Get-Date).ToString('yyyyMMdd') + '.log')
}

function Get-StateFile([string]$exe) {
    $sf = Get-Setting $exe 'stateFile'
    if (-not $sf) { return (Join-Path (Get-LogDir $exe) '__APP__-state.json') }
    if ([IO.Path]::IsPathRooted($sf)) { return $sf }
    return (Join-Path (Split-Path -Parent $exe) $sf)
}

function Get-AppTasks {
    @(Get-ScheduledTask -TaskName '__APPUPPER__ *' -ErrorAction SilentlyContinue | Sort-Object TaskName)
}

function Get-RunningApp {
    @(Get-CimInstance Win32_Process -Filter "Name = '__APP__.exe'" -ErrorAction SilentlyContinue |
        ForEach-Object {
            [pscustomobject]@{
                Id        = $_.ProcessId
                Started   = $_.CreationDate
                Arguments = ($_.CommandLine -replace '^\s*("[^"]*"|\S+)\s*', '')
            }
        })
}

function Format-TaskResult([int64]$r) {
    switch ($r) {
        0 { 'OK' }
        1 { 'FAILED (see log)' }
        2 { 'ERROR (usage or config, see log)' }
        267009 { 'running' }
        267011 { 'never run' }
        267014 { 'stopped by operator' }
        2147750687 { 'already running (IgnoreNew)' }
        default { 'code ' + $r + ' (0x' + $r.ToString('X') + ')' }
    }
}

function Confirm-Yes([string]$question) {
    (Read-Host "$question (y/N)").Trim().ToLower() -eq 'y'
}

# Prints one JSON log line as "time level msg key=value ...", coloured by level.
function Write-LogLine([string]$line) {
    try { $r = $line | ConvertFrom-Json } catch { Write-Host $line; return }
    $time = ([datetime]$r.time).ToString('HH:mm:ss')
    $extra = @($r.PSObject.Properties | Where-Object { $_.Name -notin 'time', 'level', 'msg' } |
            ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ' '
    $color = switch ($r.level) { 'ERROR' { 'Red' } 'WARN' { 'Yellow' } default { 'Gray' } }
    if ($r.PSObject.Properties.Name -contains 'status') {
        switch ([int]$r.status) { 1 { $color = 'Green' } 0 { $color = 'Red' } }
    }
    Write-Host ("{0} {1,-5} {2}  {3}" -f $time, $r.level, $r.msg, $extra) -ForegroundColor $color
}

function Invoke-Enable {
    $tasks = @(Get-AppTasks)
    if ($tasks.Count -eq 0) { throw 'No "__APPUPPER__ *" tasks registered. Run register-tasks.ps1 (next to __APP__.exe) first.' }
    foreach ($t in $tasks) {
        Enable-ScheduledTask -TaskName $t.TaskName | Out-Null
        $next = (Get-ScheduledTaskInfo -TaskName $t.TaskName).NextRunTime
        Write-Host ("Turned on  {0,-24} next run {1}" -f $t.TaskName, $next) -ForegroundColor Green
    }
}

function Invoke-Disable {
    $tasks = @(Get-AppTasks)
    if ($tasks.Count -eq 0) { throw 'No "__APPUPPER__ *" tasks registered.' }
    $running = @($tasks | Where-Object { (Get-ScheduledTask -TaskName $_.TaskName).State -eq 'Running' })
    if ($running.Count -gt 0) {
        Write-Host ('Running now: ' + (($running | ForEach-Object TaskName) -join ', ')) -ForegroundColor Yellow
        Write-Host 'Stopping ends the process at once. Its database changes are rolled back'
        Write-Host '(the load is one transaction); the next run does the whole sync again.'
        if (-not (Confirm-Yes 'Stop the running task too?')) {
            $running = @()
            Write-Host 'The running task is left to finish.'
        }
    }
    foreach ($t in $running) {
        Stop-ScheduledTask -TaskName $t.TaskName
        Write-Host "Stopped    $($t.TaskName)" -ForegroundColor Yellow
    }
    foreach ($t in $tasks) {
        Disable-ScheduledTask -TaskName $t.TaskName | Out-Null
        Write-Host "Turned off $($t.TaskName)" -ForegroundColor Yellow
    }
    $manual = @(Get-RunningApp)
    if ($manual.Count -gt 0) {
        Write-Host ''
        Write-Host '__APP__ processes still running (started by hand):'
        $manual | Format-Table -AutoSize | Out-String | Write-Host
        Write-Host 'Close their windows with Ctrl+C, or end them in Task Manager.'
    }
}

function Invoke-Run {
    $exe = Find-Exe
    Write-Host 'This runs the __JOB_KEY__ job NOW: it writes to the target database.'
    Write-Host 'Run "5 - Trial" first to see exactly what will change.'
    Write-Host ''
    Write-Host 'Force runs even when the job already succeeded today.'
    $force = Confirm-Yes 'Force?'
    if (-not (Confirm-Yes 'Start the sync now?')) { Write-Host 'Nothing done.'; return }

    $busy = @(Get-RunningApp | Where-Object { $_.Arguments -match '\brun\b' })
    if ($busy.Count -gt 0) {
        Write-Host "__APP__ is already running (process $($busy[0].Id), started $($busy[0].Started))." -ForegroundColor Yellow
        if (-not (Confirm-Yes 'Start another run anyway? It waits for the job lock')) { return }
    }

    $runArgs = @('run', '--job', $JobKey)
    if ($force) { $runArgs += '--force' }
    $log = Get-TodayLog $exe
    $seen = if (Test-Path -LiteralPath $log) { @(Get-Content -LiteralPath $log).Count } else { 0 }

    Write-Host ''
    Write-Host ("Running: __APP__.exe " + ($runArgs -join ' ')) -ForegroundColor Cyan
    Write-Host 'The log of this run follows live (green = status 1 OK, red = status 0 FAILED).'
    Write-Host 'Ctrl+C stops the run; nothing of it is saved (one transaction).'
    Write-Host ''
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process -FilePath $exe -ArgumentList $runArgs -NoNewWindow -PassThru
    $null = $p.Handle # keeps the handle so ExitCode is available after exit
    while ($true) {
        $done = $p.WaitForExit(2000)
        if (Test-Path -LiteralPath $log) {
            $all = @(Get-Content -LiteralPath $log)
            for ($k = $seen; $k -lt $all.Count; $k++) { Write-LogLine $all[$k] }
            $seen = $all.Count
        }
        if ($done) { break }
    }
    $code = $p.ExitCode
    $sw.Stop()
    Write-Host ''
    $msg = 'Finished in {0:hh\:mm\:ss}, exit code {1}: ' -f $sw.Elapsed, $code
    switch ($code) {
        0 { Write-Host ($msg + 'sync done (or already done this period).') -ForegroundColor Green }
        1 { Write-Host ($msg + 'the sync FAILED (see the red/yellow lines above).') -ForegroundColor Red }
        default { Write-Host ($msg + 'the run did not start (usage or config error, see above).') -ForegroundColor Red }
    }
}

function Invoke-Trial {
    $exe = Find-Exe
    $trialArgs = @('trial', '--job', $JobKey, '--verbose')
    Write-Host ("Running: __APP__.exe " + ($trialArgs -join ' ')) -ForegroundColor Cyan
    Write-Host 'Reads the source and the target, shows what a run would change, and saves nothing.'
    Write-Host 'Legend:  + insert   ~ update   - skip'
    Write-Host ''
    # Windows PowerShell 5.1 turns a native program's stderr into a terminating
    # error under ErrorActionPreference=Stop when it is redirected: relax it here.
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = @(& $exe @trialArgs 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $eap
    }
    foreach ($l in $out) {
        $color = if ($l -match '^\s+\+') { 'Green' } elseif ($l -match '^\s+~') { 'Yellow' } elseif ($l -match '^\s+-') { 'DarkGray' } else { 'Gray' }
        Write-Host $l -ForegroundColor $color
    }
    Write-Host ''
    if ($code -eq 0) {
        $dir = Get-LogDir $exe
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $file = Join-Path $dir ('trial-' + (Get-Date).ToString('yyyyMMdd-HHmmss') + '.txt')
        $out | Set-Content -LiteralPath $file -Encoding UTF8
        Write-Host 'Trial OK. Nothing was written to the databases.' -ForegroundColor Green
        Write-Host "Report saved: $file (send it to the data owner to review)"
    } elseif ($code -eq 1) {
        Write-Host 'Trial FAILED (see above). JOB-LOCK-001 means a run is busy: try again later.' -ForegroundColor Red
    } else {
        Write-Host 'Trial did not start (usage or config error, see above).' -ForegroundColor Red
    }
}

function Invoke-Check {
    $exe = Find-Exe
    Write-Host ("Running: __APP__.exe check --db") -ForegroundColor Cyan
    Write-Host ''
    & $exe check --db
    $code = $LASTEXITCODE
    Write-Host ''
    if ($code -eq 0) { Write-Host 'Settings and databases OK.' -ForegroundColor Green }
    else { Write-Host 'Something is wrong (see FAILED above). Fix it with "7 - Edit settings".' -ForegroundColor Red }
}

function Invoke-Settings {
    $exe = Find-Exe
    $cfg = Get-ConfigPath $exe
    if (-not (Test-Path -LiteralPath $cfg)) { throw "__APP__.json not found next to __APP__.exe ($cfg). Copy __APP__.example.json to it first." }
    $backup = $cfg + '.bak-' + (Get-Date).ToString('yyyyMMdd-HHmmss')
    Copy-Item -LiteralPath $cfg -Destination $backup
    Write-Host "Backup of the current settings: $backup"
    Write-Host ''
    Write-Host 'Settings you may tune (see README):'
    Write-Host '  retry.maxAttempts / retry.backoffMinutes   how often and how long apart a failed run retries'
    Write-Host '  lockWaitMinutes                            how long a run waits for another run to finish'
    Write-Host '  logLevel ("info" or "debug")               more detail in the log while investigating'
    Write-Host '  logRetentionDays                           how long log files are kept'
    Write-Host '  smtp                                       alert e-mail when all retries failed'
    Write-Host '  job.*                                      the job''s own settings (README)'
    Write-Host 'The run TIME and DAYS are in register-tasks.ps1 (next to __APP__.exe) ($Tasks); re-run it after changing them.'
    Write-Host ''
    Write-Host 'Notepad opens now. Save and close it to continue.' -ForegroundColor Cyan
    Start-Process notepad.exe -ArgumentList "`"$cfg`"" -Wait
    Write-Host ''
    & $exe check
    if ($LASTEXITCODE -ne 0) {
        Write-Host ''
        Write-Host 'The settings are INVALID: the job will not run like this.' -ForegroundColor Red
        if (Confirm-Yes 'Restore the backup taken before editing?') {
            Copy-Item -LiteralPath $backup -Destination $cfg -Force
            Write-Host 'Backup restored.' -ForegroundColor Yellow
        }
        return
    }
    Write-Host ''
    if (Confirm-Yes 'Settings valid. Also test the database logins now?') { & $exe check --db }
}

function Invoke-Health {
    $exe = Find-Exe
    Write-Host '=== __APP__ health check ===' -ForegroundColor Cyan
    Write-Host ("Time     : {0}" -f (Get-Date))
    Write-Host ("Exe      : {0}" -f $exe)
    Write-Host ("Version  : {0}" -f ((& $exe version) -join ' '))
    $tz = [TimeZoneInfo]::Local
    $tzOk = $tz.BaseUtcOffset -eq [TimeSpan]::FromHours(7)
    Write-Host ("Timezone : {0} {1}" -f $tz.Id, $(if ($tzOk) { '(WIB, OK)' } else { '(NOT WIB: task times are wrong)' })) `
        -ForegroundColor $(if ($tzOk) { 'Gray' } else { 'Red' })

    Write-Host ''
    Write-Host '--- scheduled tasks ---' -ForegroundColor Cyan
    $tasks = @(Get-AppTasks)
    if ($tasks.Count -eq 0) {
        Write-Host 'No "__APPUPPER__ *" tasks registered (register-tasks.ps1 (next to __APP__.exe)).' -ForegroundColor Red
    } else {
        $rows = @(foreach ($t in $tasks) {
                $i = Get-ScheduledTaskInfo -TaskName $t.TaskName
                [pscustomobject]@{
                    Task       = $t.TaskName
                    State      = $t.State
                    RunAs      = $t.Principal.UserId
                    LastRun    = if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime } else { '-' }
                    LastResult = Format-TaskResult $i.LastTaskResult
                    NextRun    = if ($i.NextRunTime) { $i.NextRunTime } else { '-' }
                }
            })
        $rows | Format-Table -AutoSize | Out-String -Width 220 | Write-Host
        $bad = @($rows | Where-Object { $_.LastResult -notin 'OK', 'running', 'never run' -or $_.State -eq 'Disabled' })
        if ($bad.Count -gt 0) { Write-Host ('Needs attention: ' + (($bad | ForEach-Object Task) -join ', ')) -ForegroundColor Yellow }
    }

    Write-Host '--- running __APP__ processes ---' -ForegroundColor Cyan
    $procs = @(Get-RunningApp)
    if ($procs.Count -eq 0) { Write-Host 'none' } else { $procs | Format-Table -AutoSize | Out-String -Width 220 | Write-Host }

    Write-Host ''
    Write-Host '--- last successful sync ---' -ForegroundColor Cyan
    $sf = Get-StateFile $exe
    if (Test-Path -LiteralPath $sf) {
        try {
            $st = Get-Content -LiteralPath $sf -Raw | ConvertFrom-Json
            foreach ($p in $st.PSObject.Properties) {
                Write-Host ("Job {0}: status {1} at {2}  {3}  ({4})" -f $p.Name, $p.Value.status, ([datetime]$p.Value.end), $p.Value.message, $p.Value.serviceId) -ForegroundColor Green
            }
        } catch { Write-Host "State file unreadable: $sf" -ForegroundColor Yellow }
    } else {
        Write-Host 'No successful sync recorded yet.' -ForegroundColor Yellow
    }

    Write-Host ''
    Write-Host '--- today''s log ---' -ForegroundColor Cyan
    $log = Get-TodayLog $exe
    if (-not (Test-Path -LiteralPath $log)) {
        Write-Host "No log file yet today ($log)."
    } else {
        $lines = @(Get-Content -LiteralPath $log)
        $parsed = @(foreach ($l in $lines) { try { $l | ConvertFrom-Json } catch { } })
        $ok = @($parsed | Where-Object { $_.PSObject.Properties.Name -contains 'status' -and [int]$_.status -eq 1 })
        $failed = @($parsed | Where-Object { $_.PSObject.Properties.Name -contains 'status' -and [int]$_.status -eq 0 })
        $warn = @($parsed | Where-Object { $_.level -eq 'WARN' })
        $err = @($parsed | Where-Object { $_.level -eq 'ERROR' })
        Write-Host ("File     : {0} ({1} lines)" -f $log, $lines.Count)
        Write-Host ("Attempts : {0} status 1 (OK), {1} status 0 (FAILED)" -f $ok.Count, $failed.Count)
        Write-Host ("Warnings : {0}   Errors: {1}" -f $warn.Count, $err.Count) `
            -ForegroundColor $(if ($err.Count -gt 0) { 'Red' } elseif ($warn.Count -gt 0) { 'Yellow' } else { 'Green' })
        $issues = @($lines | Where-Object { $_ -match '"level":"(WARN|ERROR)"' } | Select-Object -Last 15)
        if ($issues.Count -gt 0) {
            Write-Host ''
            Write-Host 'Last warnings and errors:'
            $issues | ForEach-Object { Write-LogLine $_ }
        }
    }
}

if (-not (Test-Admin)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Action', $Action)
    return
}

try {
    switch ($Action) {
        'Enable' { Invoke-Enable }
        'Disable' { Invoke-Disable }
        'Run' { Invoke-Run }
        'Health' { Invoke-Health }
        'Trial' { Invoke-Trial }
        'Check' { Invoke-Check }
        'Settings' { Invoke-Settings }
    }
} catch {
    Write-Host ''
    Write-Host ("ERROR: " + $_.Exception.Message) -ForegroundColor Red
}
Write-Host ''
Read-Host 'Press Enter to close'
