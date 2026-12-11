// Package run is the job orchestrator, modelled on seinjob's: it owns every
// attempt's lifecycle (stale sweep, job lock, run-log row, extract, atomic
// load), retries under the configured policy, and alerts once when the
// attempts run out.
package run

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"log/slog"
	"time"

	"__APP__/internal/alert"
	"__APP__/internal/config"
	"__APP__/internal/jobs"
	"__APP__/internal/lock"
	"__APP__/internal/retry"
	"__APP__/internal/runlog"
	"__APP__/internal/sqlsrv"
	"__APP__/internal/window"
)

// cleanupTimeout bounds the bookkeeping after an attempt (recording FAILED,
// releasing the lock), which runs detached from the run's context so it
// still happens after an interrupt.
const cleanupTimeout = 30 * time.Second

// Deps is everything the orchestrator needs. Now, Sleep and Log may be nil.
type Deps struct {
	Source *sql.DB // where the job reads
	Target *sql.DB // MPMAX server: target table, run log, lock
	// RunLog is the run-log table (runlog.Log) or, while the table is
	// disabled, the state file (runlog.FileState).
	RunLog  runlog.Recorder
	Alerter alert.Alerter
	Cfg     config.Config
	Log     *slog.Logger
	Now     func() time.Time
	Sleep   func(context.Context, time.Duration) error
	// Force skips the catch-up check (__APP__ run --force).
	Force bool
}

func withDefaults(d Deps) Deps {
	if d.Now == nil {
		d.Now = time.Now
	}
	if d.Sleep == nil {
		d.Sleep = sleepContext
	}
	if d.Log == nil {
		d.Log = slog.New(slog.DiscardHandler)
	}
	if d.Alerter == nil {
		d.Alerter = alert.NewLog(d.Log)
	}
	return d
}

