<#
.SYNOPSIS
  Registers (or updates) the __APP__ Windows Task Scheduler task, and with
  -CreateAccount first sets up the local run-as account.
.DESCRIPTION
  Same mechanism as seinjob's register-tasks.ps1 (Task Scheduler COM API,
  TASK_CREATE_OR_UPDATE: re-running updates the task in place). Schedules:
    Daily        every day at Time
    Weekly       on Days (e.g. 'Monday','Thursday') at Time
    MonthlyDays  on DaysOfMonth (e.g. 25,26,27) at Time
    Hourly       every EveryHours hours, starting at Time
  "Do not start a new instance", a start missed while the server was off
  runs once it is back (StartWhenAvailable), Limited run level, the exe's
  directory as working directory. A second run in a period that already
  succeeded exits at once (the job's catch-up check), so retry days are free.

  -CreateAccount (local accounts only, e.g. __SVC_ACCOUNT__), safe to repeat:
    1. creates the local account if missing, with -RunAsPassword, "password
       never expires", "user cannot change password", no groups. An account
       that exists is left as it is (its password is NOT changed).
    2. grants it "Log on as a batch job" (secedit; existing holders kept).
    3. sets the install folder ACL: Administrators and SYSTEM full, the
       account read; the account may modify the logs folder.

  Every run locks __APP__.json (it may hold inline logins) and secrets.dat,
  when present, to Administrators (full) and the run-as account (read).
  Run elevated, in Windows PowerShell 5.1+.
.EXAMPLE
  $pw = Read-Host -AsSecureString 'Password for __SVC_ACCOUNT__'
  .\register-tasks.ps1 -ExePath __INSTALL_DIR__\__APP__.exe -RunAsUser '__SVC_ACCOUNT__' -RunAsPassword $pw -CreateAccount
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ExePath,
    [Parameter(Mandatory)][string]$RunAsUser,
    [Parameter(Mandatory)][System.Security.SecureString]$RunAsPassword,
    [switch]$CreateAccount
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# TUNING: change the schedule here and run this script again (times are WIB).
# LimitHours: maxAttempts x (lockWaitMinutes + work) + backoff, rounded up.
$Tasks = @(
    __TASK_ENTRY__
)

# Account description: New-LocalUser allows at most 48 characters.
$AccountDescription = '__ACCOUNT_DESC__'

$DayBits = @{ Sunday = 1; Monday = 2; Tuesday = 4; Wednesday = 8; Thursday = 16; Friday = 32; Saturday = 64 }

function Assert-TaskEntry([hashtable]$t) {
    foreach ($k in 'Name', 'Args', 'Schedule', 'Time', 'LimitHours') {
        if (-not $t.ContainsKey($k)) { throw "Task entry is missing '$k'" }
    }
    if ($t.Time -notmatch '^([01][0-9]|2[0-3]):[0-5][0-9]$') { throw "Task '$($t.Name)': Time must be HH:mm" }
    if (-not ($t.LimitHours -is [int]) -or $t.LimitHours -lt 1) { throw "Task '$($t.Name)': LimitHours must be a positive integer" }
    switch ($t.Schedule) {
        'Daily' { if ($t.LimitHours -gt 23) { throw "Task '$($t.Name)': a daily run must end before the next one (LimitHours 1-23)" } }
        'Weekly' {
            if (-not $t.ContainsKey('Days') -or @($t.Days).Count -eq 0) { throw "Task '$($t.Name)': Weekly needs Days" }
            foreach ($d in @($t.Days)) { if (-not $DayBits.ContainsKey($d)) { throw "Task '$($t.Name)': unknown day '$d'" } }
        }
        'MonthlyDays' {
            if (-not $t.ContainsKey('DaysOfMonth') -or @($t.DaysOfMonth).Count -eq 0) { throw "Task '$($t.Name)': MonthlyDays needs DaysOfMonth" }
            foreach ($d in @($t.DaysOfMonth)) { if (-not ($d -is [int]) -or $d -lt 1 -or $d -gt 31) { throw "Task '$($t.Name)': DaysOfMonth must be 1-31" } }
        }
        'Hourly' {
            if (-not $t.ContainsKey('EveryHours') -or -not ($t.EveryHours -is [int]) -or $t.EveryHours -lt 1 -or $t.EveryHours -gt 23) {
                throw "Task '$($t.Name)': Hourly needs EveryHours 1-23"
            }
            if ($t.LimitHours -ge $t.EveryHours -and $t.EveryHours -gt 1) { throw "Task '$($t.Name)': LimitHours must be below EveryHours" }
        }
        default { throw "Task '$($t.Name)': unknown Schedule '$($t.Schedule)' (Daily | Weekly | MonthlyDays | Hourly)" }
    }
}

function Describe-Schedule([hashtable]$t) {
    switch ($t.Schedule) {
        'Daily' { "every day at $($t.Time)" }
        'Weekly' { "every $(@($t.Days) -join ', ') at $($t.Time)" }
        'MonthlyDays' { "monthly on days $(@($t.DaysOfMonth) -join ', ') at $($t.Time)" }
        'Hourly' { "every $($t.EveryHours) hour(s) from $($t.Time)" }
    }
}

# Returns the local account name of $user ("svc", ".\svc", "THISHOST\svc"),
# or throws for a domain account.
function Get-LocalAccountName([string]$user) {
    if ($user -notmatch '\\') { return $user }
    $domain, $name = $user -split '\\', 2
    if ($domain -eq '.' -or $domain -ieq $env:COMPUTERNAME) { return $name }
    throw "-CreateAccount only creates LOCAL accounts. '$user' is a domain account: create it in Active Directory, then run this script without -CreateAccount."
}

function Initialize-LocalAccount([string]$name) {
    $existing = Get-LocalUser -Name $name -ErrorAction SilentlyContinue
    if ($existing) {
        if (-not $existing.Enabled) { throw "Local account '$name' exists but is disabled. Enable it (Enable-LocalUser) and run again." }
        Write-Host "Account '$name' exists: kept as it is (its password is not changed)."
        return
    }
    try {
        New-LocalUser -Name $name -Password $RunAsPassword -PasswordNeverExpires -UserMayNotChangePassword `
            -Description $AccountDescription | Out-Null
    } catch {
        throw "Could not create local account '$name': $($_.Exception.Message) (a password policy may require a longer or more complex password)"
    }
    Write-Host "Created local account '$name' (password never expires, user cannot change it, no groups)." -ForegroundColor Green
}

# Adds $sid to "Log on as a batch job" through secedit, keeping every
# account and group that already holds it.
function Grant-BatchLogonRight([string]$sid, [string]$name) {
    $tmp = Join-Path $env:TEMP ('__APP__-secpol-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        $export = Join-Path $tmp 'export.inf'
        & secedit.exe /export /cfg $export /areas USER_RIGHTS /quiet | Out-Null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $export)) { throw "secedit /export failed (exit $LASTEXITCODE)" }
        $current = @()
        $line = Select-String -LiteralPath $export -Pattern '^\s*SeBatchLogonRight\s*=' | Select-Object -First 1
        if ($line) {
            $current = @((($line.Line -split '=', 2)[1]).Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        }
        if (($current -contains "*$sid") -or ($current -contains $name)) {
            Write-Host "'$name' already has 'Log on as a batch job'."
            return
        }
        $cfg = Join-Path $tmp 'apply.inf'
        $lines = @(
            '[Unicode]', 'Unicode=yes',
            '[Version]', 'signature="$CHICAGO$"', 'Revision=1',
            '[Privilege Rights]', ('SeBatchLogonRight = ' + ((@($current) + "*$sid") -join ','))
        )
        Set-Content -LiteralPath $cfg -Value $lines -Encoding Unicode
        & secedit.exe /configure /db (Join-Path $tmp 'apply.sdb') /cfg $cfg /areas USER_RIGHTS /quiet | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "secedit /configure failed (exit $LASTEXITCODE)" }
        Write-Host "Granted 'Log on as a batch job' to '$name' (kept the $($current.Count) existing holder(s))." -ForegroundColor Green
        Write-Host '  On a domain-joined server a domain Group Policy can override this right; if the task later fails with 0x80070569, ask the GPO admins.'
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Set-InstallFolderAcl([string]$dir, [string]$account) {
    $full = (Resolve-Path -LiteralPath $dir).Path.TrimEnd('\')
    $root = [IO.Path]::GetPathRoot($full).TrimEnd('\')
    $windir = $env:windir.TrimEnd('\')
    if ($full -ieq $root -or $full -ieq $windir -or $full -like "$windir\*") {
        throw "Refusing to change permissions on '$full': put __APP__ in its own folder, e.g. __INSTALL_DIR__."
    }
    & icacls.exe $full /inheritance:r /grant:r 'BUILTIN\Administrators:(OI)(CI)F' 'NT AUTHORITY\SYSTEM:(OI)(CI)F' "${account}:(OI)(CI)RX" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $full (exit $LASTEXITCODE)" }
    $logs = Join-Path $full 'logs'
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    & icacls.exe $logs /grant "${account}:(OI)(CI)M" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $logs (exit $LASTEXITCODE)" }
    Write-Host "Folder permissions set: $full (Administrators/SYSTEM full, $account read), $logs ($account modify)." -ForegroundColor Green
}

# Locks a file holding logins to Administrators (full) and the run-as account (read).
function Protect-File([string]$path, [string]$account) {
    & icacls.exe $path /inheritance:r /grant:r 'BUILTIN\Administrators:F' "${account}:R" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $path (exit $LASTEXITCODE)" }
    Write-Host "Locked down ACL on $path"
}

function Register-JobTask([hashtable]$t, [string]$exe, [string]$dir) {
    $svc = New-Object -ComObject Schedule.Service
    $svc.Connect()
    $folder = $svc.GetFolder('\')
    $def = $svc.NewTask(0)

    $def.RegistrationInfo.Description = "__APP__ $($t.Args)"
    $def.Principal.RunLevel = 0                        # TASK_RUNLEVEL_LUA: Limited
    $def.Settings.Enabled = $true
    $def.Settings.MultipleInstances = 2                # TASK_INSTANCES_IGNORE_NEW
    $def.Settings.ExecutionTimeLimit = "PT$($t.LimitHours)H"
    $def.Settings.StartWhenAvailable = $true           # run a missed start once the server is back

    $today = (Get-Date).ToString('yyyy-MM-dd', [System.Globalization.CultureInfo]::InvariantCulture)
    switch ($t.Schedule) {
        'Daily' {
            $trigger = $def.Triggers.Create(2)         # TASK_TRIGGER_DAILY
            $trigger.DaysInterval = 1
        }
        'Hourly' {
            $trigger = $def.Triggers.Create(2)         # daily, repeated every EveryHours for a day
            $trigger.DaysInterval = 1
            $trigger.Repetition.Interval = "PT$($t.EveryHours)H"
            $trigger.Repetition.Duration = 'P1D'
        }
        'Weekly' {
            $trigger = $def.Triggers.Create(3)         # TASK_TRIGGER_WEEKLY
            $mask = 0
            foreach ($d in @($t.Days)) { $mask = $mask -bor $DayBits[$d] }
            $trigger.DaysOfWeek = $mask
            $trigger.WeeksInterval = 1
        }
        'MonthlyDays' {
            $trigger = $def.Triggers.Create(4)         # TASK_TRIGGER_MONTHLY
            $mask = 0
            foreach ($d in @($t.DaysOfMonth)) { $mask = $mask -bor (1 -shl ($d - 1)) }
            $trigger.DaysOfMonth = $mask
            $trigger.MonthsOfYear = 0xFFF              # every month
        }
    }
    $trigger.StartBoundary = "$($today)T$($t.Time):00"
    $trigger.Enabled = $true

    $action = $def.Actions.Create(0)                   # TASK_ACTION_EXEC
    $action.Path = $exe
    $action.Arguments = $t.Args
    $action.WorkingDirectory = $dir

    $plainPw = $null
    try {
        $plainPw = (New-Object System.Management.Automation.PSCredential($RunAsUser, $RunAsPassword)).GetNetworkCredential().Password
        # 6 = TASK_CREATE_OR_UPDATE, 1 = TASK_LOGON_PASSWORD
        $folder.RegisterTaskDefinition($t.Name, $def, 6, $RunAsUser, $plainPw, 1) | Out-Null
    } finally {
        $plainPw = $null
        Remove-Variable -Name plainPw -ErrorAction SilentlyContinue
    }
}

if ([TimeZoneInfo]::Local.BaseUtcOffset -ne [TimeSpan]::FromHours(7)) {
    throw "Host timezone must be WIB (UTC+7); task start times are WIB. Current: $([TimeZoneInfo]::Local.Id)"
}
if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { throw "ExePath not found: $ExePath" }
$ExePath = (Resolve-Path -LiteralPath $ExePath).Path
$workDir = Split-Path -Parent $ExePath

foreach ($t in $Tasks) { Assert-TaskEntry $t }

if ($CreateAccount) {
    Write-Host '--- account setup (-CreateAccount) ---' -ForegroundColor Cyan
    Initialize-LocalAccount (Get-LocalAccountName $RunAsUser)
}

try {
    $sid = (New-Object System.Security.Principal.NTAccount($RunAsUser)).Translate([System.Security.Principal.SecurityIdentifier]).Value
} catch {
    throw "RunAsUser '$RunAsUser' is not a known account on this host. Create it first (or add -CreateAccount for a local account), or use DOMAIN\user / $env:COMPUTERNAME\user."
}

if ($CreateAccount) {
    Grant-BatchLogonRight $sid $RunAsUser
    Set-InstallFolderAcl $workDir $RunAsUser
    Write-Host '--- register task ---' -ForegroundColor Cyan
}

foreach ($t in $Tasks) {
    Register-JobTask $t $ExePath $workDir
    Write-Host "Registered task '$($t.Name)' ($(Describe-Schedule $t) WIB, runs as $RunAsUser)" -ForegroundColor Green
}

$config = Join-Path $workDir '__APP__.json'
if (Test-Path -LiteralPath $config) {
    Protect-File $config $RunAsUser
} else {
    Write-Host '__APP__.json not found yet; create it from __APP__.example.json, then re-run this script to lock it down.' -ForegroundColor Yellow
}
$secrets = Join-Path $workDir 'secrets.dat'
if (Test-Path -LiteralPath $secrets) {
    Protect-File $secrets $RunAsUser
}
