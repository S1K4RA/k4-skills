package retry

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"testing"
	"time"

	"__APP__/internal/runlog"
)

var def = Policy{MaxAttempts: 3, Backoff: []time.Duration{5 * time.Minute, 15 * time.Minute, 45 * time.Minute}}

type recorder struct{ sleeps []time.Duration }

func (r *recorder) sleep(_ context.Context, d time.Duration) error {
	r.sleeps = append(r.sleeps, d)
	return nil
}

func failing(code runlog.Code) func(context.Context, int) error {
	return func(context.Context, int) error { return runlog.Errorf(code, "boom") }
}

func TestRetryTransientThenSuccess(t *testing.T) {
	r := &recorder{}
	n, err := Do(context.Background(), def, r.sleep, func(_ context.Context, n int) error {
		if n == 1 {
			return runlog.Errorf(runlog.CodeSource, "x")
		}
		return nil
	})
	if err != nil || n != 2 {
		t.Fatalf("n=%d err=%v", n, err)
	}
	if !reflect.DeepEqual(r.sleeps, []time.Duration{5 * time.Minute}) {
		t.Fatalf("sleeps=%v", r.sleeps)
	}
}

func TestRetryExhausted(t *testing.T) {
	r := &recorder{}
	n, err := Do(context.Background(), def, r.sleep, failing(runlog.CodeSource))
	if n != 3 || runlog.CodeOf(err) != runlog.CodeSource {
		t.Fatalf("n=%d err=%v", n, err)
	}
	if !reflect.DeepEqual(r.sleeps, []time.Duration{5 * time.Minute, 15 * time.Minute}) {
		t.Fatalf("sleeps=%v", r.sleeps)
	}
}

func TestRetryAuthStopsAfterOneMore(t *testing.T) {
	r := &recorder{}
	n, err := Do(context.Background(), def, r.sleep, failing(runlog.CodeAuth))
	if n != 2 || runlog.CodeOf(err) != runlog.CodeAuth {
		t.Fatalf("n=%d err=%v", n, err)
	}
	if len(r.sleeps) != 1 {
		t.Fatalf("sleeps=%v", r.sleeps)
	}
}

func TestRetryContextCancelled(t *testing.T) {
	calls := 0
	sleep := func(context.Context, time.Duration) error { return context.Canceled }
	n, err := Do(context.Background(), def, sleep, func(context.Context, int) error {
		calls++
		return runlog.Errorf(runlog.CodeSource, "x")
	})
	if !errors.Is(err, context.Canceled) || n != 1 || calls != 1 {
		t.Fatalf("n=%d calls=%d err=%v", n, calls, err)
	}
}

func TestRetryReusesLastBackoff(t *testing.T) {
	r := &recorder{}
	p := Policy{MaxAttempts: 5, Backoff: []time.Duration{time.Minute, 2 * time.Minute}}
	n, _ := Do(context.Background(), p, r.sleep, failing(runlog.CodeSource))
	want := []time.Duration{time.Minute, 2 * time.Minute, 2 * time.Minute, 2 * time.Minute}
	if n != 5 || !reflect.DeepEqual(r.sleeps, want) {
		t.Fatalf("n=%d sleeps=%v", n, r.sleeps)
	}
}

func TestRetryEmptyBackoffAndZeroAttempts(t *testing.T) {
	r := &recorder{}
	n, err := Do(context.Background(), Policy{MaxAttempts: 2}, r.sleep, failing(runlog.CodeSource))
	if n != 2 || err == nil || len(r.sleeps) != 0 {
		t.Fatalf("n=%d err=%v sleeps=%v", n, err, r.sleeps)
	}
	n, _ = Do(context.Background(), Policy{}, r.sleep, failing(runlog.CodeSource))
	if n != 1 {
		t.Fatalf("zero MaxAttempts: n=%d", n)
	}
}

func TestRetryWrappedAuthStops(t *testing.T) {
	r := &recorder{}
	n, _ := Do(context.Background(), def, r.sleep, func(context.Context, int) error {
		return fmt.Errorf("wrap: %w", runlog.Errorf(runlog.CodeAuth, "x"))
	})
	if n != 2 {
		t.Fatalf("n=%d", n)
	}
}

// The spec: after an AUTH-001 failure at most one further attempt is made,
// whatever that attempt's outcome, counted from the FIRST auth failure.
func TestRetryAuthRuleSequences(t *testing.T) {
	const (
		A = runlog.CodeAuth
		H = runlog.CodeSource
		D = runlog.CodeData
	)
	cases := []struct {
		name  string
		codes []runlog.Code
		max   int
		want  int
	}{
		{"AUTH, AUTH", []runlog.Code{A, A, A}, 3, 2},
		{"AUTH, API", []runlog.Code{A, H, H}, 3, 2},
		{"API, AUTH, x", []runlog.Code{H, A, D}, 3, 3},
		{"API, AUTH, AUTH", []runlog.Code{H, A, A}, 3, 3},
		{"API, API, API", []runlog.Code{H, H, H}, 3, 3},
		{"API, AUTH, API, API (max 5)", []runlog.Code{H, A, H, H, H}, 5, 3},
	}
	for _, c := range cases {
		r := &recorder{}
		var calls int
		n, err := Do(context.Background(), Policy{MaxAttempts: c.max, Backoff: def.Backoff}, r.sleep, func(_ context.Context, n int) error {
			calls++
			return runlog.Errorf(c.codes[n-1], "x")
		})
		if n != c.want || calls != c.want {
			t.Errorf("%s: n=%d calls=%d, want %d", c.name, n, calls, c.want)
		}
		if got := runlog.CodeOf(err); got != c.codes[c.want-1] {
			t.Errorf("%s: last code %s, want %s", c.name, got, c.codes[c.want-1])
		}
		if len(r.sleeps) != c.want-1 {
			t.Errorf("%s: sleeps %v", c.name, r.sleeps)
		}
	}
}

// AUTH then success: the further attempt is allowed and succeeds.
func TestRetryAuthThenSuccess(t *testing.T) {
	r := &recorder{}
	n, err := Do(context.Background(), def, r.sleep, func(_ context.Context, n int) error {
		if n == 1 {
			return runlog.Errorf(runlog.CodeAuth, "x")
		}
		return nil
	})
	if n != 2 || err != nil {
		t.Fatalf("n=%d err=%v", n, err)
	}
}

func TestDoStopsOnPermanentErrors(t *testing.T) {
	for _, code := range []runlog.Code{runlog.CodeConfig, runlog.CodeData} {
		calls := 0
		n, err := Do(context.Background(), Policy{MaxAttempts: 3}, func(context.Context, time.Duration) error { return nil },
			func(context.Context, int) error { calls++; return runlog.Errorf(code, "x") })
		if n != 1 || calls != 1 || runlog.CodeOf(err) != code {
			t.Fatalf("%s: n=%d calls=%d err=%v", code, n, calls, err)
		}
	}
}
