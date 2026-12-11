package logx

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"testing"
	"time"

	"__APP__/internal/window"
)

// pruneNow is 2026-11-17 10:00 WIB.
var pruneNow = time.Date(2026, 11, 17, 10, 0, 0, 0, window.Location)

// touch creates empty files (and any parent directories) under dir.
func touch(t *testing.T, dir string, names ...string) {
	t.Helper()
	for _, n := range names {
		p := filepath.Join(dir, n)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

// exists reports whether dir/name exists, failing the test on other errors.
func exists(t *testing.T, dir, name string) bool {
	t.Helper()
	_, err := os.Stat(filepath.Join(dir, name))
	if errors.Is(err, fs.ErrNotExist) {
		return false
	}
	if err != nil {
		t.Fatal(err)
	}
	return true
}

func TestPruneDeletesOldKeepsRecent(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20260801.log", "__APP__-20260901.log")
	removed, err := Prune(dir, pruneNow, 90)
	if err != nil {
		t.Fatal(err)
	}
	if removed != 1 {
		t.Errorf("removed = %d, want 1", removed)
	}
	if exists(t, dir, "__APP__-20260801.log") {
		t.Error("__APP__-20260801.log was kept")
	}
	if !exists(t, dir, "__APP__-20260901.log") {
		t.Error("__APP__-20260901.log was deleted")
	}
}

// 2026-08-19 is exactly 90 days before 2026-11-17: kept. One day earlier is
// deleted.
func TestPruneBoundary(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20260819.log", "__APP__-20260818.log")
	removed, err := Prune(dir, pruneNow, 90)
	if err != nil {
		t.Fatal(err)
	}
	if removed != 1 {
		t.Errorf("removed = %d, want 1", removed)
	}
	if !exists(t, dir, "__APP__-20260819.log") {
		t.Error("__APP__-20260819.log (exactly 90 days old) was deleted")
	}
	if exists(t, dir, "__APP__-20260818.log") {
		t.Error("__APP__-20260818.log (91 days old) was kept")
	}
}

// The cutoff is the WIB date: at 2026-11-17 02:00 WIB (still 2026-11-16 in
// UTC) a file dated 2026-08-18 is already 91 WIB days old.
func TestPruneUsesWIBDate(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20260818.log")
	now := time.Date(2026, 11, 16, 19, 0, 0, 0, time.UTC) // 2026-11-17 02:00 WIB
	if _, err := Prune(dir, now, 90); err != nil {
		t.Fatal(err)
	}
	if exists(t, dir, "__APP__-20260818.log") {
		t.Error("cutoff used the UTC date instead of the WIB date")
	}
}

func TestPruneIgnoresOtherFiles(t *testing.T) {
	dir := t.TempDir()
	keep := []string{
		"__APP__-latest.log",
		"other.log",
		"archive/__APP__-20200101.log",
		"__APP__-20200101.log.bak",
		"x__APP__-20200101.log",
		"__APP__-2020010.log",
		"__APP__-202001011.log",
		"SEINJOB-20200101.log",
	}
	touch(t, dir, keep...)
	// A directory whose name matches the pattern is not a regular file.
	if err := os.Mkdir(filepath.Join(dir, "__APP__-20200102.log"), 0o755); err != nil {
		t.Fatal(err)
	}
	removed, err := Prune(dir, pruneNow, 90)
	if err != nil {
		t.Fatal(err)
	}
	if removed != 0 {
		t.Errorf("removed = %d, want 0", removed)
	}
	for _, n := range append(keep, "archive", "__APP__-20200102.log") {
		if !exists(t, dir, n) {
			t.Errorf("%s was deleted", n)
		}
	}
}

func TestPruneSkipsUnparsableDate(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20261399.log", "__APP__-20200101.log")
	removed, err := Prune(dir, pruneNow, 90)
	if err != nil {
		t.Fatalf("err = %v, want nil", err)
	}
	if removed != 1 {
		t.Errorf("removed = %d, want 1 (only the parsable old file)", removed)
	}
	if !exists(t, dir, "__APP__-20261399.log") {
		t.Error("__APP__-20261399.log was deleted")
	}
}

func TestPruneMissingDir(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "absent")
	removed, err := Prune(dir, pruneNow, 90)
	if removed != 0 || err != nil {
		t.Fatalf("Prune(missing) = %d, %v; want 0, nil", removed, err)
	}
	if exists(t, filepath.Dir(dir), "absent") {
		t.Error("Prune created the missing directory")
	}
}

// With the default retention of 90 days, today's file and one 89 days old
// both stay.
func TestPruneKeepsToday(t *testing.T) {
	cfg := struct{ LogRetentionDays int }{90}
	dir := t.TempDir()
	touch(t, dir, "__APP__-20261117.log", "__APP__-20260820.log")
	removed, err := Prune(dir, pruneNow, cfg.LogRetentionDays)
	if err != nil {
		t.Fatal(err)
	}
	if removed != 0 || !exists(t, dir, "__APP__-20261117.log") || !exists(t, dir, "__APP__-20260820.log") {
		t.Fatalf("removed = %d; today's or an 89-day-old file was deleted", removed)
	}

	if _, err := Prune(dir, pruneNow, 0); err != nil {
		t.Fatal(err)
	}
	if !exists(t, dir, "__APP__-20261117.log") {
		t.Error("keepDays 0 deleted today's file")
	}
}

// A failed delete is reported, and the other old files are still removed.
func TestPruneContinuesPastDeleteError(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20200101.log", "__APP__-20200103.log")
	old := remove
	t.Cleanup(func() { remove = old })
	remove = func(p string) error {
		if filepath.Base(p) == "__APP__-20200101.log" {
			return errors.New("locked")
		}
		return os.Remove(p)
	}
	removed, err := Prune(dir, pruneNow, 90)
	if err == nil {
		t.Fatal("err = nil, want the delete error")
	}
	if removed != 1 || exists(t, dir, "__APP__-20200103.log") {
		t.Errorf("removed = %d; the second old file should still be deleted", removed)
	}
}

// QC F10: a negative keepDays would move the cutoff into the future. It is
// rejected without deleting anything, and today's file stays.
func TestPruneRejectsNegativeKeepDays(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20261117.log", "__APP__-20261118.log", "__APP__-20200101.log")
	removed, err := Prune(dir, pruneNow, -1)
	if err == nil {
		t.Fatal("err = nil, want an error for keepDays -1")
	}
	if removed != 0 {
		t.Errorf("removed = %d, want 0", removed)
	}
	for _, n := range []string{"__APP__-20261117.log", "__APP__-20261118.log", "__APP__-20200101.log"} {
		if !exists(t, dir, n) {
			t.Errorf("%s was deleted", n)
		}
	}
}

// keepDays 0 keeps today's file and removes yesterday's.
func TestPruneKeepDaysZero(t *testing.T) {
	dir := t.TempDir()
	touch(t, dir, "__APP__-20261117.log", "__APP__-20261116.log")
	removed, err := Prune(dir, pruneNow, 0)
	if err != nil {
		t.Fatal(err)
	}
	if removed != 1 {
		t.Errorf("removed = %d, want 1", removed)
	}
	if !exists(t, dir, "__APP__-20261117.log") {
		t.Error("keepDays 0 deleted today's file")
	}
	if exists(t, dir, "__APP__-20261116.log") {
		t.Error("keepDays 0 kept yesterday's file")
	}
}

// A file dated after today (WIB) is never removed, whatever keepDays is.
func TestPruneNeverRemovesFutureFiles(t *testing.T) {
	for _, keep := range []int{0, 1, 90} {
		dir := t.TempDir()
		touch(t, dir, "__APP__-20261118.log", "__APP__-20991231.log")
		if _, err := Prune(dir, pruneNow, keep); err != nil {
			t.Fatalf("keepDays %d: %v", keep, err)
		}
		for _, n := range []string{"__APP__-20261118.log", "__APP__-20991231.log"} {
			if !exists(t, dir, n) {
				t.Errorf("keepDays %d deleted future file %s", keep, n)
			}
		}
	}
}
