package main

import (
	"context"
	"database/sql"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"strings"
	"time"

	"__APP__/internal/alert"
	"__APP__/internal/config"
	"__APP__/internal/jobs"
	"__APP__/internal/logx"
	jobrun "__APP__/internal/run"
	"__APP__/internal/runlog"
	"__APP__/internal/sqlsrv"
	"__APP__/internal/window"
)

// Seams so CLI tests need no database.
var (
	openDB  = sqlsrv.Open
	runJobs = jobrun.Job
)

// pickJob parses --job and builds the job from cfg. Exit 2 on usage errors.
func pickJob(key string, cfg config.Config, stderr io.Writer) (jobs.Job, int) {
	f, ok := jobs.Get(key)
	if !ok {
		fmt.Fprintf(stderr, "unknown job %q; registered jobs: %s\n", key, strings.Join(jobs.Keys(), ", "))
		return nil, 2
	}
	j, err := f(cfg)
	if err != nil {
		fmt.Fprintf(stderr, "job %s: %v\n", key, err)
		return nil, 1
	}
	return j, 0
}

// openBoth opens the source and target pools. The returned func closes them.
func openBoth(cfg config.Config) (source, target *sql.DB, closeFn func(), err error) {
	store := credentialStore(cfg)
	if target, err = openDB(cfg.Target, store); err != nil {
		return nil, nil, nil, fmt.Errorf("target: %w", err)
	}
	if source, err = openDB(cfg.Source, store); err != nil {
		target.Close()
		return nil, nil, nil, fmt.Errorf("source: %w", err)
	}
	return source, target, func() { source.Close(); target.Close() }, nil
}

// runCmd implements "run --job <key> [--force]". The exit code is 0 only when
// the job ended in SUCCESS or was skipped by the catch-up check.
func runCmd(configPath string, args []string, stderr io.Writer) int {
	fs := flag.NewFlagSet("run", flag.ContinueOnError)
	fs.SetOutput(stderr)
	key := fs.String("job", "", "job key (required), e.g. __JOB_KEY__")
	force := fs.Bool("force", false, "run even if the job already succeeded this period")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if fs.NArg() != 0 || *key == "" {
		fmt.Fprintln(stderr, "usage: __APP__ run --job <key> [--force]")
		return 2
	}
	cfg, err := config.Load(configPath)
	if err != nil {
		fmt.Fprintf(stderr, "__APP__ run: %v\n", err)
		return 1
	}
	j, code := pickJob(*key, cfg, stderr)
	if j == nil {
		return code
	}
	logger, closer, err := logx.New(logDirPath(cfg), func() time.Time { return time.Now().In(window.Location) }, logLevel(cfg))
	if err != nil {
		fmt.Fprintf(stderr, "__APP__ run: %v\n", err)
		return 1
	}
	defer closer.Close()
	pruneLogs(logger, cfg)

	// Task Scheduler discards stderr: every startup error also goes to the log.
	fail := func(err error) int {
		logger.Error("run startup failed", "job", j.Key(), "error", err.Error())
		fmt.Fprintf(stderr, "__APP__ run: %v\n", err)
		return 1
	}
	// The run-log table is kept but off by default: file log + state file.
	var rl runlog.Recorder = runlog.NewFileState(stateFilePath(cfg))
	if cfg.LogTableEnabled {
		tbl, err := runlog.New(cfg.LogTable)
		if err != nil {
			return fail(err)
		}
		rl = tbl
	}
	source, target, closeDBs, err := openBoth(cfg)
	if err != nil {
		return fail(err)
	}
	defer closeDBs()

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	logger.Info("run started", "job", j.Key(), "force", *force, "version", version, "log_table", cfg.LogTableEnabled)
	ok := runJobs(ctx, jobrun.Deps{
		Source: source, Target: target, RunLog: rl, Alerter: buildAlerter(logger, cfg),
		Cfg: cfg, Log: logger, Force: *force,
	}, j)
	logger.Info("run finished", "job", j.Key(), "ok", ok)
	if !ok {
		fmt.Fprintln(stderr, "__APP__ run: the job did not succeed; see the log file")
		return 1
	}
	return 0
}

func buildAlerter(logger *slog.Logger, cfg config.Config) alert.Alerter {
	a := alert.NewLog(logger)
	if cfg.SMTP == nil {
		return a
	}
	return alert.Multi(a, alert.NewSMTP(*cfg.SMTP))
}

func pruneLogs(logger *slog.Logger, cfg config.Config) {
	removed, err := logx.Prune(logDirPath(cfg), time.Now().In(window.Location), cfg.LogRetentionDays)
	if removed > 0 {
		logger.Info("log files pruned", "removed", removed)
	}
	if err != nil {
		logger.Warn("log prune failed", "error", err.Error())
	}
}

// trialCmd implements "trial --job <key> [--verbose]": it checks the target,
// reads the source and prints what a run would insert, update and skip,
// writing nothing. --verbose lists every change.
func trialCmd(configPath string, args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("trial", flag.ContinueOnError)
	fs.SetOutput(stderr)
	jobKey := fs.String("job", "", "job key (required)")
	verbose := fs.Bool("verbose", false, "list every insert, update and skip")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if fs.NArg() != 0 || *jobKey == "" {
		fmt.Fprintln(stderr, "usage: __APP__ trial --job <key> [--verbose]")
		return 2
	}
	cfg, err := config.Load(configPath)
	if err != nil {
		fmt.Fprintf(stderr, "__APP__ trial: %v\n", err)
		return 1
	}
	j, code := pickJob(*jobKey, cfg, stderr)
	if j == nil {
		return code
	}
	source, target, closeDBs, err := openBoth(cfg)
	if err != nil {
		fmt.Fprintf(stderr, "__APP__ trial: %v\n", err)
		return 1
	}
	defer closeDBs()
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	report, err := jobrun.Trial(ctx, jobrun.Deps{Source: source, Target: target, Cfg: cfg}, j, *verbose)
	if err != nil {
		fmt.Fprintf(stderr, "__APP__ trial: %v\n", err)
		return 1
	}
	fmt.Fprint(stdout, report)
	fmt.Fprintln(stdout, "(trial: nothing was written)")
	return 0
}
