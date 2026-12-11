// Package __JOB_PKG__ is the __JOB_KEY__ job: __DESCRIPTION__
// The rules are in BuildPlan (plan.go); this file reads both sides and
// writes the plan inside the orchestrator's transaction.
package __JOB_PKG__

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
	"time"

	"__APP__/internal/config"
	"__APP__/internal/jobs"
	"__APP__/internal/runlog"
	"__APP__/internal/sqlsrv"
	"__APP__/internal/window"
)

// Key is the job's registry key (run --job __JOB_KEY__).
const Key = "__JOB_KEY__"

// The job runs once per period (window.PeriodStart): the scheduler may fire
// more often (retry days, a missed start), the catch-up check skips a
// period that already succeeded. Set from the schedule by the scaffold.
const (
	periodKind     = window.__PERIOD_KIND__
	periodMonthDay = __MONTH_DAY__ // used by window.Monthly only
)

// Settings is the "job" section of __APP__.json.
// TODO(job): replace the example fields with the job's real settings.
type Settings struct {
	SourceTable string `json:"sourceTable"`
	SourceKey   string `json:"sourceKey"`
	SourceName  string `json:"sourceName"`
	TargetTable string `json:"targetTable"`
	TargetKey   string `json:"targetKey"`
	TargetName  string `json:"targetName"`
}

func init() {
	jobs.Register(Key, func(cfg config.Config) (jobs.Job, error) {
		var s Settings
		if err := cfg.DecodeJob(&s); err != nil {
			return nil, err
		}
		if err := s.validate(); err != nil {
			return nil, fmt.Errorf("config: job: %w", err)
		}
		return &Job{s: s}, nil
	})
}

// validate keeps identifiers plain: they are the only names that reach SQL
// text; every value is a bound parameter.
func (s Settings) validate() error {
	for name, t := range map[string]string{"sourceTable": s.SourceTable, "targetTable": s.TargetTable} {
		if !config.ValidTable(t) {
			return fmt.Errorf("%s %q is not a plain table name", name, t)
		}
	}
	for name, c := range map[string]string{"sourceKey": s.SourceKey, "sourceName": s.SourceName, "targetKey": s.TargetKey, "targetName": s.TargetName} {
		if !config.ValidIdent(c) {
			return fmt.Errorf("%s %q is not a plain column name", name, c)
		}
	}
	return nil
}

// Job is the __JOB_KEY__ job.
type Job struct{ s Settings }

func (j *Job) Key() string    { return Key }
func (j *Job) Code() uint8    { return 1 }
func (j *Job) Target() string { return j.s.TargetTable }

func (j *Job) PeriodStart(start time.Time) time.Time {
	return window.PeriodStart(periodKind, start, periodMonthDay)
}

func (j *Job) PeriodLabel(start time.Time) string { return window.PeriodLabel(periodKind, start) }

// Describe lists the settings for "check" (never a login).
func (j *Job) Describe() [][2]string {
	return [][2]string{
		{"read", fmt.Sprintf("%s (%s, %s)", j.s.SourceTable, j.s.SourceKey, j.s.SourceName)},
		{"write", fmt.Sprintf("%s (%s, %s)", j.s.TargetTable, j.s.TargetKey, j.s.TargetName)},
		{"one success per", map[window.Kind]string{window.Hourly: "hour", window.Daily: "day", window.Weekly: "week", window.Monthly: "month"}[periodKind]},
	}
}

// Check fails with JOB-CFG-001 when the target lacks a column the job writes.
func (j *Job) Check(ctx context.Context, target *sql.DB) error {
	cols, err := sqlsrv.Columns(ctx, target, j.s.TargetTable)
	if err != nil {
		if _, ok := err.(*runlog.Error); ok {
			return err
		}
		return runlog.Errorf(runlog.CodeConfig, "%v", err)
	}
	have := map[string]bool{}
	for _, c := range cols {
		have[strings.ToUpper(c.Name)] = true
	}
	var missing []string
	for _, w := range []string{j.s.TargetKey, j.s.TargetName} {
		if !have[strings.ToUpper(w)] {
			missing = append(missing, j.s.TargetTable+"."+w)
		}
	}
	if len(missing) > 0 {
		return runlog.Errorf(runlog.CodeConfig, "missing columns: %s", strings.Join(missing, ", "))
	}
	return nil
}

