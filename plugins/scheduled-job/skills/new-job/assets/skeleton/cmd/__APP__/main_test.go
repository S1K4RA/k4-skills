package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"__APP__/internal/config"
	"__APP__/internal/jobs"
	jobrun "__APP__/internal/run"
	"__APP__/internal/runlog"
	"__APP__/internal/secret"
)

func exec(t *testing.T, args ...string) (int, string, string) {
	t.Helper()
	var out, errb bytes.Buffer
	code := run(args, &out, &errb)
	return code, out.String(), errb.String()
}

// writeConfig writes the example config (its placeholders are valid) with
// extra top-level JSON inserted, and returns its path.
func writeConfig(t *testing.T, extra string) string {
	t.Helper()
	b, err := os.ReadFile("../../__APP__.example.json")
	if err != nil {
		t.Fatal(err)
	}
	if extra != "" {
		b = bytes.Replace(b, []byte("{"), []byte("{"+extra+","), 1)
	}
	p := filepath.Join(t.TempDir(), "__APP__.json")
	if err := os.WriteFile(p, b, 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestUsageAndVersion(t *testing.T) {
	if code, _, _ := exec(t); code != 2 {
		t.Fatalf("no command: exit %d", code)
	}
	if code, out, _ := exec(t, "version"); code != 0 || !strings.HasPrefix(out, "__APP__ ") {
		t.Fatalf("version: %d %q", code, out)
	}
	if code, _, _ := exec(t, "run"); code != 2 {
		t.Fatalf("run without --job: exit %d", code)
	}
}

func TestRunUnknownJobListsRegistered(t *testing.T) {
	code, _, errOut := exec(t, "--config", writeConfig(t, ""), "run", "--job", "nope")
	if code != 2 || !strings.Contains(errOut, "__JOB_KEY__") {
		t.Fatalf("exit %d: %s", code, errOut)
	}
}

func TestRunWiresJobAndFileState(t *testing.T) {
	dir := t.TempDir()
	cfgPath := writeConfig(t, `"logDir": "`+filepath.ToSlash(dir)+`"`)
	oldOpen, oldRun := openDB, runJobs
	defer func() { openDB, runJobs = oldOpen, oldRun }()
	openDB = func(config.DB, secret.Store) (*sql.DB, error) {
		return sql.Open("sqlserver", "sqlserver://127.0.0.1:1")
	}
	var got jobs.Job
	var rec runlog.Recorder
	var force bool
	runJobs = func(_ context.Context, d jobrun.Deps, j jobs.Job) bool {
		got, rec, force = j, d.RunLog, d.Force
		return false
	}

	code, _, errOut := exec(t, "--config", cfgPath, "run", "--job", "__JOB_KEY__", "--force")
	if code != 1 || got == nil || got.Key() != "__JOB_KEY__" || !force {
		t.Fatalf("exit %d, job %v: %s", code, got, errOut)
	}
	if fsr, ok := rec.(*runlog.FileState); !ok || fsr.Path() != filepath.Join(dir, "__APP__-state.json") {
		t.Fatalf("recorder = %T, want the file state in the log dir", rec)
	}
	logs, _ := filepath.Glob(filepath.Join(dir, "__APP__-*.log"))
	if len(logs) != 1 {
		t.Fatalf("log files: %v", logs)
	}
}

func TestCheckHidesInlineLogins(t *testing.T) {
	// The example config with both logins inline; its "job" section is kept,
	// so this test follows the job's settings without being edited.
	b, err := os.ReadFile("../../__APP__.example.json")
	if err != nil {
		t.Fatal(err)
	}
	var cfg map[string]any
	if err := json.Unmarshal(b, &cfg); err != nil {
		t.Fatal(err)
	}
	cfg["source"] = map[string]any{"dsn": "sqlserver://src_user:fakepw@10.0.0.1:1433?database=SRC"}
	cfg["target"] = map[string]any{"dsn": "server=10.0.0.2;user id=tgt_user;password=fakepw;database=TGT"}
	delete(cfg, "credentials")
	b, _ = json.Marshal(cfg)
	cfgPath := filepath.Join(t.TempDir(), "__APP__.json")
	_ = os.WriteFile(cfgPath, b, 0o600)
	code, out, _ := exec(t, "--config", cfgPath, "check")
	if code != 0 || !strings.Contains(out, "10.0.0.1:1433  database SRC  login: inline in dsn") ||
		!strings.Contains(out, "10.0.0.2  database TGT  login: inline in dsn") {
		t.Fatalf("exit %d:\n%s", code, out)
	}
	for _, leak := range []string{"fakepw", "src_user", "tgt_user"} {
		if strings.Contains(out, leak) {
			t.Fatalf("check printed %q:\n%s", leak, out)
		}
	}
}

func TestCredentialStoreReadsSystemdCredentials(t *testing.T) {
	dir := t.TempDir()
	_ = os.WriteFile(filepath.Join(dir, "target"), []byte("tgt_user\nfake-pw\n"), 0o600)
	old := credentialsDirectory
	defer func() { credentialsDirectory = old }()
	credentialsDirectory = func() string { return dir }
	c, err := credentialStore(config.Config{}).Get("target")
	if err != nil || c.Username != "tgt_user" {
		t.Fatalf("%+v %v", c, err)
	}
}

func TestSecretRequiresName(t *testing.T) {
	code, _, errOut := exec(t, "--config", writeConfig(t, ""), "secret", "set")
	if code != 1 || !strings.Contains(errOut, "--name is required") {
		t.Fatalf("exit %d: %s", code, errOut)
	}
}
