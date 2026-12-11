package runlog

import (
	"errors"
	"strings"
	"testing"
	"time"

	"__APP__/internal/window"
)

func TestNewRejectsUnsafeTableNames(t *testing.T) {
	for _, bad := range []string{"", "a;DROP TABLE x", "a.b.c.d", "a b", "[a]"} {
		if _, err := New(bad); err == nil {
			t.Errorf("New(%q) accepted", bad)
		}
	}
	if _, err := New("TGT.dbo.JOB_LOG"); err != nil {
		t.Fatal(err)
	}
}

func TestServiceIDUsesWIB(t *testing.T) {
	start := time.Date(2026, 12, 24, 23, 30, 0, 0, time.UTC) // 06:30 WIB on the 25th
	if got := ServiceID(1, start, 2); got != "ORG-1-20261225T063000-2" {
		t.Fatalf("ServiceID = %q", got)
	}
}

func TestWallWIB(t *testing.T) {
	in := time.Date(2026, 12, 25, 6, 0, 0, 0, window.Location)
	got := WallWIB(in)
	if got.Location() != time.UTC || got.Hour() != 6 || got.Day() != 25 {
		t.Fatalf("WallWIB = %v", got)
	}
}

func TestErrorMessage(t *testing.T) {
	if got := errorMessage(Errorf(CodeDB, "x")); got != "DB-001: x" {
		t.Fatalf("got %q", got)
	}
	if got := errorMessage(errors.New("boom")); got != "JOB-FAIL-001: boom" {
		t.Fatalf("got %q", got)
	}
	long := errorMessage(Errorf(CodeDB, "%s", strings.Repeat("é", 3000)))
	if len(long) > maxErrorBytes {
		t.Fatalf("len %d", len(long))
	}
}

func TestSuccessMessage(t *testing.T) {
	if got := SuccessMessage("2026-12", 10, 3, 7); got != "Periode 2026-12, 10 data (baru 3, update 7)" {
		t.Fatalf("got %q", got)
	}
}
