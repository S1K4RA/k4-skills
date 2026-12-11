# __APP__: __DESCRIPTION__

**Schedule:** __SCHEDULE_TEXT__ (WIB), job `__JOB_KEY__`. Server: __OS_NAME__,
installed in `__INSTALL_DIR__`, runs as `__SVC_ACCOUNT__`.

## Rules (one run)

TODO(job): the business rules in plain words, one bullet per rule, with what
the run does to each kind of row (insert / update / skip / never delete). The
rules live in `internal/jobs/__JOB_PKG__/plan.go` and each one has a test.

Every run reads the source, locks the target, builds the plan and writes it in
**one transaction**. All of it is saved or none. A second run with unchanged
data writes nothing. `trial --verbose` prints the plan without writing.

## Design (same as report-sein-ahm / seinjob, orgjob)

```
cmd/__APP__            CLI: run, trial, check, secret, version
internal/run           orchestrator: catch-up check -> job lock -> check target ->
                       extract -> plan + write in one transaction; retries; one alert
internal/jobs          job contract + registry
internal/jobs/__JOB_PKG__   the job: plan.go = rules (pure, tested), job.go = reads/writes
internal/runlog        file-state run record (default) / run-log table (off)
internal/lock          sp_getapplock in the target database (no overlapping runs)
internal/secret        logins: config, DPAPI file (Windows), systemd credentials (Linux)
internal/{config,sqlsrv,alert,retry,logx,window}
db/                    SQL scripts (+ rollbacks)
server/                the server folder as deployed (scheduler, SETUP.txt, tools/)
```

**Logging: file only.** Every attempt is a line in `logs/__APP__-YYYYMMDD.log`
with `status` **0 = FAILED, 1 = SUCCESS, 2 = RUNNING**, the counts and the
message. The last success is kept in `logs/__APP__-state.json` for the
catch-up check (one success per period: __PERIOD_TEXT__). The seinjob-style
run-log table (`db/001_log_table.sql`) is in the code but **off**:
`"logTableEnabled": true` turns it on.

Error codes: `AUTH-001` login, `SRC-001` reading the source, `DATA-001` bad
source data, `DB-001` writing the target, `JOB-LOCK-001` another run is busy,
`JOB-CFG-001` settings/tables don't fit, `JOB-INT-001` interrupted.
`DATA-001` and `JOB-CFG-001` are not retried.

## Database logins

<!-- SECRETS:inline -->
**Inline in the DSN (the way report-sein-ahm is deployed).** In `__APP__.json`
replace the `<...>` placeholders in both `dsn` lines. In the `sqlserver://`
form, URL-encode `@ : / ? # %` in a password (`@` → `%40`); the
`server=...;` form takes them as they are, except `;`. The file then holds
passwords, so it's locked to Administrators/root + `__SVC_ACCOUNT__`
(the scheduler registration does it, see the runbook).
<!-- /SECRETS:inline -->
<!-- SECRETS:encrypted -->
**Encrypted.** Each `dsn` has no login; `"secretKey"` names the login.
<!-- WINDOWS -->
On Windows they're stored with DPAPI (machine scope) in `secrets.dat`, from an
**Administrator** PowerShell in `__INSTALL_DIR__`:

```powershell
.\__APP__.exe secret set --name source   # asks Username: and Password: (hidden)
.\__APP__.exe secret set --name target
.\__APP__.exe secret list                # keys and usernames only
```

`register-tasks.ps1` locks `secrets.dat` to Administrators + `__SVC_ACCOUNT__`.
Never copy `secrets.dat` to another server.
<!-- /WINDOWS -->
<!-- LINUX -->
On Linux they're systemd encrypted credentials (bound to this machine),
decrypted by systemd only for the job's service:

Needs **systemd 250 or newer** (`systemctl --version`; RHEL/Rocky 9, Ubuntu
22.04+, Debian 12+). On older systemd, use the inline style instead.

```bash
sudo -v
sudo install -d -m 700 /etc/credstore.encrypted
for k in source target; do
  read -rp  "$k login: " u
  read -rsp "$k password: " p; echo
  printf '%s\n%s\n' "$u" "$p" | sudo systemd-creds encrypt --name="$k" - "/etc/credstore.encrypted/__APP__-$k.cred"
done
unset u p
```

The password is typed at a hidden prompt, so it never reaches the shell
history or the process list. The service already has
`LoadCredentialEncrypted=source:...` and `target:...`. The tools run trial and
check through systemd with the same credentials.
<!-- /LINUX -->
<!-- /SECRETS:encrypted -->
<!-- SECRETS:config -->
**In the config's `credentials` block** (plain text, like seinjob's example):
`"credentials": {"source": {"username": "<login>", "password": "<password>"}, "target": {...}}`.
The file holds passwords, so it's locked to Administrators/root + `__SVC_ACCOUNT__`.
<!-- /SECRETS:config -->

`check` shows how each login is given (`inline in dsn`, `credential 'source'`)
and never the login itself.

## Operator tools
<!-- WINDOWS -->

