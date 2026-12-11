---
name: new-job
description: Create a new scheduled data job (a sync, pull, ETL or copy that runs on a schedule between databases or from an API into a database) as a Go project in the seinjob / orgjob design, with an up-front interview, a git repo, a publish folder ready to copy to the server, Windows .bat or Linux shell operator tools, a scheduler registration, safe login handling and a deployment runbook. Use this whenever the user wants a new job, batch, cron job, scheduled task, Task Scheduler or systemd timer job, a "sync from X to Y every night/month", or asks for something "like seinjob" or "like orgjob" or "like report-sein-ahm", even if they don't say "skill", "Go" or "scaffold".
---

# New scheduled job

Builds a production-ready scheduled job the way seinjob (report-sein-ahm) and
orgjob were built: Go by default, rules as pure tested functions, plan/trial
before any write, one transaction per run, a period-based catch-up check, file
log with status 0 = fail / 1 = success / 2 = running, a job lock, retries and
alerts, then a `publish/` folder, operator tools for the server's OS, and a
runbook a server operator can follow.

The deterministic part (project layout, orchestrator, scheduler files, tools,
build script) comes from `assets/skeleton/` through `scripts/scaffold.py`, so
every job starts from code that already ran against SQL Server. Your work is
the interview, the data rules, the SQL scripts and the deployment notes.

## Ground rules (why they matter)

- **Never look up, print, edit or search secrets**: live configs with logins,
  `secrets.dat`, `.env`, credential files, environment variables. A masking
  filter failed once and printed two passwords into a session. Read database
  *structures* through a read-only connection (dbhub tools if configured);
  generate *placeholders* (`<source login>`); tell the user where to type the
  real values.
- **"Like X" means how X is deployed**, not only its repo docs. Read the repo,
  then ask about deploy-time choices you can't read (login style, run-as
  account, install folder). orgjob first got this wrong.
- **Show facts before asking rules**: counts and samples of IDs (not secrets)
  make data questions answerable ("only 13 of 65 IDs match").
- **Nothing touches a real server without the user**: you build, test locally
  and write the runbook; the user (often IT) runs the scripts.

## Workflow

Track these steps as a todo list.

1. **Interview.** Read `references/interview.md` and follow its rounds with
   AskUserQuestion: the job and its data → OS, schedule and run-as account →
   logins (inline / encrypted / config, with the security trade-off) → data
   rules (after looking at the data) → operations. Skip what's already
   answered. End with the confirmation table and wait for "yes".

2. **Scaffold the repo.**

   ```bash
   python3 <skill-dir>/scripts/scaffold.py --target <dir> --app <name> --job <key> \
     --description "<one line>" --os windows|linux --schedule "<spec>" \
     --secrets inline|encrypted|config --source-host <h> --source-db <db> \
     --target-host <h> --target-db <db> [--install-dir <path>] [--svc <account>] --git
   ```

   Schedules: `"daily 02:00"`, `"weekly Mon,Thu 03:00"`,
   `"monthly 25,26,27 06:00"`, `"hourly 6 00:00"`.

   **Schedule vs period:** the schedule is when the OS fires the job. The
   period is "one success per ...": a fire in a period that already succeeded
   exits at once. Defaults: daily → day, hourly → hour, one weekday → week,
   **several weekdays → day (each listed day syncs)**, monthly days → month
   from the first day (later days are only catch-up days, seinjob's 1,2,3).
   If the user's answer differs (each monthly day must sync, or extra weekdays
   are only catch-up), pass `--period daily|weekly|monthly|hourly`. Read the
   scaffold's "period:" line back to the user.

   Then run `go mod tidy && go test ./...` in the new repo. It must pass
   before you change anything.

3. **Understand the data** (read-only): structures, keys, ID formats, row
   counts, how source and target line up, quirks (leading zeros, trailing
   spaces, IDs shared across companies, global numbering, expired rows).
   `references/pitfalls.md` lists what bit orgjob. Ask round-4 questions now.

4. **Implement the job** in `internal/jobs/<pkg>/`, replacing the example:
   - `plan.go`: the rules as `BuildPlan(source, target) Plan`, pure. One test
     per rule in `plan_test.go`, plus "plan twice = no changes".
   - `job.go`: Settings (the config's `job` section, unknown keys rejected),
     Check (columns the job writes exist), Extract (read only), Load (lock the
     target tables, rebuild the plan, write; parent rows before children; IDs
     from the locked table), Plan/Report for trial, Describe for check.
   - `db/0NN_*.sql` + rollbacks for any new columns/tables (rules in
     `db/README.md`: idempotent, `USE <db>`, XACT_ABORT, SQL Server 2019 safe,
     no extended properties).
   - Errors carry codes and never row values or logins.
   - Keep `<app>.example.json`'s `job` section in step with Settings (real
     table and column names, placeholders for logins). The CLI tests read
     their job settings from it.
   - Edit Go files with the file-edit tools, not shell heredocs or `sed`. A
     secrets hook, if installed, may block a shell command whose text merely
     looks like a secret, such as `c.Key` or `os.Getenv`.
   See `references/architecture.md` for the contract and proven patterns.

5. **Verify** (`references/testing.md`): unit tests; an integration test
   against a throwaway SQL Server with the real structures (when Docker is
   available); `bash -n` / PowerShell checks for server scripts;
   `./build.sh 1.0.0` produces `publish/<app>/`; no `TODO(job)` left.
   Report honestly what was and wasn't run (for example, PowerShell not run
   on a real Windows host).

6. **Deployment notes.** Fill the README: rules in plain words, the runbook
   (already OS- and login-specific from the scaffold), tuning, failure codes.
   Walk the user through `references/deployment.md`'s first-run order, and
   point out what the first run will change (renames, inserts, filled columns)
   before they run it.

7. **Commit** in the new repo with conventional messages (`feat:`, `docs:`,
   `build:`), excluding binaries, `publish/`, the live config and key files
   (the scaffold's .gitignore covers them). Offer to add a remote and push.

## Finish with

A short summary: what the job does per run, schedule and period, login style,
the commands the operator runs on the server (in order), what was tested and
what wasn't, and the repo/commit.
