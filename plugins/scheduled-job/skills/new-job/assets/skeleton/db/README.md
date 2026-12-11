# SQL scripts

Scripts the DBA or operator runs in SSMS before the first run, in number order:
`010_...sql`, `020_...sql`, each with a `..._rollback.sql`.

Rules (lessons from orgjob):

- **Idempotent:** guard every change (`IF COL_LENGTH(...) IS NULL`,
  `IF OBJECT_ID(...) IS NULL`), so a second run changes nothing.
- **All or nothing:** `SET XACT_ABORT ON; BEGIN TRANSACTION; ... COMMIT;`
- **`USE <database>;` at the top**, then two-part names (`dbo.Table`), so the
  script doesn't depend on the session's default database.
- **Nothing that needs extra rights:** for example `sp_addextendedproperty`
  failed with error 1088 on a login that could still `ALTER TABLE`. A
  rollback drops the columns it added by name.
- **A new NOT NULL column gets a DEFAULT** (e.g. `GUID UNIQUEIDENTIFIER NOT
  NULL DEFAULT NEWID()`), which also fills every existing row in the same
  statement.
- **Check first** that no application inserts with `INSERT INTO t VALUES (...)`
  without a column list: adding a column breaks those.
- **Target the server's version.** Check it with `SELECT SERVERPROPERTY('ProductVersion')`
  (15.x = SQL Server 2019) and avoid newer syntax.

`001_log_table.sql` (the seinjob-style run-log table) is only needed when
`logTableEnabled` is true; the runbook says to skip it otherwise.
