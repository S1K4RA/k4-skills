// Package retry runs an attempt function with bounded retries and backoff.
package retry

import (
	"context"
	"fmt"
	"time"

	"__APP__/internal/runlog"
)

// Policy bounds the retries. MaxAttempts <= 0 means 1. When the wait index
// runs past Backoff the last entry is reused; an empty Backoff means no wait.
type Policy struct {
	MaxAttempts int
	Backoff     []time.Duration
}

func (p Policy) wait(i int) time.Duration {
	if len(p.Backoff) == 0 {
		return 0
	}
	if i >= len(p.Backoff) {
		i = len(p.Backoff) - 1
	}
	return p.Backoff[i]
}

// Do calls attempt with n = 1, 2, ... until it succeeds or attempts run out.
// It returns the number of attempts made and the last error. After the first
// AUTH-001 failure (attempt authAt) at most one further attempt is made,
// whatever its outcome: the loop stops once n > authAt. It never sleeps after
// the final attempt. If sleep
// fails (e.g. context cancelled) the loop stops and that error is returned,
// wrapped so errors.Is still matches it.
func Do(ctx context.Context, p Policy, sleep func(context.Context, time.Duration) error, attempt func(ctx context.Context, n int) error) (int, error) {
	max := p.MaxAttempts
	if max <= 0 {
		max = 1
	}
	var err error
	authAt := 0 // attempt index of the first AUTH-001 failure; 0 = none yet
	for n := 1; n <= max; n++ {
		if err = attempt(ctx, n); err == nil {
			return n, nil
		}
		// A bad mapping or bad source data fails the same way on every
		// attempt: stop instead of waiting through the backoff.
		if c := runlog.CodeOf(err); c == runlog.CodeConfig || c == runlog.CodeData {
			return n, err
		}
		if authAt == 0 && runlog.CodeOf(err) == runlog.CodeAuth {
			authAt = n
		}
		if n == max || (authAt > 0 && n > authAt) {
			return n, err
		}
		var serr error
		if d := p.wait(n - 1); d > 0 {
			serr = sleep(ctx, d)
		} else {
			serr = ctx.Err()
		}
		if serr != nil {
			return n, fmt.Errorf("retry wait after attempt %d: %w", n, serr)
		}
	}
	return max, err
}
