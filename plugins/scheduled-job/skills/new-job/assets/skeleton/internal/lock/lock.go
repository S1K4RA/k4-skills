// Package lock holds the SQL Server application lock that keeps two runs of
// the same job (scheduled, manual, trial) from overlapping.
package lock

import (
	"context"
	"database/sql"
	"math"
	"regexp"
	"time"

	"__APP__/internal/runlog"
)

// Application-lock resources are scoped to a database. The procedures are
// called database-qualified (<db>.sys.sp_getapplock runs in <db>), so every
// acquirer uses the same database whatever the connection's current one is.
var dbRe = regexp.MustCompile(`^[A-Za-z0-9_]+$`)

// Key returns the lock resource for a job: "__APP__:<jobkey>".
func Key(jobKey string) string { return "__APP__:" + jobKey }

// Acquire takes an exclusive, session-owned application lock on key in
// database db, waiting at most wait (0 or negative: do not wait). The lock
// belongs to c's session: release must run on c before c goes back to the
// pool; closing the session also frees it.
//
// A negative sp_getapplock result gives JOB-LOCK-001; failing to run the
// call gives DB-001. If ctx ends during Acquire or release, the caller must
// discard c.
func Acquire(ctx context.Context, c *sql.Conn, db, key string, wait time.Duration) (release func(context.Context) error, err error) {
	if !dbRe.MatchString(db) {
		return nil, runlog.Errorf(runlog.CodeConfig, "invalid lock database %q", db)
	}
	acquireSQL := "DECLARE @r int; EXEC @r = " + db + ".sys.sp_getapplock @Resource = @p1, @LockMode = 'Exclusive', " +
		"@LockOwner = 'Session', @LockTimeout = @p2; SELECT @r;"
	releaseSQL := "DECLARE @r int; EXEC @r = " + db + ".sys.sp_releaseapplock @Resource = @p1, @LockOwner = 'Session'; SELECT @r;"

	var r int
	if err := c.QueryRowContext(ctx, acquireSQL, key, timeoutMillis(wait)).Scan(&r); err != nil {
		return nil, runlog.Errorf(runlog.CodeDB, "acquire lock %s: %v", key, err)
	}
	if err := acquireResult(key, r); err != nil {
		return nil, err
	}
	released := false
	return func(ctx context.Context) error {
		if released {
			return nil
		}
		var r int
		if err := c.QueryRowContext(ctx, releaseSQL, key).Scan(&r); err != nil {
			return runlog.Errorf(runlog.CodeDB, "release lock %s: %v", key, err)
		}
		if r < 0 {
			return runlog.Errorf(runlog.CodeLock, "sp_releaseapplock %s returned %d", key, r)
		}
		released = true
		return nil
	}, nil
}

func acquireResult(key string, r int) error {
	if r >= 0 {
		return nil
	}
	why := "call error"
	switch r {
	case -1:
		why = "timed out"
	case -2:
		why = "cancelled"
	case -3:
		why = "deadlock victim"
	}
	return runlog.Errorf(runlog.CodeLock, "lock %s not acquired: sp_getapplock returned %d (%s)", key, r, why)
}

// timeoutMillis converts wait to @LockTimeout. Negative waits become 0:
// sp_getapplock reads -1 as "wait forever".
func timeoutMillis(wait time.Duration) int64 {
	if wait <= 0 {
		return 0
	}
	ms := wait.Milliseconds()
	if ms > math.MaxInt32 {
		return math.MaxInt32
	}
	return ms
}
