package lock

import (
	"testing"
	"time"

	"__APP__/internal/runlog"
)

func TestAcquireResult(t *testing.T) {
	if err := acquireResult("k", 0); err != nil {
		t.Fatal(err)
	}
	for _, r := range []int{-1, -2, -3, -999} {
		if got := runlog.CodeOf(acquireResult("k", r)); got != runlog.CodeLock {
			t.Errorf("r=%d: code %s", r, got)
		}
	}
}

func TestTimeoutMillis(t *testing.T) {
	if got := timeoutMillis(-time.Second); got != 0 {
		t.Fatalf("negative wait -> %d, want 0 (never -1)", got)
	}
	if got := timeoutMillis(30 * time.Minute); got != 1_800_000 {
		t.Fatalf("got %d", got)
	}
}

func TestKey(t *testing.T) {
	if Key("__JOB_KEY__") != "__APP__:__JOB_KEY__" {
		t.Fatal(Key("__JOB_KEY__"))
	}
}