func sleepContext(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

// Job runs j and reports whether it ended in SUCCESS (or was skipped by the
// catch-up check). When the attempts run out it sends exactly one alert; an
// interrupted run sends none.
func Job(ctx context.Context, d Deps, j jobs.Job) bool {
	d = withDefaults(d)
	start := d.Now()
	period := j.PeriodStart(start)
	if alreadySucceeded(ctx, d, j, period) {
		return true
	}
	a := &attempter{d: d, j: j, period: j.PeriodLabel(period), log: d.Log.With("job", j.Key())}
	var lastSID string
	var lastErr error
	n, err := retry.Do(ctx, policy(d.Cfg), d.Sleep, func(ctx context.Context, n int) error {
		sid, err := a.run(ctx, n)
		if sid != "" {
			lastSID = sid
		}
		lastErr = err
		return err
	})
	if err == nil {
		return true
	}
	if ctx.Err() != nil {
		d.Log.Warn("run interrupted; no alert sent", "job", j.Key(), "attempts", n,
			"last_code", string(runlog.CodeOf(lastErr)), "last_service_id", lastSID)
		return false
	}
	al := alert.Alert{JobKey: j.Key(), Attempts: n, LastCode: runlog.CodeOf(lastErr), LastServiceID: lastSID}
	actx, cancel := context.WithTimeout(ctx, cleanupTimeout)
	defer cancel()
	if aerr := d.Alerter.Send(actx, al); aerr != nil {
		d.Log.Error("alert delivery failed", "job", j.Key(), "error", aerr.Error())
	}
	return false
}

// alreadySucceeded is the catch-up check: true when the log has a SUCCESS
// with rows for j since the start of the current period. It fails open: when the check
// cannot be made it logs a WARN and the job runs.
func alreadySucceeded(ctx context.Context, d Deps, j jobs.Job, period time.Time) bool {
	if d.Force {
		return false
	}
	since := period.In(window.Location).Format(time.DateTime)
	var c *sql.Conn // only the run-log table needs one; the state file does not
	if nc, ok := d.RunLog.(interface{ NeedsConn() bool }); !ok || nc.NeedsConn() {
		var err error
		if c, err = d.Target.Conn(ctx); err != nil {
			d.Log.Warn("catch-up check failed; running the job", "job", j.Key(), "since", since,
				"error", sqlsrv.DBError(runlog.CodeDB, err, "get database connection failed").Error())
			return false
		}
		defer c.Close()
	}
	hit, err := d.RunLog.HasSuccessWithRows(ctx, c, j.Code(), period)
	if err != nil {
		d.Log.Warn("catch-up check failed; running the job", "job", j.Key(), "since", since,
			"error", sqlsrv.DBError(runlog.CodeDB, err, "catch-up query failed").Error())
		return false
	}
	if hit {
		d.Log.Info("already succeeded this period; skipped", "job", j.Key(), "since", since)
	}
	return hit
}

func policy(cfg config.Config) retry.Policy {
	p := retry.Policy{MaxAttempts: cfg.Retry.MaxAttempts}
	for _, m := range cfg.Retry.BackoffMinutes {
		p.Backoff = append(p.Backoff, time.Duration(m)*time.Minute)
	}
	return p
}

type attempter struct {
	d      Deps
	j      jobs.Job
	period string
	log    *slog.Logger
}

// run is one attempt: stale sweep, lock, RUNNING row, then work. A failure
// after the row exists marks it FAILED, on the attempt's connection while it
// is usable, else on a fresh one. It returns the attempt's VSERVICEID when
// its log row is known to exist.
func (a *attempter) run(ctx context.Context, n int) (string, error) {
	c, err := a.d.Target.Conn(ctx)
	if err != nil {
		err = sqlsrv.DBError(runlog.CodeDB, err, "get target connection failed")
		if ctx.Err() == nil {
			a.log.Warn("attempt failed", "status", runlog.StatusFailed, "attempt", n, "code", string(runlog.CodeOf(err)), "error", err.Error())
		}
		return "", err
	}
	conn := &attemptConn{c: c}
	defer conn.close()

	swept, err := a.d.RunLog.SweepStale(ctx, c, a.d.Now(), time.Duration(a.d.Cfg.StaleRunningHours)*time.Hour)
	if err != nil {
		if ctxDone(ctx, err) {
			conn.discard()
		}
		err = sqlsrv.DBError(runlog.CodeDB, err, "stale sweep failed")
		a.log.Warn("attempt failed", "status", runlog.StatusFailed, "attempt", n, "code", string(runlog.CodeOf(err)), "error", err.Error())
		return "", err
	}
	a.log.Info("stale sweep done", "marked_failed", swept)

	at := a.newAttempt(n)
	key := lock.Key(a.j.Key())
	release, err := lock.Acquire(ctx, c, a.d.Cfg.LockDatabase, key, time.Duration(a.d.Cfg.LockWaitMinutes)*time.Minute)
	if err != nil {
		conn.discard() // the lock may still have been granted to c's session
		a.logFailed(at, err)
		if a.recordOnFreshConn(ctx, at, err, true) {
			return at.ServiceID, err
		}
		return "", err
	}

	if err := a.d.RunLog.Start(ctx, c, at); err != nil {
		err = sqlsrv.DBError(runlog.CodeDB, err, "insert run-log row failed")
		a.logFailed(at, err)
		if ctxDone(ctx, err) {
			conn.discard()
			if a.recordOnFreshConn(ctx, at, err, false) {
				return at.ServiceID, err
			}
			return "", err
		}
		a.release(ctx, release, conn)
		return "", err
	}
	a.log.Info("attempt started", "status", runlog.StatusRunning, "service_id", at.ServiceID, "attempt", n, "period", a.period)

	res, err := a.work(ctx, c, at)
	if err == nil {
		a.release(ctx, release, conn)
		a.log.Info("attempt succeeded", "status", runlog.StatusSuccess, "service_id", at.ServiceID, "attempt", n,
			"read", res.Read, "inserted", res.Inserted, "updated", res.Updated,
			"message", runlog.SuccessMessage(a.period, res.Total(), res.Inserted, res.Updated))
		return at.ServiceID, nil
	}
	a.logFailed(at, err)
	if ctxDone(ctx, err) {
		conn.discard()
		a.recordOnFreshConn(ctx, at, err, false)
	} else if a.failOnConn(ctx, conn, at, err) {
		a.release(ctx, release, conn)
	}
	return at.ServiceID, err
}

// work checks the target, extracts the source rows, then loads them and
// marks the attempt SUCCESS in one transaction.
func (a *attempter) work(ctx context.Context, c *sql.Conn, at runlog.Attempt) (jobs.Result, error) {
	if err := a.j.Check(ctx, a.d.Target); err != nil {
		return jobs.Result{}, classify(a.j.Key(), err)
	}
	b, err := a.j.Extract(ctx, a.d.Source)
	if err != nil {
		return jobs.Result{}, classify(a.j.Key(), err)
	}
	a.log.Info("source rows read", "service_id", at.ServiceID, "rows", b.Len())

	tx, err := c.BeginTx(ctx, nil)
	if err != nil {
		return jobs.Result{}, sqlsrv.DBError(runlog.CodeDB, err, "begin load transaction failed")
	}
	res, err := a.j.Load(ctx, tx, b, jobs.LoadContext{ServiceID: at.ServiceID, PulledAt: at.Start, Log: a.log})
	if err == nil {
		msg := runlog.SuccessMessage(a.period, res.Total(), res.Inserted, res.Updated)
		if err = a.d.RunLog.SucceedTx(ctx, tx, at.ServiceID, a.d.Now(), res.Total(), msg); err != nil {
			err = sqlsrv.DBError(runlog.CodeDB, err, "mark attempt SUCCESS failed")
		}
	}
	if err != nil {
		_ = tx.Rollback()
		return jobs.Result{}, classify(a.j.Key(), err)
	}
	if err := tx.Commit(); err != nil {
		_ = tx.Rollback()
		return jobs.Result{}, sqlsrv.DBError(runlog.CodeDB, err, "commit load failed")
	}
	// The data is committed: a failed state write only weakens the catch-up
	// check (the next scheduled day runs again, which the upsert makes safe).
	msg := runlog.SuccessMessage(a.period, res.Total(), res.Inserted, res.Updated)
	if err := a.d.RunLog.Committed(a.j.Code(), at.ServiceID, a.d.Now(), res.Total(), msg); err != nil {
		a.log.Warn("record success in state file failed", "service_id", at.ServiceID, "error", err.Error())
	}
	return res, nil
}

// classify keeps classified and context errors; any other error may carry
// row values, so only a fixed text is recorded.
func classify(key string, err error) error {
	var re *runlog.Error
	if errors.As(err, &re) || errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	return runlog.Errorf(runlog.CodeFail, "job %s returned an unclassified error (%T)", key, err)
}

func (a *attempter) newAttempt(n int) runlog.Attempt {
	start := a.d.Now()
	return runlog.Attempt{
		Job:       a.j.Code(),
		Attempt:   n,
		ServiceID: runlog.ServiceID(a.j.Code(), start, n),
		Start:     start,
		TableName: a.j.Target(),
	}
}

func (a *attempter) logFailed(at runlog.Attempt, err error) {
	a.log.Warn("attempt failed", "status", runlog.StatusFailed, "service_id", at.ServiceID, "attempt", at.Attempt,
		"code", string(runlog.CodeOf(err)), "error", err.Error(), "message", runlog.UserMessage(runlog.CodeOf(err)))
}

// failOnConn marks at FAILED on the attempt's connection and reports whether
// that connection is still usable. A broken session is discarded and the
// failure recorded on a fresh connection.
func (a *attempter) failOnConn(ctx context.Context, conn *attemptConn, at runlog.Attempt, cause error) bool {
	cctx, cancel := cleanupContext(ctx)
	defer cancel()
	ferr := a.d.RunLog.Fail(cctx, conn.c, at.ServiceID, a.d.Now(), recordedCause(ctx, cause))
	switch {
	case ferr == nil:
		return true
	case errors.Is(ferr, runlog.ErrNotRunning):
		a.log.Error("record failed attempt", "service_id", at.ServiceID, "error", ferr.Error())
		return true
	}
	a.log.Warn("record failed attempt on attempt connection failed; using a fresh connection", "service_id", at.ServiceID)
	conn.discard()
	a.recordOnFreshConn(ctx, at, cause, false)
	return false
}

// recordOnFreshConn marks at FAILED on a new connection, first inserting its
// RUNNING row when insert is set. It reports whether the row exists after.
func (a *attempter) recordOnFreshConn(ctx context.Context, at runlog.Attempt, cause error, insert bool) bool {
	cctx, cancel := cleanupContext(ctx)
	defer cancel()
	c, err := a.d.Target.Conn(cctx)
	if err != nil {
		a.log.Error("record failed attempt: no database connection", "service_id", at.ServiceID)
		return false
	}
	conn := &attemptConn{c: c}
	defer conn.close()
	if insert {
		if err := a.d.RunLog.Start(cctx, c, at); err != nil {
			a.log.Error("record failed attempt: insert run-log row", "service_id", at.ServiceID,
				"error", sqlsrv.DBError(runlog.CodeDB, err, "insert failed").Error())
			return false
		}
	}
	if err := a.d.RunLog.Fail(cctx, c, at.ServiceID, a.d.Now(), recordedCause(ctx, cause)); err != nil {
		a.log.Error("record failed attempt", "service_id", at.ServiceID, "error", err.Error())
		return insert
	}
	return true
}

// recordedCause is JOB-INT-001 once the run's context has ended, else cause.
func recordedCause(runCtx context.Context, cause error) error {
	if runCtx.Err() != nil {
		return runlog.Errorf(runlog.CodeInterrupted, "run interrupted")
	}
	return cause
}

func (a *attempter) release(ctx context.Context, release func(context.Context) error, conn *attemptConn) {
	cctx, cancel := cleanupContext(ctx)
	defer cancel()
	if err := release(cctx); err != nil {
		a.log.Warn("release job lock; discarding connection", "error", err.Error())
		conn.discard()
	}
}

func cleanupContext(ctx context.Context) (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.WithoutCancel(ctx), cleanupTimeout)
}