`__INSTALL_DIR__\tools\` (double-click, opens as Administrator):

| File | What it does |
|---|---|
| `1 - Turn schedule ON.bat` | enables the task, shows the next run |
| `2 - Turn schedule OFF (stop).bat` | disables it, optionally stops a running job (rolled back) |
| `3 - Run the sync now.bat` | confirms force/start, runs, follows the log live (green = 1, red = 0) |
| `4 - Health check.bat` | version, WIB, task state/last result/next run, last success, today's warnings |
| `5 - Trial (show changes, save nothing).bat` | every planned change; saves `logs\trial-*.txt` |
| `6 - Check settings and databases.bat` | validates settings, tests both logins and the target tables |
| `7 - Edit settings.bat` | backup, Notepad, validate, offer to restore if invalid |
<!-- /WINDOWS -->
<!-- LINUX -->

`__INSTALL_DIR__/tools/` (run with sudo):

| Script | What it does |
|---|---|
| `1-schedule-on.sh` / `2-schedule-off.sh` | enable/disable the timer (off can stop a running job; rolled back) |
| `3-run-now.sh` | confirms force/start, starts the service, follows the log |
| `4-health.sh` | version, timer + next run, last result, last success, today's warnings |
| `5-trial.sh` | every planned change; saves `logs/trial-*.txt` |
| `6-check.sh` | validates settings, tests both logins and the target tables |
| `7-edit-settings.sh` | backup, `$EDITOR`, validate, offer to restore if invalid |
<!-- /LINUX -->

**Tuning** (edit settings, then check): `retry.maxAttempts` (3),
`retry.backoffMinutes` ([5, 15]), `lockWaitMinutes` (30), `logLevel`
(`info`/`debug`), `logRetentionDays` (90), `smtp` (alert mail), and the job's
own `job.*` settings.
<!-- WINDOWS -->
The **schedule** is `$Tasks` in `register-tasks.ps1`; run the script again
after a change (it updates the task in place).
<!-- /WINDOWS -->
<!-- LINUX -->
The **schedule** is `OnCalendar` in `/etc/systemd/system/__APP__.timer`; then
`sudo systemctl daemon-reload && sudo systemctl restart __APP__.timer`.
<!-- /LINUX -->

**Schedule vs period:** the scheduler fires on __SCHEDULE_TEXT__; the job
succeeds at most **__PERIOD_TEXT__**. A fire in a period that already
succeeded exits at once (`--force` runs anyway). Changing one usually means
changing the other: the period is `periodKind` in
`internal/jobs/__JOB_PKG__/job.go`.

## First deployment (runbook)

1. **SQL scripts** in `db/` on the target server, in number order (each has a
   rollback). Skip `001_log_table.sql` unless `logTableEnabled` is true. If
   the job needs no schema change, there is nothing else to run.
2. `./build.sh 1.0.0`, then copy `publish/__APP__/` to `__INSTALL_DIR__`, and
   `__APP__.example.json` to `__APP__.json` there. Fill in the logins (above).
<!-- WINDOWS -->
3. **Account, permissions and schedule, one command** (PowerShell as
   Administrator, in `__INSTALL_DIR__`):

   ```powershell
   $pw = Read-Host -AsSecureString 'Password for __SVC_ACCOUNT__'
   .\register-tasks.ps1 -ExePath __INSTALL_DIR__\__APP__.exe -RunAsUser '__SVC_ACCOUNT__' -RunAsPassword $pw -CreateAccount
   ```

   It creates the local account `__SVC_ACCOUNT__` if missing (never changes
   an existing one; at most 48 characters of description), grants "Log on as
   a batch job" while keeping existing holders, sets the folder permissions,
   registers the task and locks `__APP__.json`. For a **domain** account, create it
   in AD first and leave out `-CreateAccount`. Use the same naming style as
   the server's other jobs (for example `svc-seinjob` → `__SVC_ACCOUNT__`):
   `Get-ScheduledTask | Select TaskName, @{n='RunAs';e={$_.Principal.UserId}}`.
<!-- /WINDOWS -->
<!-- LINUX -->
3. **User, permissions and units** (as root, in `__INSTALL_DIR__`):

   ```bash
   sudo ./install.sh --create-user
   ```

   It creates the system user `__SVC_ACCOUNT__` (no login shell), sets
   `__INSTALL_DIR__` root:`__SVC_ACCOUNT__` 750, `logs/` writable by the job,
   `__APP__.json` 640, and installs the service and timer (not started yet).
<!-- /LINUX -->
<!-- WINDOWS -->
4. `tools\6 - Check settings and databases.bat` → all OK.
5. Back up the target tables the job writes.
6. `tools\5 - Trial (show changes, save nothing).bat` → review the saved
   report with the data owner.
7. `tools\3 - Run the sync now.bat` with Force = y → first run. Then the trial
   again: 0 changes.
8. `tools\1 - Turn schedule ON.bat`, then `tools\4 - Health check.bat` shows
   the next run.

Failures to know: `0x80070569` = no "Log on as a batch job" right;
`0x8007052E` = wrong or expired password (run `register-tasks.ps1` again
with the new one). Neither sends an alert, because the job never starts.
<!-- /WINDOWS -->
<!-- LINUX -->
4. `sudo tools/6-check.sh` → all OK.
5. Back up the target tables the job writes.
6. `sudo tools/5-trial.sh` → review the saved report with the data owner.
7. `sudo tools/3-run-now.sh` with Force = y → first run. Then the trial
   again: 0 changes.
8. `sudo tools/1-schedule-on.sh`, then `sudo tools/4-health.sh` shows the
   next run.

Failures to know: `journalctl -u __APP__.service` shows why a run didn't
start (user, permissions, credentials, systemd version).
<!-- /LINUX -->

## Development

- `go test ./...`: unit tests, no database.
- An integration test (`go test -tags integration`, `//go:build
  integration`) against a throwaway SQL Server container on localhost proves
  the SQL: the db/ scripts, locking, IDs, writes, and a second run that
  changes nothing.
- `./build.sh 1.0.0` → `publish/__APP__/`.
