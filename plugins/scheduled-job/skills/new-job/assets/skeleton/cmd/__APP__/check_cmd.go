package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"time"

	"__APP__/internal/config"
	"__APP__/internal/jobs"
)

// describer is implemented by a job that can list its own settings for
// "check" (key, value pairs; never a login).
type describer interface {
	Describe() [][2]string
}

// checkCmd implements "check [--db]" for tuning: it validates __APP__.json,
// prints the settings the job will really use (defaults applied, paths
// resolved, never a password), and with --db logs in to both databases and
// checks the target tables. Exit 0 when everything checked is fine.
func checkCmd(configPath string, args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("check", flag.ContinueOnError)
	fs.SetOutput(stderr)
	withDB := fs.Bool("db", false, "also log in to both databases and check the target tables")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if fs.NArg() != 0 {
		fmt.Fprintln(stderr, "usage: __APP__ check [--db]")
		return 2
	}
	cfg, err := config.Load(configPath)
	if err != nil {
		fmt.Fprintf(stdout, "CONFIG  FAILED  %s\n        %v\n", configPath, err)
		return 1
	}
	p := func(k string, v any) { fmt.Fprintf(stdout, "  %-22s %v\n", k, v) }
	fmt.Fprintf(stdout, "CONFIG  OK      %s\n", configPath)
	fmt.Fprintln(stdout, "databases")
	p("source", dsnSummary(cfg.Source))
	p("target", dsnSummary(cfg.Target))
	var js []jobs.Job
	for _, k := range jobs.Keys() {
		f, _ := jobs.Get(k)
		j, err := f(cfg)
		if err != nil {
			fmt.Fprintf(stdout, "JOB %s  FAILED  %v\n", k, err)
			return 1
		}
		js = append(js, j)
		fmt.Fprintf(stdout, "job %s\n", k)
		if d, ok := j.(describer); ok {
			for _, kv := range d.Describe() {
				p(kv[0], kv[1])
			}
		}
	}
	fmt.Fprintln(stdout, "retries and limits")
	p("attempts", cfg.Retry.MaxAttempts)
	p("wait between (min)", cfg.Retry.BackoffMinutes)
	p("lock wait (min)", cfg.LockWaitMinutes)
	fmt.Fprintln(stdout, "logging")
	p("log folder", logDirPath(cfg))
	p("keep log files (days)", cfg.LogRetentionDays)
	p("log level", cfg.LogLevel)
	p("run-log table", map[bool]string{true: "ON  " + cfg.LogTable, false: "off (file log + " + stateFilePath(cfg) + ")"}[cfg.LogTableEnabled])
	if cfg.SMTP != nil {
		p("alert mail", fmt.Sprintf("%s:%d -> %s", cfg.SMTP.Host, cfg.SMTP.Port, strings.Join(cfg.SMTP.To, ", ")))
	} else {
		p("alert mail", "off (alerts go to the log only)")
	}
	if !*withDB {
		fmt.Fprintln(stdout, "\n(add --db to also test the database logins and tables)")
		return 0
	}

	fmt.Fprintln(stdout, "database checks")
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	ctx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	source, target, closeDBs, err := openBoth(cfg)
	if err != nil {
		fmt.Fprintf(stdout, "  FAILED  %v\n", err)
		return 1
	}
	defer closeDBs()
	ok := true
	for _, c := range []struct {
		name string
		ping func(context.Context) error
	}{{"login source", source.PingContext}, {"login target", target.PingContext}} {
		if err := c.ping(ctx); err != nil {
			fmt.Fprintf(stdout, "  %-22s FAILED  %v\n", c.name, dbErr(err))
			ok = false
		} else {
			fmt.Fprintf(stdout, "  %-22s OK\n", c.name)
		}
	}
	if ok {
		for _, j := range js {
			if err := j.Check(ctx, target); err != nil {
				fmt.Fprintf(stdout, "  %-22s FAILED  %v\n", "tables "+j.Key(), err)
				ok = false
			} else {
				fmt.Fprintf(stdout, "  %-22s OK\n", "tables "+j.Key())
			}
		}
	}
	if !ok {
		return 1
	}
	fmt.Fprintln(stdout, "\nEverything OK. Next: the trial shows what a run would change.")
	return 0
}

// dsnSummary shows host, port and database of a DSN, never its login.
func dsnSummary(d config.DB) string {
	var host, db string
	inline := false
	if strings.HasPrefix(d.DSN, "sqlserver://") {
		u, err := url.Parse(d.DSN)
		if err != nil {
			return "(unparsable dsn)"
		}
		host, db = u.Host, u.Query().Get("database")
		inline = u.User != nil && u.User.Username() != ""
	} else { // "server=host;user id=...;password=...;database=X"
		for _, part := range strings.Split(d.DSN, ";") {
			k, v, ok := strings.Cut(part, "=")
			if !ok {
				continue
			}
			switch strings.ToLower(strings.TrimSpace(k)) {
			case "server", "data source", "address", "addr":
				host = strings.TrimSpace(v)
			case "database", "initial catalog":
				db = strings.TrimSpace(v)
			case "user id", "uid", "user":
				inline = strings.TrimSpace(v) != ""
			}
		}
	}
	s := host
	if db != "" {
		s += "  database " + db
	}
	switch {
	case d.SecretKey != "":
		s += "  login: credential '" + d.SecretKey + "'"
	case inline:
		s += "  login: inline in dsn"
	default:
		s += "  login: none (Windows authentication)"
	}
	return s
}

// dbErr keeps only the scrubbed facts of a driver error (no login names).
func dbErr(err error) string {
	msg := err.Error()
	if strings.Contains(strings.ToLower(msg), "login failed") {
		return "login refused (check the login)"
	}
	if i := strings.Index(msg, "dial tcp"); i >= 0 {
		return msg[i:]
	}
	return "connection failed"
}
