package runlog

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"__APP__/internal/window"
)

// NSTATUS values, used in the run-log table and as "status" in the log file.
const (
	StatusFailed  = 0
	StatusSuccess = 1
	StatusRunning = 2
)

const (
	statusFailed  = StatusFailed
	statusSuccess = StatusSuccess
	statusRunning = StatusRunning
)

// Recorder keeps the run log. Log (the run-log table) and FileState (the
// default: a state file next to the log files, the table being disabled)
// implement it.
type Recorder interface {
	SweepStale(ctx context.Context, c *sql.Conn, now time.Time, olderThan time.Duration) (int64, error)
	Start(ctx context.Context, c *sql.Conn, a Attempt) error
	Fail(ctx context.Context, c *sql.Conn, serviceID string, end time.Time, err error) error
	// SucceedTx runs inside the load transaction.
	SucceedTx(ctx context.Context, tx *sql.Tx, serviceID string, end time.Time, total int, message string) error
	// Committed runs after the load transaction committed.
	Committed(job uint8, serviceID string, end time.Time, total int, message string) error
	HasSuccessWithRows(ctx context.Context, c *sql.Conn, job uint8, since time.Time) (bool, error)
}

const maxErrorBytes = 2000 // VERRORMESSAGE VARCHAR(2000)

var tableRe = regexp.MustCompile(`^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+){0,2}$`)

// Log is the run-log table of the job (db/001_log_table.sql). Table is the
// fully qualified name; it is the only identifier that enters SQL text, and
// it is validated by New.
type Log struct{ table string }

// New returns the Log for table, or an error when table is not a plain
// one-to-three part identifier.
func New(table string) (Log, error) {
	if !tableRe.MatchString(table) {
		return Log{}, fmt.Errorf("runlog: invalid log table name %q", table)
	}
	return Log{table: table}, nil
}

// Table returns the log table name.
func (l Log) Table() string { return l.table }

// ServiceID builds "ORG-<job>-<yyyyMMddTHHmmss>-<attempt>" with the timestamp
// in WIB.
func ServiceID(job uint8, start time.Time, attempt int) string {
	return fmt.Sprintf("ORG-%d-%s-%d", job, start.In(window.Location).Format("20060102T150405"), attempt)
}

// Attempt describes one attempt of a job.
type Attempt struct {
	Job       uint8
	Attempt   int
	ServiceID string
	Start     time.Time
	TableName string // target table (VTABLENAME); may be empty
}

// WallWIB returns a time whose UTC wall clock equals t's WIB wall clock.
//
// All DATETIME2 columns store WIB wall-clock time. go-mssqldb binds time.Time
// as datetimeoffset; in a "TSTARTDATE < @p" comparison SQL Server promotes the
// datetime2 column to datetimeoffset at +00:00, so the parameter must carry
// the WIB wall clock at offset +00:00.
func WallWIB(t time.Time) time.Time {
	w := t.In(window.Location)
	return time.Date(w.Year(), w.Month(), w.Day(), w.Hour(), w.Minute(), w.Second(), w.Nanosecond(), time.UTC)
}

// truncateBytes cuts s to at most n bytes without splitting a UTF-8 rune.
func truncateBytes(s string, n int) string {
	if len(s) <= n {
		return s
	}
	for n > 0 && !utf8.RuneStart(s[n]) {
		n--
	}
	return s[:n]
}

// Start inserts the RUNNING row (autocommit, so it is durable before the
// source is read).
func (l Log) Start(ctx context.Context, c *sql.Conn, a Attempt) error {
	var tn any
	if a.TableName != "" {
		tn = truncateBytes(a.TableName, 100)
	}
	start := WallWIB(a.Start)
	q := "INSERT INTO " + l.table + " (VSERVICEID, NJOBNAME, NATTEMPT, TSTARTDATE, TCREATEDDATE, NSTATUS, VTABLENAME) " +
		"VALUES (@p1, @p2, @p3, @p4, @p5, @p6, @p7)"
	_, err := c.ExecContext(ctx, q, a.ServiceID, int64(a.Job), int64(a.Attempt), start, start, int64(statusRunning), tn)
	return err
}

