// Package jobs defines the contract every __APP__ job implements and the
// registry the CLI resolves job keys against.
package jobs

import (
	"context"
	"database/sql"
	"fmt"
	"log/slog"
	"sort"
	"sync"
	"time"

	"__APP__/internal/config"
)

// Job is one database-to-database pull. The orchestrator (internal/run) owns
// the lifecycle: stale sweep, job lock, run-log row, retries and alerts. A
// job only reads the source (Extract) and writes the target inside the
// orchestrator's transaction (Load).
//
// Every error a job returns MUST be a *runlog.Error (or wrap one) whose
// detail holds no row values and no secrets: it goes to VERRORMESSAGE.
type Job interface {
	Key() string
	// Code is the NJOBNAME value in the run-log table.
	Code() uint8
	// Target is the table the job loads (VTABLENAME).
	Target() string
	// PeriodStart returns the start of the period a run starting at start
	// belongs to. It must be pure. The orchestrator skips the run when the
	// log already has a SUCCESS with rows since then (catch-up check;
	// __APP__ run --force skips the check).
	PeriodStart(start time.Time) time.Time
	// PeriodLabel names the period starting at start for log messages
	// (window.PeriodLabel).
	PeriodLabel(start time.Time) string
	// Check validates the target tables (the columns the job writes exist)
	// before any row is read.
	Check(ctx context.Context, target *sql.DB) error
	// Extract reads the source rows. It never writes.
	Extract(ctx context.Context, source *sql.DB) (Batch, error)
	// Load writes b into the target inside tx. It must not commit.
	Load(ctx context.Context, tx *sql.Tx, b Batch, lc LoadContext) (Result, error)
	// Plan describes what Load would do with b, reading the target without
	// writing (__APP__ trial). verbose lists every change.
	Plan(ctx context.Context, target *sql.DB, b Batch, verbose bool) (string, error)
}

// Batch is what Extract read; its type belongs to the job.
type Batch interface {
	// Len is the number of source rows read.
	Len() int
}

// LoadContext is what the orchestrator hands Load.
type LoadContext struct {
	ServiceID string
	// PulledAt is the attempt start, stored in TTANGGALTARIK as WIB wall clock.
	PulledAt time.Time
	Log      *slog.Logger
}

// Result counts what Load did. Read is the number of source rows processed:
// it is NTOTALDATA and what the catch-up check counts, so a run that found
// nothing to change still counts as done.
type Result struct{ Read, Inserted, Updated int }

// Total is the number of source rows processed.
func (r Result) Total() int { return r.Read }

// Factory builds a job from the loaded config.
type Factory func(cfg config.Config) (Job, error)

var (
	mu       sync.RWMutex
	registry = map[string]Factory{}
)

// Register adds a factory. It panics on an empty or duplicate key.
func Register(key string, f Factory) {
	if key == "" {
		panic("jobs: Register with empty key")
	}
	mu.Lock()
	defer mu.Unlock()
	if _, dup := registry[key]; dup {
		panic(fmt.Sprintf("jobs: duplicate key %q", key))
	}
	registry[key] = f
}

// Get returns the factory registered under key.
func Get(key string) (Factory, bool) {
	mu.RLock()
	defer mu.RUnlock()
	f, ok := registry[key]
	return f, ok
}

// Keys returns all registered keys, sorted.
func Keys() []string {
	mu.RLock()
	defer mu.RUnlock()
	ks := make([]string, 0, len(registry))
	for k := range registry {
		ks = append(ks, k)
	}
	sort.Strings(ks)
	return ks
}
