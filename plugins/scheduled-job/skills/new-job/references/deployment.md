# Deployment checklist and server pitfalls

The generated README has the runbook; this is what to check and explain.

## Deliverables (every job)

- [ ] `publish/<app>/` from `./build.sh 1.0.0`: the server folder as-is
      (binary, example config, README, SETUP.txt, db/, scheduler files, tools/).
      Source tree `server/` mirrors it, so nothing needed on the server is
      buried in a subfolder (the user asked exactly this of orgjob).
- [ ] README runbook filled: rules in plain words, logins, account, tools,
      tuning table, failure codes.
- [ ] SQL scripts with rollbacks, tested on a throwaway SQL Server.
- [ ] Git repo with commits; `publish/`, binaries, the live config and
      secrets.dat are git-ignored.

## Windows (Task Scheduler)

- **One command:** `register-tasks.ps1 -CreateAccount` creates the local
  run-as account if missing (never changes an existing one), grants "Log on
  as a batch job" with secedit (keeps holders like svc-seinjob), sets the
  folder ACL, registers the task, and locks `<app>.json` and `secrets.dat`.
  Without the switch it only registers and locks (domain accounts: create in
  AD first). Re-run after a password change, an exe move or a schedule change.
- **Account naming:** follow the server (svc-seinjob → svc-<app>). A bare
  name resolves to the local account; `$env:COMPUTERNAME\` is not needed.
- **`New-LocalUser -Description`** max 48 characters (orgjob hit 52).
- **Failure codes:** `0x80070569` no batch logon right; `0x8007052E`
  wrong/expired password. Neither alerts (the job never starts): say so.
- **Server timezone must be WIB** (the script refuses otherwise).
- **PowerShell 5.1 pitfalls:** keep .ps1/.bat ASCII with CRLF; under
  `$ErrorActionPreference='Stop'`, `& native.exe 2>&1` aborts on the first
  stderr line, so relax it around native calls; `Get-ADUser` needs RSAT (most
  servers use local accounts anyway).
- **Tools** (`tools\1..7*.bat` → `<app>-tools.ps1`, relaunch elevated): on,
  off(+stop), run now (live log), health, trial (report saved), check
  (settings + logins + tables), edit settings (backup + validate + restore).

## Linux (systemd)

- `sudo ./install.sh --create-user`: system user `svc-<app>` (nologin),
  `/opt/<app>` root:svc 750, `logs/` writable by the job, `<app>.json` 640,
  units installed; `--enable` starts the timer (or `tools/1-schedule-on.sh`).
- Timer `OnCalendar=... Asia/Jakarta`, `Persistent=true` (missed start runs
  later). Service is `Type=oneshot`, hardened (`ProtectSystem=strict`,
  `ReadWritePaths=<dir>/logs`).
- `install.sh` resets ownership on every run (root:svc, only `logs/` owned by
  the job). That matters because the folder is usually copied straight to
  `/opt/<app>`, possibly by a normal user, and root runs its scripts.
- Encrypted logins need **systemd 250+** (`install.sh` refuses older ones);
  otherwise use inline. `systemd-creds encrypt --name=source - /etc/credstore.encrypted/<app>-source.cred`
  reads the login line and the password line from stdin; the README's snippet
  takes them from hidden prompts, so they stay out of the history.
  `LoadCredentialEncrypted=` in the unit;
  the job reads `$CREDENTIALS_DIRECTORY`. The tools run trial/check through
  `systemd-run` with the same credentials, and "run now" starts the unit
  (or `<app>-force.service`).
- `journalctl -u <app>.service` explains a run that didn't start.

## First run order (both)

SQL scripts → copy publish folder → config from example + logins → account +
scheduler (one command) → check → back up target tables → trial (review the
report with the data owner) → run with force → trial again must show 0
changes → schedule on → health shows the next run.
