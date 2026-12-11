# scheduled-job

Skill `new-job`: builds a new scheduled data job the way seinjob
(report-sein-ahm) and orgjob were built.

Ask Claude for a new job ("a job that copies X from A to B every night", "a
new job like seinjob for the dealer prices") or run `/scheduled-job:new-job`.
Claude then:

1. **Interviews you:** what the job does, source and target, server OS
   (Windows or Linux), install folder, how often it runs (hourly / daily /
   weekly / monthly with catch-up days), the run-as account, how the
   database logins are kept (inline in the DSN like the deployed seinjob,
   encrypted with DPAPI or systemd credentials, or a credentials block), then
   the data rules once it has looked at the data.
2. **Scaffolds a git repo** from `skills/new-job/assets/skeleton` with
   `scripts/scaffold.py`: Go orchestrator (lock, retries, one transaction,
   catch-up per period, file log with status 0/1/2, alerts), the job package,
   the config with placeholders, `build.sh`, and the server folder (Windows:
   `register-tasks.ps1 -CreateAccount` and 7 `.bat` tools; Linux: `install.sh`,
   systemd service and timer, and 7 shell tools).
3. **Implements the rules** as pure, tested functions, plus SQL scripts with
   rollbacks.
4. **Verifies:** unit tests, an integration test against a throwaway SQL
   Server, and `./build.sh` → `publish/<app>/`.
5. **Writes the runbook and commits.**

It never reads or writes real passwords; it generates placeholders and tells
you where to put the logins.

Try the scaffold alone:

```bash
python3 skills/new-job/scripts/scaffold.py --help
```
