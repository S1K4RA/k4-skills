# Architecture of a generated job (seinjob → orgjob → skeleton)

## Layout

```
cmd/<app>/            CLI: run, trial, check, secret, version (main.go, commands.go, check_cmd.go)
internal/run          orchestrator (one run, below)
internal/jobs         Job interface + registry
internal/jobs/<pkg>/  the job: plan.go (rules, pure), job.go (reads/writes), plan_test.go
internal/config       <app>.json; the job's own settings are the "job" section (DecodeJob)
internal/runlog       error codes, status 0/1/2, file state (default) / run-log table (off)
internal/lock         sp_getapplock in the target database
internal/secret       config creds, DPAPI file (Windows), systemd CredDir (Linux), chain
internal/sqlsrv       DSN with login, error scrubbing (no values/logins in errors), columns
internal/window       WIB time, PeriodStart/PeriodLabel per Hourly/Daily/Weekly/Monthly
internal/{alert,retry,logx}
db/                   SQL scripts + rollbacks (idempotent)
server/               the server folder as deployed (Windows: register-tasks.ps1, tools\*.bat;
                      Linux: install.sh, <app>.service/.timer, tools/*.sh), SETUP.txt
build.sh              tests, builds for the server OS, assembles publish/<app>/
```

## One run

1. Load config (unknown keys are errors), open the daily log file, prune old logs.
2. **Catch-up check**: if the period (job.PeriodStart) already has a success
   with rows, exit 0 without touching any database (file state needs no
   connection; `--force` skips the check).
3. Per attempt (retry policy; DATA-001 and JOB-CFG-001 are not retried):
   connect target → take `sp_getapplock` `<app>:<job>` (no overlapping runs,
   trial included) → log status 2 → **Check** target columns → **Extract**
   source → begin tx → **Load** (lock tables, build plan from the current
   target, write) → commit → record success (status 1) → release lock.
4. Failure: roll back, log status 0 with code and Indonesian message, retry;
   after the last attempt one JOB-FAIL-001 alert (log, and mail if smtp).

Job contract (`internal/jobs/jobs.go`): Key, Code, Target, PeriodStart,
PeriodLabel, Check, Extract, Load, Plan; optional Describe for `check`.

## Rules live in plan.go

`BuildPlan(source, target) Plan` is pure: no database, no clock. That is what
makes the rules testable one by one, and why `trial --verbose` (Plan + Report)
shows exactly what a run will do. Load rebuilds the plan from the target it
just locked, so trial and run never disagree because of timing.

Patterns that proved right (orgjob):
- Load reads the target `WITH (TABLOCKX, HOLDLOCK)` inside the transaction
  when it computes new IDs (next number of a global sequence), so no other
  writer takes the same ID.
- Update rows addressed by more than the ID when IDs aren't unique (orgjob:
  `DEPARTMENT_ID` + stored Orange ID, because "OTHERS" rows share an ID).
- Parent before child in one plan (divisions, then departments that need the
  new division ID).
- Idempotent: a second plan on the result must be empty (test it).
- Never delete unless the user asks.

## Logging and catch-up

- File log `logs/<app>-YYYYMMDD.log` (JSON lines) with `status` 0/1/2; the
  tools color by it. State file `logs/<app>-state.json` holds the last success
  (catch-up without a database).
- Run-log table (seinjob style, `db/001_log_table.sql`): kept, off by default
  (`logTableEnabled`). NSTATUS uses the same 0 fail / 1 success / 2 running.
- `Result.Read` (source rows) is NTOTALDATA and what catch-up counts, so a run
  that found nothing to change still counts as done.

## Adapting

- **Second job in the same app**: add `internal/jobs/<pkg2>`, import it in
  main.go, give it its own Code, settings key, task entry / timer.
- **HTTP portal source (seinjob)**: replace Extract with a portal session +
  pager (login, relogin, per-request retry, redacted logging); see the
  report-sein-ahm repo (`internal/portal`, `internal/pager`) if available.
- **Another target engine** (PostgreSQL, MySQL): swap the driver, `sqlsrv`
  (DSN, Columns, error scrubbing) and `lock` (pg_advisory_lock / GET_LOCK);
  keep the rest.
- **Another language**: keep the same contract (plan/trial, one transaction,
  period catch-up, status 0/1/2 file log, lock, retries, scrubbed errors) and
  the same server folder and runbook.