// Extract reads the source rows. It never writes.
func (j *Job) Extract(ctx context.Context, source *sql.DB) (jobs.Batch, error) {
	t, _ := sqlsrv.ParseName(j.s.SourceTable)
	q := "SELECT [" + j.s.SourceKey + "], [" + j.s.SourceName + "] FROM " + t.String()
	rows, err := source.QueryContext(ctx, q)
	if err != nil {
		return nil, sqlsrv.DBError(runlog.CodeSource, err, "select from "+j.s.SourceTable+" failed")
	}
	defer rows.Close()
	var src Source
	for rows.Next() {
		var k, n sql.NullString
		if err := rows.Scan(&k, &n); err != nil {
			return nil, sqlsrv.DBError(runlog.CodeSource, err, "read source rows failed")
		}
		src.Rows = append(src.Rows, Row{Key: k.String, Name: n.String})
	}
	if err := rows.Err(); err != nil {
		return nil, sqlsrv.DBError(runlog.CodeSource, err, "read source rows failed")
	}
	if len(src.Rows) == 0 {
		return nil, runlog.Errorf(runlog.CodeData, "the source has no rows")
	}
	return src, nil
}

type querier interface {
	QueryContext(ctx context.Context, q string, args ...any) (*sql.Rows, error)
}

// readTarget reads the target rows. Under lock (Load) the table is held
// exclusively until the transaction ends, so no other writer interleaves.
func (j *Job) readTarget(ctx context.Context, q querier, lock bool) ([]Row, error) {
	t, _ := sqlsrv.ParseName(j.s.TargetTable)
	hint := ""
	if lock {
		hint = " WITH (TABLOCKX, HOLDLOCK)"
	}
	rows, err := q.QueryContext(ctx, "SELECT ["+j.s.TargetKey+"], ["+j.s.TargetName+"] FROM "+t.String()+hint)
	if err != nil {
		return nil, sqlsrv.DBError(runlog.CodeDB, err, "read "+j.s.TargetTable+" failed")
	}
	defer rows.Close()
	var out []Row
	for rows.Next() {
		var k, n sql.NullString
		if err := rows.Scan(&k, &n); err != nil {
			return nil, sqlsrv.DBError(runlog.CodeDB, err, "read "+j.s.TargetTable+" failed")
		}
		out = append(out, Row{Key: k.String, Name: n.String})
	}
	return out, rows.Err()
}

// Plan reads the target (no lock, no write) and reports what a run would do.
func (j *Job) Plan(ctx context.Context, target *sql.DB, b jobs.Batch, verbose bool) (string, error) {
	src, ok := b.(Source)
	if !ok {
		return "", runlog.Errorf(runlog.CodeConfig, "unexpected batch type %T", b)
	}
	tgt, err := j.readTarget(ctx, target, false)
	if err != nil {
		return "", err
	}
	p, err := BuildPlan(src, tgt)
	if err != nil {
		return "", err
	}
	return fmt.Sprintf("source: %d rows\n", src.Len()) + p.Report(verbose), nil
}

// Load locks the target, builds the plan from its current content and
// writes it inside tx.
func (j *Job) Load(ctx context.Context, tx *sql.Tx, b jobs.Batch, lc jobs.LoadContext) (jobs.Result, error) {
	src, ok := b.(Source)
	if !ok {
		return jobs.Result{}, runlog.Errorf(runlog.CodeConfig, "unexpected batch type %T", b)
	}
	tgt, err := j.readTarget(ctx, tx, true)
	if err != nil {
		return jobs.Result{}, err
	}
	p, err := BuildPlan(src, tgt)
	if err != nil {
		return jobs.Result{}, err
	}
	t, _ := sqlsrv.ParseName(j.s.TargetTable)
	res := jobs.Result{Read: src.Len()}
	for _, c := range p.Changes {
		var q string
		var args []any
		switch c.Action {
		case Insert:
			q = "INSERT INTO " + t.String() + " ([" + j.s.TargetKey + "], [" + j.s.TargetName + "]) VALUES (@p1, @p2)"
			args = []any{c.Key, c.Name}
			res.Inserted++
		case Update:
			// Keys were compared trimmed (normKey), so match them trimmed here too.
			q = "UPDATE " + t.String() + " SET [" + j.s.TargetName + "] = @p1 WHERE LTRIM(RTRIM([" + j.s.TargetKey + "])) = @p2"
			args = []any{c.Name, c.Key}
			res.Updated++
		default:
			continue
		}
		r, err := tx.ExecContext(ctx, q, args...)
		if err != nil {
			return res, sqlsrv.DBError(runlog.CodeDB, err, fmt.Sprintf("%s row failed", c.Action))
		}
		// Exactly one row per change: anything else means the plan and the
		// table disagree, so the transaction rolls back.
		if n, err := r.RowsAffected(); err == nil && n != 1 {
			return res, runlog.Errorf(runlog.CodeDB, "%s changed %d rows instead of 1", c.Action, n)
		}
	}
	n := p.Count()
	lc.Log.Info("plan applied", "insert", n[Insert], "update", n[Update], "unchanged", n[Unchanged])
	return res, nil
}
