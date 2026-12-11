package secret

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

// failProt fails the test if the secrets file is ever decrypted.
type failProt struct{ t *testing.T }

func (p failProt) Protect(b []byte) ([]byte, error) { return b, nil }
func (p failProt) Unprotect([]byte) ([]byte, error) {
	p.t.Error("secrets file decrypted")
	return nil, errors.New("unexpected decrypt")
}

func TestOverlayConfigWins(t *testing.T) {
	fb := NewMemory()
	_ = fb.Set("pasti/M2Z", Credential{Username: "file-user", Password: "file-pw"})
	s := NewOverlay(map[string]Credential{"pasti/M2Z": {Username: "cfg-user", Password: "cfg-pw"}}, fb)
	got, err := s.Get("pasti/M2Z")
	if err != nil {
		t.Fatal(err)
	}
	if got != (Credential{Username: "cfg-user", Password: "cfg-pw"}) {
		t.Fatalf("Get returned the fallback entry (user %q), want the config entry", got.Username)
	}
}

func TestOverlayFallsBack(t *testing.T) {
	fb := NewMemory()
	_ = fb.Set("pasti/M3Z", Credential{Username: "file-user", Password: "file-pw"})
	for name, cfg := range map[string]map[string]Credential{
		"other keys": {"pasti/M2Z": {Username: "cfg-user", Password: "cfg-pw"}},
		"empty":      {},
		"nil":        nil,
	} {
		got, err := NewOverlay(cfg, fb).Get("pasti/M3Z")
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if got != (Credential{Username: "file-user", Password: "file-pw"}) {
			t.Fatalf("%s: Get user %q, want the fallback entry", name, got.Username)
		}
	}
}

// A key in neither store passes the fallback's ErrNotFound through, so the
// orchestrator still reports "AUTH-001: no credential for <key>".
func TestOverlayNotFound(t *testing.T) {
	fb := NewFile(filepath.Join(t.TempDir(), "secrets.dat"), xorProtector{})
	_, err := NewOverlay(map[string]Credential{"pasti/M2Z": {Username: "u", Password: "p"}}, fb).Get("pasti/M5Z")
	if !errors.Is(err, ErrNotFound) {
		t.Fatalf("err = %v, want ErrNotFound", err)
	}
}

// Set, Delete and List act on the fallback only: the secret commands manage
// secrets.dat and never see the config entries.
func TestOverlayDelegatesSetDeleteList(t *testing.T) {
	fb := NewMemory()
	s := NewOverlay(map[string]Credential{"pasti/M2Z": {Username: "cfg-user", Password: "cfg-pw"}}, fb)

	if err := s.Set("db", Credential{Username: "svc", Password: "pw"}); err != nil {
		t.Fatal(err)
	}
	if got, err := fb.Get("db"); err != nil || got.Username != "svc" {
		t.Fatalf("Set did not reach the fallback: %v", err)
	}
	m, err := s.List()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(m, map[string]string{"db": "svc"}) {
		t.Fatalf("List = %v, want only the fallback's entries", m)
	}
	if err := s.Delete("pasti/M2Z"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("Delete of a config-only key: err = %v, want ErrNotFound from the fallback", err)
	}
	if err := s.Delete("db"); err != nil {
		t.Fatal(err)
	}
	if _, err := fb.Get("db"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("Delete did not reach the fallback: %v", err)
	}
	// The config entry is untouched by all of the above.
	if got, err := s.Get("pasti/M2Z"); err != nil || got.Username != "cfg-user" {
		t.Fatalf("config entry lost: %v", err)
	}
}

// With every credential in the config, a missing secrets.dat is never read
// or decrypted and causes no error.
func TestOverlayNoSecretsFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "secrets.dat")
	s := NewOverlay(map[string]Credential{
		"pasti/M2Z": {Username: "cfg-user", Password: "cfg-pw"},
		"db":        {Username: "svc", Password: "db-pw"},
	}, NewFile(path, failProt{t}))
	for _, k := range []string{"pasti/M2Z", "db"} {
		if _, err := s.Get(k); err != nil {
			t.Fatalf("%s: %v", k, err)
		}
	}
	if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("secrets file created (stat err %v)", err)
	}
}

// A password with ", \, ; and @ decoded from __APP__.json JSON comes back
// unchanged.
func TestOverlayPasswordSpecialChars(t *testing.T) {
	const want = `a"b\c;d@e`
	var cfg map[string]Credential
	if err := json.Unmarshal([]byte(`{"pasti/M2Z":{"username":"u@dom\\x","password":"a\"b\\c;d@e"}}`), &cfg); err != nil {
		t.Fatal(err)
	}
	got, err := NewOverlay(cfg, NewMemory()).Get("pasti/M2Z")
	if err != nil {
		t.Fatal(err)
	}
	if got.Password != want || got.Username != `u@dom\x` {
		t.Fatalf("credential changed in transit (password match %v, username %q)", got.Password == want, got.Username)
	}
}
