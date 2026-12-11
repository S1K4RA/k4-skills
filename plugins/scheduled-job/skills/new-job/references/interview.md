# Interview: what to ask before generating anything

Ask in rounds with AskUserQuestion (up to 4 questions per call, each option
with a one-line consequence, the recommended one first). Skip a question the
user already answered or the conversation settles; never re-ask. Don't
generate code until rounds 1 to 3 are answered and the summary (end of this
file) is confirmed.

## Before round 1: learn from what exists (don't ask what you can read)

- **A sibling job named by the user** ("like seinjob", "same as orgjob"): read
  its repository (layout, config example, runbook, register-tasks.ps1). Its
  repo shows what is *documented*; the user means how it is *deployed*. List
  the deploy-time choices you can't read (how logins are stored in its live
  config, run-as account and its domain, install folder, schedule) and confirm
  them in round 2/3. Don't open its live config: it holds passwords.
- **Database structures and volumes**: read them yourself through a read-only
  connection (dbhub `execute_sql_*` / `search_objects_*` when configured):
  columns, keys, ID formats, row counts, how source and target line up. Only
  metadata and aggregate counts; never secret columns.

## Round 1: the job

1. **What it does, in one sentence**, and where data comes from and goes to.
   Source and target: engine (default SQL Server), server, database, tables;
   a portal/HTTP API source means the seinjob portal pattern (see
   architecture.md).
2. **Language.** Default **Go** (the skeleton). Another language only on
   request; then reuse the same design and checklist by hand.
3. **Project name and folder** (lowercase, e.g. `hrsync`; becomes the binary,
   the module, the task name prefix `HRSYNC` and the service account
   `svc-hrsync`). Default folder: next to the user's other projects.
4. **Job key** (kebab-case, e.g. `employee-sync`).

## Round 2: where and when it runs

1. **Server OS.**
   - Windows Server → Task Scheduler, `.bat` operator tools,
     `register-tasks.ps1 -CreateAccount`.
   - Linux → systemd service + timer, shell tools, `install.sh --create-user`.
   Also ask the server name and the install folder (Windows default
   `C:\<app>`, Linux `/opt/<app>`). orgjob's server used `C:\`, not `D:\`, so
   ask.
2. **How often it runs.** Options: every N hours / daily / weekly on days /
   monthly on days. Then the time in WIB. On Windows the server must be in
   UTC+7 (`register-tasks.ps1` checks it). On Linux the timer pins
   `Asia/Jakarta` itself. The answer sets two things:
   - the **schedule** (Task Scheduler entry / systemd OnCalendar)
   - the **period** the catch-up check uses: one success per hour/day/week/month,
     so a later fire in the same period does no double work.
   **With several days, ask which of these they mean:**
   - **every listed day syncs:** for example Mon and Thu both copy data, so
     the period is a day;
   - **later days are only catch-up:** for example seinjob's 1,2,3, where day
     1 runs and days 2-3 act only if day 1 failed or was missed, so the
     period is a week or month.

   The scaffold defaults to "each day syncs" for weekdays and "catch-up" for
   month days. `--period` overrides. A frequency change later means both the
   scheduler AND `periodKind` in the job (orgjob went monthly → daily and the
   period had to follow).
3. **Run-as account.** Local or domain? Match the naming of the server's
   other jobs (`svc-seinjob` → `svc-<app>`): on the server,
   `Get-ScheduledTask | Select TaskName, @{n='RunAs';e={$_.Principal.UserId}}`
   shows it; a bare name means a local account (no domain prefix needed).
   The user may be IT and create it themselves: give exact commands.

## Round 3: logins (secrets)

Ask which way the database logins are given; recommend by environment.
Explain the trade-off in the option text.

| Choice | How | Security | Fits |
|---|---|---|---|
| **inline** | login inside each DSN in `<app>.json` | plain text; protected only by the file ACL (Administrators/root + run-as account) | matches a deployed seinjob-style server; simplest |
| **encrypted** | Windows: DPAPI `secrets.dat` (machine scope) via `<app> secret set`; Linux: `systemd-creds` encrypted credentials (needs **systemd 250+**: RHEL/Rocky 9, Ubuntu 22.04+, Debian 12+; ask the distro, or have the user run `systemctl --version`) | encrypted at rest, decrypted only on that machine / for that service | "must be more secure"; audited servers |
| **config** | `credentials` block in `<app>.json` | plain text like inline, separate from the DSN | when DSNs are shared/templated |

Always: placeholders only in anything generated (`<source login>`), the
config file locked by the registration/install script, `check` prints how a
login is given, never the login. If the user asks you for a password or to
read their live config: don't; tell them where to type it.

## Round 4: data rules (after looking at the data)

Ask only what the data leaves open; show counts so the user decides with
facts ("only 13 of 65 IDs match", "52 of 114 rows are expired"):

- **Scope filter** (company, status): e.g. Orange `company_id = 'MPM2'` →
  HRGA `COMPANY_ID = 'mml'` (case matters on the write side).
- **Match key** and how it's stored on both sides (leading zeros, trailing
  spaces, case, uniqueness across companies).
- **On match**: update which columns, only when different? Skip if the same?
- **No match**: insert; with which ID? (next of a global sequence like
  `DEPT/000000000000081`; identity column; GUID).
- **Never delete?** (default yes: a row gone from the source keeps its last
  values).
- **Expired / inactive source rows**: include or skip.
- **Rows that must be skipped** (e.g. a department that is really its own
  division: same name and cost center).
- **Missing references** (no cost center → insert without division, or skip
  and log).
- **New columns** on the target (with a DEFAULT for NOT NULL; GUIDs for
  existing rows), audit columns (CREATE_BY/DATE, MODIF_BY/DATE).
- **Parent before child** (insert the division first, use its new ID for the
  department).
- **Duplicate/ambiguous data** → fail with DATA-001 (default) or pick a rule.

## Round 5: operations (defaults are fine; ask only if the user cares)

Retries (3 attempts, 5 then 15 minutes), lock wait 30 min, log retention 90
days, alert mail (SMTP host/to) or log only, run-log table (default off: file
log with status 0 fail / 1 success / 2 running), git remote for the new repo.

## Confirm before generating

Show one table: name, job key, purpose, source → target, OS + install folder,
schedule + period, run-as account, logins style, rules summary, repo folder.
Ask "Generate it like this?" Only then run the scaffold.
