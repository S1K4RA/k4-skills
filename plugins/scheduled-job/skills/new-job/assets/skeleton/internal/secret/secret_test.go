package secret

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

type xorProtector struct{}

func (xorProtector) Protect(b []byte) ([]byte, error)   { return xor(b), nil }
func (xorProtector) Unprotect(b []byte) ([]byte, error) { return xor(b), nil }

func xor(b []byte) []byte {
	out := make([]byte, len(b))
	for i, c := range b {
		out[i] = c ^ 0x5a
	}
	return out
}

type failProtector struct{}

func (failProtector) Protect(b []byte) ([]byte, error) { return b, nil }
func (failProtector) Unprotect(b []byte) ([]byte, error) {
	return nil, errors.New("decrypt failed")
}

func newTestFile(t *testing.T) (*File, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "secrets.dat")
	return NewFile(path, xorProtector{}), path
}

func TestKey(t *testing.T) {
	if got := Key("PASTI", "M2Z"); got != "pasti/M2Z" {
		t.Errorf("got %q", got)
	}
	if got := Key("db", ""); got != "db" {
		t.Errorf("got %q", got)
	}
}

func TestFileRoundTrip(t *testing.T) {
	f, path := newTestFile(t)
	want := Credential{Username: "u1", Password: "S3cr3t!"}
	if err := f.Set("pasti/M2Z", want); err != nil {
		t.Fatal(err)
	}
	got, err := NewFile(path, xorProtector{}).Get("pasti/M2Z")
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Errorf("got %+v want %+v", got, want)
	}
}

func TestFileIsNotPlaintext(t *testing.T) {
	f, path := newTestFile(t)
	if err := f.Set("pasti/M2Z", Credential{Username: "u1", Password: "S3cr3t!"}); err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, s := range []string{"S3cr3t!", "pasti/M2Z"} {
		if bytes.Contains(raw, []byte(s)) {
			t.Errorf("file contains %q", s)
		}
	}
}

