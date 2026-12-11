// Command __APP__: __DESCRIPTION__
// Design (from seinjob/orgjob): config file + logins (inline DSN, config,
// DPAPI file on Windows or systemd credentials on Linux), a job lock,
// retries, alerts, a file log, and the OS scheduler for the schedule.
package main

import (
	"bufio"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"sort"
	"strings"

	_ "github.com/microsoft/go-mssqldb" // registers the "sqlserver" driver
	"golang.org/x/term"

	"__APP__/internal/config"
	_ "__APP__/internal/jobs/__JOB_PKG__" // registers __JOB_KEY__
	"__APP__/internal/secret"
)

// version is set with -ldflags "-X main.version=...".
var version = "dev"

// newProtector is a seam so tests can avoid DPAPI.
var newProtector = secret.NewDPAPI

var stdinInput io.Reader = os.Stdin

const usage = `usage: __APP__ [--config path] <command> [args]

commands:
  run      run a job:            run --job __JOB_KEY__ [--force]
  trial    show what a run would insert/update/skip, save nothing:
                                 trial --job __JOB_KEY__ [--verbose]
  check    validate __APP__.json and print the effective settings;
           with --db also log in to both databases and check the columns:
                                 check [--db]
  secret   set|list|delete stored database logins:
                                 secret set --name source|target (Windows)
  version  print version
`

func exeDir() string {
	p, err := os.Executable()
	if err != nil {
		return "."
	}
	return filepath.Dir(p)
}

// resolveAgainst returns p when absolute, base/p when relative, base/def
// when empty. Relative paths never resolve against the working directory:
// Task Scheduler and an Administrator prompt start in different ones.
func resolveAgainst(base, p, def string) string {
	if p == "" {
		p = def
	}
	if filepath.IsAbs(p) {
		return p
	}
	return filepath.Join(base, p)
}

func secretsPath(cfg config.Config) string {
	return resolveAgainst(exeDir(), cfg.SecretsFile, "secrets.dat")
}
func logDirPath(cfg config.Config) string { return resolveAgainst(exeDir(), cfg.LogDir, "logs") }

// stateFilePath is where the last success per job is kept while the
// run-log table is disabled (default logs/__APP__-state.json).
func stateFilePath(cfg config.Config) string {
	if cfg.StateFile == "" {
		return filepath.Join(logDirPath(cfg), "__APP__-state.json")
	}
	return resolveAgainst(exeDir(), cfg.StateFile, "")
}

func logLevel(cfg config.Config) slog.Level {
	if cfg.LogLevel == "debug" {
		return slog.LevelDebug
	}
	return slog.LevelInfo
}

// credentialStore answers from the config's credentials first, then from
// systemd credentials (Linux service with LoadCredentialEncrypted=), then
// from secrets.dat (Windows DPAPI). Logins inline in a DSN need none of it.
func credentialStore(cfg config.Config) secret.Store {
	m := make(map[string]secret.Credential, len(cfg.Credentials))
	for k, c := range cfg.Credentials {
		m[k] = secret.Credential{Username: c.Username, Password: c.Password}
	}
	var store secret.Store = secret.NewFile(secretsPath(cfg), newProtector())
	if dir := credentialsDirectory(); dir != "" {
		store = secret.NewChain(secret.NewCredDir(dir), store)
	}
	return secret.NewOverlay(m, store)
}

// credentialsDirectory is where systemd puts a service's credentials
// ("" when not run by systemd with LoadCredential...=). A seam for tests.
var credentialsDirectory = func() string { return os.Getenv("CREDENTIALS_DIRECTORY") }

func main() { os.Exit(run(os.Args[1:], os.Stdout, os.Stderr)) }

