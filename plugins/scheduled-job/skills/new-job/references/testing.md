# Testing a generated job

## Unit tests (always, no database)

- `plan_test.go`: one test per rule, cases shaped like the real data (leading
  zeros, trailing spaces, duplicates, the same ID in two companies, expired
  rows, missing references), plus idempotency (apply the plan, plan again:
  nothing left).
- The skeleton already tests config, period/schedule logic, CLI wiring, that
  `check` never prints a login, and the credential stores.

## Integration test against a throwaway SQL Server (before the first deploy)

Proves the SQL itself: the db/ scripts, locking, ID numbering, inserts and
updates, the matching quirks, and a second run that changes nothing.

```bash
open -a Docker   # macOS; wait until `docker ps` works
docker run -d --name <app>-mssql-test --platform linux/amd64 -e ACCEPT_EULA=Y \
  -e 'MSSQL_SA_PASSWORD=<throwaway test password>' -p 14333:1433 mcr.microsoft.com/mssql/server:2022-latest
# wait for "Recovery is complete" in docker logs, then:
<APP>_IT_DSN='sqlserver://sa:<pw>@localhost:14333?encrypt=disable' go test -tags integration -count=1 ./internal/jobs/<pkg>/
docker rm -f <app>-mssql-test
```

Write the test in Go (`//go:build integration`): it creates the databases and
tables with the **real structures** (read through dbhub: types, lengths,
nullability), loads a representative subset of rows (synthetic values shaped
like production), runs the db/ scripts (split on `GO` lines), then
Check/Extract/Plan/Load twice. Refuse any DSN that isn't localhost (the test
drops databases). Don't use `sqlcmd -P` (a secrets hook may block it, and the
password would land in the shell history).

Notes:
- Docker Desktop on macOS sometimes answers "500 Internal Server Error":
  quit it, wait ~10 s, reopen. Stop the container and Docker afterwards if you
  started them.
- The image is SQL Server 2022; the real server may be 2019
  (`SELECT SERVERPROPERTY('ProductVersion')`, 15.x): avoid 2022-only syntax.

## Server scripts

- Bash: `bash -n` every .sh.
- PowerShell: if `pwsh` exists, parse with
  `[System.Management.Automation.Language.Parser]::ParseFile`; otherwise check
  ASCII-only, CRLF, balanced braces/parens, and review the PS 5.1 pitfalls in
  deployment.md by hand. Say clearly that the scripts weren't run on Windows.

## Before reporting "done"

`go vet ./...`, `go test ./...`, `./build.sh 1.0.0` (lists the publish
folder), the scaffold left no `__PLACEHOLDER__`, and `grep -rn "TODO(job)"`
is empty.
