package runlog

import (
	"context"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestFileStateCatchUp(t *testing.T) {
	f := NewFileState(filepath.Join(t.TempDir(), "__APP__-state.json"))
	ctx := context.Background()
	since := time.Date(2026, 12, 25, 0, 0, 0, 0, time.UTC)
	if hit, err := f.HasSuccessWithRows(ctx, nil, 1, since); hit || err != nil {
		t.Fatalf("empty state: %v %v", hit, err)
	}
	_ = f.Committed(1, "ORG-1-x-1", since.Add(6*time.Hour), 10, "ok")
	if hit, _ := f.HasSuccessWithRows(ctx, nil, 1, since); !hit {
		t.Fatal("success after since not found")
	}
	if hit, _ := f.HasSuccessWithRows(ctx, nil, 1, since.AddDate(0, 1, 0)); hit {
		t.Fatal("success of the previous period counted")
	}
	if hit, _ := f.HasSuccessWithRows(ctx, nil, 2, since); hit {
		t.Fatal("other job counted")
	}
	_ = f.Committed(1, "ORG-1-y-1", since.Add(7*time.Hour), 0, "empty")
	if hit, _ := f.HasSuccessWithRows(ctx, nil, 1, since); hit {
		t.Fatal("success without rows counted")
	}
	b, _ := os.ReadFile(f.Path())
	if len(b) == 0 {
		t.Fatal("state file not written")
	}
	_ = os.WriteFile(f.Path(), []byte("{broken"), 0o644)
	if _, err := f.HasSuccessWithRows(ctx, nil, 1, since); err == nil {
		t.Fatal("corrupt file not reported (the check must fail open)")
	}
}

func TestStatusValues(t *testing.T) {
	if StatusFailed != 0 || StatusSuccess != 1 || StatusRunning != 2 {
		t.Fatal("status codes changed: 0 = fail, 1 = success, 2 = running")
	}
}