func run(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("__APP__", flag.ContinueOnError)
	fs.SetOutput(stderr)
	fs.Usage = func() { fmt.Fprint(stderr, usage) }
	configPath := fs.String("config", filepath.Join(exeDir(), "__APP__.json"), "path to config file")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	rest := fs.Args()
	if len(rest) == 0 {
		fs.Usage()
		return 2
	}
	cmd, sub := rest[0], rest[1:]
	switch cmd {
	case "version":
		fmt.Fprintf(stdout, "__APP__ %s\n", version)
		return 0
	case "run":
		return runCmd(*configPath, sub, stderr)
	case "trial":
		return trialCmd(*configPath, sub, stdout, stderr)
	case "check":
		return checkCmd(*configPath, sub, stdout, stderr)
	case "secret":
		if len(sub) == 0 || (sub[0] != "set" && sub[0] != "list" && sub[0] != "delete") {
			fmt.Fprintln(stderr, "usage: __APP__ secret set|list|delete [--name <key>]")
			return 2
		}
		if err := runSecret(*configPath, sub, stdinInput, stdout, stderr); err != nil {
			fmt.Fprintf(stderr, "__APP__ secret: %v\n", err)
			return 1
		}
		return 0
	}
	fmt.Fprintf(stderr, "unknown command %q\n", cmd)
	fs.Usage()
	return 2
}

func runSecret(configPath string, args []string, stdin io.Reader, stdout, stderr io.Writer) error {
	cfg, err := config.Load(configPath)
	if err != nil {
		return err
	}
	store := secret.NewFile(secretsPath(cfg), newProtector())
	if args[0] == "list" {
		m, err := store.List()
		if err != nil {
			return err
		}
		keys := make([]string, 0, len(m))
		for k := range m {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			fmt.Fprintf(stdout, "%s\t%s\n", k, m[k])
		}
		return nil
	}
	fs := flag.NewFlagSet("secret "+args[0], flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	name := fs.String("name", "", "credential key, as db secretKey in the config (orange, mpmax)")
	if err := fs.Parse(args[1:]); err != nil {
		return err
	}
	if !config.ValidIdent(*name) {
		return errors.New("--name is required (letters, digits, _), e.g. --name orange")
	}
	if args[0] == "delete" {
		if err := store.Delete(*name); err != nil {
			return err
		}
		fmt.Fprintf(stdout, "deleted %s\n", *name)
		return nil
	}
	cred, err := readCredential(stdin, stderr)
	if err != nil {
		return err
	}
	if err := store.Set(*name, cred); err != nil {
		return err
	}
	fmt.Fprintf(stdout, "stored %s\n", *name)
	return nil
}

// readCredential prompts for username and password; on a terminal the
// password is read without echo.
func readCredential(stdin io.Reader, prompt io.Writer) (secret.Credential, error) {
	if f, ok := stdin.(*os.File); ok && term.IsTerminal(int(f.Fd())) {
		fmt.Fprint(prompt, "Username: ")
		user, err := readLineUnbuffered(stdin)
		if err != nil {
			return secret.Credential{}, fmt.Errorf("read username: %w", err)
		}
		fmt.Fprint(prompt, "Password: ")
		pw, err := term.ReadPassword(int(f.Fd()))
		fmt.Fprintln(prompt)
		if err != nil {
			return secret.Credential{}, fmt.Errorf("read password: %w", err)
		}
		return secret.Credential{Username: user, Password: string(pw)}, nil
	}
	br := bufio.NewReader(stdin)
	fmt.Fprint(prompt, "Username: ")
	user, err := readLine(br)
	if err != nil {
		return secret.Credential{}, fmt.Errorf("read username: %w", err)
	}
	fmt.Fprint(prompt, "Password: ")
	pw, err := readLine(br)
	if err != nil {
		return secret.Credential{}, fmt.Errorf("read password: %w", err)
	}
	return secret.Credential{Username: user, Password: pw}, nil
}

func readLineUnbuffered(r io.Reader) (string, error) {
	var out []byte
	one := make([]byte, 1)
	for {
		n, err := r.Read(one)
		if n == 1 {
			if one[0] == '\n' {
				break
			}
			out = append(out, one[0])
		}
		if err != nil {
			if len(out) == 0 {
				return "", err
			}
			break
		}
	}
	return strings.TrimRight(string(out), "\r"), nil
}

func readLine(r *bufio.Reader) (string, error) {
	s, err := r.ReadString('\n')
	if err != nil && s == "" {
		return "", err
	}
	return strings.TrimRight(s, "\r\n"), nil
}