func TestFileMissingKey(t *testing.T) {
	f, _ := newTestFile(t)
	if err := f.Set("a", Credential{Username: "u"}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.Get("nope"); !errors.Is(err, ErrNotFound) {
		t.Errorf("got %v", err)
	}
	if err := f.Delete("nope"); !errors.Is(err, ErrNotFound) {
		t.Errorf("delete got %v", err)
	}
}

func TestFileMissingFileIsEmpty(t *testing.T) {
	f, path := newTestFile(t)
	m, err := f.List()
	if err != nil || len(m) != 0 {
		t.Fatalf("m=%v err=%v", m, err)
	}
	if _, err := os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("file should not exist yet")
	}
	if err := f.Set("db", Credential{Username: "sa", Password: "p"}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(path); err != nil {
		t.Fatal(err)
	}
}

func TestListHidesPasswords(t *testing.T) {
	f, _ := newTestFile(t)
	_ = f.Set("pasti/M2Z", Credential{Username: "u1", Password: "p1"})
	_ = f.Set("myhero/M3Z", Credential{Username: "u2", Password: "p2"})
	m, err := f.List()
	if err != nil {
		t.Fatal(err)
	}
	if len(m) != 2 || m["pasti/M2Z"] != "u1" || m["myhero/M3Z"] != "u2" {
		t.Errorf("got %v", m)
	}
}

func TestDeleteRemovesEntry(t *testing.T) {
	f, _ := newTestFile(t)
	_ = f.Set("a", Credential{Username: "u"})
	if err := f.Delete("a"); err != nil {
		t.Fatal(err)
	}
	if _, err := f.Get("a"); !errors.Is(err, ErrNotFound) {
		t.Errorf("got %v", err)
	}
}

func TestUnprotectFailureIsOpaque(t *testing.T) {
	path := filepath.Join(t.TempDir(), "secrets.dat")
	content := []byte("SENSITIVEBYTES")
	if err := os.WriteFile(path, content, 0o600); err != nil {
		t.Fatal(err)
	}
	_, err := NewFile(path, failProtector{}).Get("x")
	if err == nil {
		t.Fatal("expected error")
	}
	if bytes.Contains([]byte(err.Error()), content) {
		t.Errorf("error leaks file bytes: %v", err)
	}
}

func TestAtomicWrite(t *testing.T) {
	f, path := newTestFile(t)
	if err := f.Set("a", Credential{Username: "u1", Password: "p1"}); err != nil {
		t.Fatal(err)
	}
	before, _ := os.ReadFile(path)

	var gotOld, gotNew string
	f.rename = func(old, new string) error {
		gotOld, gotNew = old, new
		return errors.New("rename failed")
	}
	if err := f.Set("b", Credential{Username: "u2", Password: "p2"}); err == nil {
		t.Fatal("expected error")
	}
	if gotOld != path+".tmp" || gotNew != path {
		t.Errorf("rename(%q,%q)", gotOld, gotNew)
	}
	after, _ := os.ReadFile(path)
	if !bytes.Equal(before, after) {
		t.Error("original file changed")
	}
}

// R14: a later save must keep the locked-down DACL of the existing file, so
// the ACL is copied from the target onto the tmp file BEFORE the rename.
func TestSaveCopiesACLBeforeRename(t *testing.T) {
	f, path := newTestFile(t)
	var events []string
	f.copyACL = func(from, to string) error {
		events = append(events, "copyACL("+from+","+to+")")
		return nil
	}
	f.rename = func(old, new string) error {
		events = append(events, "rename")
		return os.Rename(old, new)
	}

	// No target yet: nothing to copy.
	if err := f.Set("a", Credential{Username: "u1", Password: "p1"}); err != nil {
		t.Fatal(err)
	}
	if len(events) != 1 || events[0] != "rename" {
		t.Fatalf("first save events %v, want only rename", events)
	}

	events = nil
	if err := f.Set("b", Credential{Username: "u2", Password: "p2"}); err != nil {
		t.Fatal(err)
	}
	want := []string{"copyACL(" + path + "," + path + ".tmp)", "rename"}
	if len(events) != 2 || events[0] != want[0] || events[1] != want[1] {
		t.Fatalf("events %v, want %v", events, want)
	}

	events = nil
	if err := f.Delete("a"); err != nil {
		t.Fatal(err)
	}
	if len(events) != 2 || events[0] != want[0] {
		t.Fatalf("delete events %v, want %v", events, want)
	}
}

// Fail closed: when the ACL cannot be copied the old file stays and no
// rename happens.
func TestSaveACLFailureKeepsOldFile(t *testing.T) {
	f, path := newTestFile(t)
	if err := f.Set("a", Credential{Username: "u1", Password: "p1"}); err != nil {
		t.Fatal(err)
	}
	before, _ := os.ReadFile(path)
	renamed := false
	f.rename = func(string, string) error { renamed = true; return nil }
	f.copyACL = func(string, string) error { return errors.New("access denied") }
	if err := f.Set("b", Credential{Username: "u2", Password: "p2"}); err == nil {
		t.Fatal("expected error")
	}
	if renamed {
		t.Fatal("renamed despite ACL copy failure")
	}
	after, _ := os.ReadFile(path)
	if !bytes.Equal(before, after) {
		t.Error("original file changed")
	}
	if _, err := os.Stat(path + ".tmp"); !os.IsNotExist(err) {
		t.Errorf("tmp file left behind: %v", err)
	}
}

func TestMemory(t *testing.T) {
	var s Store = NewMemory()
	_ = s.Set("a", Credential{Username: "u", Password: "p"})
	c, err := s.Get("a")
	if err != nil || c.Password != "p" {
		t.Fatal(c, err)
	}
	if _, err := s.Get("z"); !errors.Is(err, ErrNotFound) {
		t.Error(err)
	}
	if m, _ := s.List(); m["a"] != "u" {
		t.Error(m)
	}
	if err := s.Delete("a"); err != nil {
		t.Error(err)
	}
	if err := s.Delete("a"); !errors.Is(err, ErrNotFound) {
		t.Error(err)
	}
}
