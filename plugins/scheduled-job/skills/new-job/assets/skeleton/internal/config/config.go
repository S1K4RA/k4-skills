// Package config loads and validates __APP__.json.
package config

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"regexp"
	"strings"
)

// DB is one SQL Server connection. Two ways to give the login:
//   - inline: no SecretKey, and the DSN holds it, either
//     "sqlserver://user:password@host:1433?database=X" (URL-encode special
//     characters in the password) or
//     "server=host;user id=user;password=...;database=X"; used as written;
//   - by key: SecretKey names the credential (config "credentials" first,
//     then the OS key store: secrets.dat on Windows, systemd credentials on
//     Linux) that is put into a sqlserver:// DSN without login.
type DB struct {
	DSN       string `json:"dsn"`
	SecretKey string `json:"secretKey"`
}

// Credential is a username/password pair given in the config file.
type Credential struct {
	Username string `json:"username"`
	Password string `json:"password"`
}

// Retry is the attempt policy of a run.
type Retry struct {
	MaxAttempts    int   `json:"maxAttempts"`
	BackoffMinutes []int `json:"backoffMinutes"`
}

// SMTP is an unauthenticated internal relay for failure alerts.
type SMTP struct {
	Host string   `json:"host"`
	Port int      `json:"port"`
	From string   `json:"from"`
	To   []string `json:"to"`
}

// Config is __APP__.json.
type Config struct {
	// Source is where the job reads; Target is where it writes, and also
	// holds the job lock (LockDatabase) and, when enabled, the run-log table.
	Source      DB                    `json:"source"`
	Target      DB                    `json:"target"`
	Credentials map[string]Credential `json:"credentials"`
	// LogTableEnabled turns on the run-log table (LogTable). Default false:
	// runs are logged to the daily log file only, and the last success per
	// job is kept in StateFile for the catch-up check.
	LogTableEnabled bool   `json:"logTableEnabled"`
	LogTable        string `json:"logTable"`
	StateFile       string `json:"stateFile"`
	// LockDatabase is the target-server database that holds the job lock.
	LockDatabase string `json:"lockDatabase"`
	// Job holds the job's own settings; the job package parses them
	// (unknown keys are errors there too).
	Job               json.RawMessage `json:"job"`
	Retry             Retry           `json:"retry"`
	LockWaitMinutes   int             `json:"lockWaitMinutes"`
	StaleRunningHours int             `json:"staleRunningHours"`
	LogRetentionDays  int             `json:"logRetentionDays"`
	LogLevel          string          `json:"logLevel"`
	LogDir            string          `json:"logDir"`
	SecretsFile       string          `json:"secretsFile"`
	SMTP              *SMTP           `json:"smtp"`
}

var (
	// adoDSNRe recognises an ADO-style connection string ("server=...;...").
	adoDSNRe = regexp.MustCompile(`(?i)(^|;)\s*(server|data source|address|addr)\s*=`)
	tableRe  = regexp.MustCompile(`^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+){0,2}$`)
	identRe  = regexp.MustCompile(`^[A-Za-z0-9_]+$`)
)

// ValidTable reports whether s is a one-to-three part plain identifier.
func ValidTable(s string) bool { return tableRe.MatchString(s) }

// ValidIdent reports whether s is a plain identifier.
func ValidIdent(s string) bool { return identRe.MatchString(s) }

// Load reads path, applies defaults and validates. Unknown keys are errors,
// so a misspelt key never silently falls back to a default.
func Load(path string) (Config, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return Config{}, fmt.Errorf("config: %w", err)
	}
	return Parse(b)
}

// Parse decodes and validates config JSON.
func Parse(b []byte) (Config, error) {
	var c Config
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&c); err != nil {
		return Config{}, fmt.Errorf("config: %w", err)
	}
	c.defaults()
	if err := c.validate(); err != nil {
		return Config{}, fmt.Errorf("config: %w", err)
	}
	return c, nil
}

// DecodeJob decodes the "job" section into v, rejecting unknown keys. A
// missing section leaves v as it is (its defaults).
func (c Config) DecodeJob(v any) error {
	if len(bytes.TrimSpace(c.Job)) == 0 {
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(c.Job))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		return fmt.Errorf("config: job: %w", err)
	}
	return nil
}

func (c *Config) defaults() {
	if c.LogTable == "" {
		c.LogTable = "__LOG_TABLE__"
	}
	if c.LockDatabase == "" {
		c.LockDatabase = "__LOCK_DB__"
	}
	if c.Retry.MaxAttempts == 0 {
		c.Retry.MaxAttempts = 3
	}
	if c.Retry.BackoffMinutes == nil {
		c.Retry.BackoffMinutes = []int{5, 15}
	}
	if c.LockWaitMinutes == 0 {
		c.LockWaitMinutes = 30
	}
	if c.StaleRunningHours == 0 {
		c.StaleRunningHours = 6
	}
	if c.LogRetentionDays == 0 {
		c.LogRetentionDays = 90
	}
	c.LogLevel = strings.ToLower(strings.TrimSpace(c.LogLevel))
	if c.LogLevel == "" {
		c.LogLevel = "info"
	}
}

func (c *Config) validate() error {
	var errs []error
	add := func(format string, a ...any) { errs = append(errs, fmt.Errorf(format, a...)) }

	for name, d := range map[string]DB{"source": c.Source, "target": c.Target} {
		if !strings.HasPrefix(d.DSN, "sqlserver://") && !adoDSNRe.MatchString(d.DSN) {
			add("%s.dsn must be a sqlserver:// URL or a \"server=...;database=...\" connection string", name)
		}
	}
	if !ValidTable(c.LogTable) {
		add("logTable %q is not a plain table name", c.LogTable)
	}
	if !ValidIdent(c.LockDatabase) {
		add("lockDatabase %q is not a plain database name", c.LockDatabase)
	}
	if c.Retry.MaxAttempts < 1 || c.Retry.MaxAttempts > 10 {
		add("retry.maxAttempts must be 1-10")
	}
	for _, m := range c.Retry.BackoffMinutes {
		if m < 0 {
			add("retry.backoffMinutes must not be negative")
		}
	}
	if c.LockWaitMinutes < 0 || c.StaleRunningHours < 1 || c.LogRetentionDays < 0 {
		add("lockWaitMinutes, staleRunningHours (>=1) and logRetentionDays must not be negative")
	}
	if c.LogLevel != "info" && c.LogLevel != "debug" {
		add("logLevel must be info or debug")
	}
	if c.SMTP != nil && (c.SMTP.Host == "" || c.SMTP.Port <= 0 || c.SMTP.From == "" || len(c.SMTP.To) == 0) {
		add("smtp needs host, port, from and to (or remove it)")
	}
	return errors.Join(errs...)
}