// errorMessage renders err as "<CODE>: <detail>", truncated to the column.
func errorMessage(err error) string {
	if err == nil {
		return string(CodeFail) + ": unknown error"
	}
	code := CodeOf(err)
	msg := err.Error()
	if !strings.HasPrefix(msg, string(code)+": ") {
		msg = string(code) + ": " + msg
	}
	return truncateBytes(msg, maxErrorBytes)
}

// ErrNotRunning is matched (errors.Is) by Fail's error when no RUNNING row
// had the service id.
var ErrNotRunning = errors.New("no RUNNING row")

// Fail marks the RUNNING attempt FAILED with VERRORMESSAGE "<CODE>: <detail>"
// and VMESSAGE set to the code's Indonesian text.
func (l Log) Fail(ctx context.Context, c *sql.Conn, serviceID string, end time.Time, err error) error {
	code := CodeFail
	if err != nil {
		code = CodeOf(err)
	}
	q := "UPDATE " + l.table + " SET NSTATUS = @p1, TENDDATE = @p2, VERRORMESSAGE = @p3, VMESSAGE = @p4 WHERE VSERVICEID = @p5 AND NSTATUS = @p6"
	res, uerr := c.ExecContext(ctx, q, int64(statusFailed), WallWIB(end), errorMessage(err), UserMessage(code), serviceID, int64(statusRunning))
	if uerr != nil {
		return uerr
	}
	n, rerr := res.RowsAffected()
	if rerr != nil {
		return rerr
	}
	if n == 0 {
		return fmt.Errorf("runlog: %w for %s", ErrNotRunning, serviceID)
	}
	return nil
}

// SucceedTx marks the RUNNING attempt SUCCESS inside tx, so it commits
// atomically with the data it describes.
func (l Log) SucceedTx(ctx context.Context, tx *sql.Tx, serviceID string, end time.Time, total int, message string) error {
	q := "UPDATE " + l.table + " SET NSTATUS = @p1, TENDDATE = @p2, NTOTALDATA = @p3, VMESSAGE = @p4 WHERE VSERVICEID = @p5 AND NSTATUS = @p6"
	res, err := tx.ExecContext(ctx, q, int64(statusSuccess), WallWIB(end), int64(total), truncateBytes(message, maxMessageBytes), serviceID, int64(statusRunning))
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return Errorf(CodeDB, "no RUNNING log row for %s", serviceID)
	}
	return nil
}

// HasSuccessWithRows reports whether the log has a SUCCESS row with
// NTOTALDATA > 0 for job that started at or after since.
func (l Log) HasSuccessWithRows(ctx context.Context, c *sql.Conn, job uint8, since time.Time) (bool, error) {
	q := "SELECT TOP 1 1 FROM " + l.table + " WHERE NJOBNAME=@p1 AND NSTATUS=@p2 AND NTOTALDATA>0 AND TSTARTDATE >= @p3"
	var one int
	err := c.QueryRowContext(ctx, q, int64(job), int64(statusSuccess), WallWIB(since)).Scan(&one)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	return err == nil, err
}

// Committed does nothing for the table: SucceedTx already recorded the run.
func (l Log) Committed(uint8, string, time.Time, int, string) error { return nil }

// SweepStale marks RUNNING rows started more than olderThan before now as
// FAILED with JOB-STALE-001. It returns the number of rows updated.
func (l Log) SweepStale(ctx context.Context, c *sql.Conn, now time.Time, olderThan time.Duration) (int64, error) {
	now = now.In(window.Location)
	cutoff := now.Add(-olderThan)
	msg := truncateBytes(Errorf(CodeStale, "run exceeded %s", olderThan).Error(), maxErrorBytes)
	q := "UPDATE " + l.table + " SET NSTATUS = @p1, TENDDATE = @p2, VERRORMESSAGE = @p3, VMESSAGE = @p4 WHERE NSTATUS = @p5 AND TSTARTDATE < @p6"
	res, err := c.ExecContext(ctx, q, int64(statusFailed), WallWIB(now), msg, UserMessage(CodeStale), int64(statusRunning), WallWIB(cutoff))
	if err != nil {
		return 0, err
	}
	return res.RowsAffected()
}