func ctxDone(ctx context.Context, err error) bool {
	return ctx.Err() != nil || errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded)
}

// attemptConn is a *sql.Conn that is either returned to the pool or
// discarded, exactly once.
type attemptConn struct {
	c    *sql.Conn
	done bool
}

func (ac *attemptConn) close() {
	if !ac.done {
		ac.done = true
		_ = ac.c.Close()
	}
}

// discard ends the server session instead of pooling it, which frees any
// session-owned application lock and half-finished request state.
func (ac *attemptConn) discard() {
	if !ac.done {
		ac.done = true
		_ = ac.c.Raw(func(any) error { return driver.ErrBadConn })
		_ = ac.c.Close()
	}
}

// Trial checks the job without saving anything: it takes the job lock
// without waiting (JOB-LOCK-001 when a run holds it), checks the target,
// extracts the source rows and returns the job's plan: what a run would
// insert, update and skip. No run-log row, no write.
func Trial(ctx context.Context, d Deps, j jobs.Job, verbose bool) (string, error) {
	d = withDefaults(d)
	c, err := d.Target.Conn(ctx)
	if err != nil {
		return "", sqlsrv.DBError(runlog.CodeDB, err, "get target connection failed")
	}
	conn := &attemptConn{c: c}
	defer conn.close()
	release, err := lock.Acquire(ctx, c, d.Cfg.LockDatabase, lock.Key(j.Key()), 0)
	if err != nil {
		conn.discard()
		return "", err
	}
	a := &attempter{d: d, j: j, log: d.Log}
	defer a.release(ctx, release, conn)
	if err := j.Check(ctx, d.Target); err != nil {
		return "", err
	}
	b, err := j.Extract(ctx, d.Source)
	if err != nil {
		return "", err
	}
	return j.Plan(ctx, d.Target, b, verbose)
}
