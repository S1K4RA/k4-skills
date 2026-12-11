package secret

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestCredDirAndChain(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "target"), []byte("tgt_user\nfake-pw-1\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	cd := NewCredDir(dir)
	got, err := cd.Get("target")
	if err != nil || got.Username != "tgt_user" || got.Password != "fake-pw-1" {
		t.Fatalf("Get = %+v, %v", got, err)
	}
	if _, err := cd.Get("source"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("missing key: %v", err)
	}
	if _, err := cd.Get("../etc/passwd"); err == nil {
		t.Fatal("path traversal accepted")
	}
	mem := NewMemory()
	_ = mem.Set("source", Credential{Username: "src_user", Password: "fake-pw-2"})
	ch := NewChain(cd, mem)
	if c, err := ch.Get("source"); err != nil || c.Username != "src_user" {
		t.Fatalf("chain fallthrough: %+v %v", c, err)
	}
	if c, err := ch.Get("target"); err != nil || c.Username != "tgt_user" {
		t.Fatalf("chain first: %+v %v", c, err)
	}
	if _, err := ch.Get("nope"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("chain missing: %v", err)
	}
}
