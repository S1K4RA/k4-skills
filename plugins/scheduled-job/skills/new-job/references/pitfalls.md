# Pitfalls learned building orgjob (Orange → HRGA, Dec 2026)

Data and matching
- **IDs stored differently on each side:** HRGA kept Orange `org_id`
  `0103010000` as `103010000  ` (leading zero dropped, trailing spaces). Only
  13 of 65 matched until both sides were normalised (trim spaces, drop
  leading zeros, compare case-insensitively). Check formats before writing rules.
- **An ID is not unique across companies:** 23 `org_id`s repeat in Orange, so
  the key had to be company + id.
- **Target IDs are not unique either:** 11 "OTHERS(...)" departments share
  `DEPT/000000000000000`. Address updates by ID plus another column.
- **Numbering is global across companies:** next `DIV/` / `DEPT/` number is
  the max of every company (E000's `DIV/...024` came after mml's `...022`).
- **Case on the write side:** HRGA `COMPANY_ID` is lowercase `mml`.
- **Expired source rows:** 52 of 114 were expired; ask whether to include.
- **Test data in production:** "CORPORATE SECRETARY testing" was a real
  Orange cost center name. Show it in the trial report and let the user decide.
- **A first run "updates" every matched row** when it fills a new column
  (COST_CENTER); say so before the first run.

SQL scripts
- `sp_addextendedproperty` failed with error 1088 on a login that could
  ALTER TABLE: don't depend on it; roll back by column name.
- `USE <db>;` at the top; SQL Server 2019 target; NOT NULL + DEFAULT fills
  existing rows; check for `INSERT ... VALUES` without a column list in apps
  that write the table.

Deployment and conversation
- **"Same as seinjob" means its deployed setup**, not its repo docs: seinjob
  was documented with secretKey/secrets.dat but deployed with the login
  inline in the DSN. Ask about deploy-time choices you can't read.
- Put scheduler registration at the top of the server folder, not under
  `deploy/`; produce a `publish/` folder that is copied as-is.
- Install folder may be `C:\` not `D:\`; ask.
- Service account: local, bare name, same style as the server's other jobs;
  the user may be IT and create it; give exact commands (domain and local
  variants), keep `New-LocalUser -Description` ≤ 48 characters.
- Changing the run frequency changes the catch-up period too.
- `secrets.dat` encryption is machine scope (DPAPI LOCAL_MACHINE): store logins
  from an Administrator prompt, then lock the file. No `runas`.

Working safely
- Never read, print, edit or search the user's secrets (live configs,
  secrets.dat, .env, credential files) or env variables. A masking filter can
  fail and print the passwords; this happened once. Read structures through a
  read-only DB connection; use placeholders in everything generated.
- A secrets hook (if installed) can block harmless commands whose TEXT
  mentions secret file names or DSN examples (commit messages, sed scripts).
  Reword or use the file-edit tools; never work around a real block.
