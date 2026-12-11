package runlog

import (
	"errors"
	"fmt"
	"testing"
)

func TestCodeOf(t *testing.T) {
	e := Errorf(CodeDB, "insert failed")
	if got := e.Error(); got != "DB-001: insert failed" {
		t.Fatalf("Error() = %q", got)
	}
	if got := CodeOf(fmt.Errorf("wrap: %w", e)); got != CodeDB {
		t.Fatalf("CodeOf(wrapped) = %s", got)
	}
	if got := CodeOf(errors.New("plain")); got != CodeFail {
		t.Fatalf("CodeOf(plain) = %s, want %s", got, CodeFail)
	}
}
