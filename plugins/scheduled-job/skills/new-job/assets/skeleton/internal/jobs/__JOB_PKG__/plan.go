package __JOB_PKG__

import (
	"fmt"
	"sort"
	"strings"

	"__APP__/internal/runlog"
)

// TODO(job): this file holds the job's RULES, as pure functions with no
// database access, so every rule is unit-tested (plan_test.go). The example
// syncs rows by key: insert new keys, update a changed name, never delete.
// Replace Row, BuildPlan and Report with the real rules agreed with the user.

// Row is one record on either side.
type Row struct {
	Key  string
	Name string
}

// Source is what Extract read. Len is the number of source rows (NTOTALDATA,
// and what the catch-up check counts).
type Source struct{ Rows []Row }

func (s Source) Len() int { return len(s.Rows) }

// Action is what a plan does with one row.
type Action string

const (
	Insert    Action = "insert"
	Update    Action = "update"
	Unchanged Action = "unchanged"
)

// Change is one planned action.
type Change struct {
	Action  Action
	Key     string
	OldName string
	Name    string
}

// Plan is everything one run does, in order.
type Plan struct{ Changes []Change }

// Count returns how many changes of each action p holds.
func (p Plan) Count() map[Action]int {
	n := map[Action]int{}
	for _, c := range p.Changes {
		n[c.Action]++
	}
	return n
}

// normKey makes keys comparable: surrounding spaces never count (SQL Server
// pads CHAR columns and ignores trailing spaces in "=").
func normKey(s string) string { return strings.TrimSpace(s) }

// BuildPlan compares the source with the target. A source key seen twice is
// DATA-001 (the run must not guess which row wins); the error names the key
// position, never a value.
func BuildPlan(src Source, target []Row) (Plan, error) {
	have := map[string]Row{}
	for i, r := range target {
		k := normKey(r.Key)
		if _, dup := have[k]; dup && k != "" {
			// An update would hit several rows: stop and let a person decide.
			return Plan{}, runlog.Errorf(runlog.CodeData, "target row %d repeats a key that another target row has", i+1)
		}
		have[k] = r
	}
	seen := map[string]int{}
	rows := append([]Row(nil), src.Rows...)
	sort.SliceStable(rows, func(i, j int) bool { return normKey(rows[i].Key) < normKey(rows[j].Key) })
	var p Plan
	for i, r := range rows {
		k := normKey(r.Key)
		if k == "" {
			return Plan{}, runlog.Errorf(runlog.CodeData, "source row %d has an empty key", i+1)
		}
		if first, dup := seen[k]; dup {
			return Plan{}, runlog.Errorf(runlog.CodeData, "source rows %d and %d have the same key", first, i+1)
		}
		seen[k] = i + 1
		t, ok := have[k]
		switch {
		case !ok:
			p.Changes = append(p.Changes, Change{Action: Insert, Key: k, Name: r.Name})
		case strings.TrimSpace(t.Name) != strings.TrimSpace(r.Name):
			p.Changes = append(p.Changes, Change{Action: Update, Key: k, OldName: t.Name, Name: r.Name})
		default:
			p.Changes = append(p.Changes, Change{Action: Unchanged, Key: k, Name: r.Name})
		}
	}
	return p, nil
}

// Report renders p for "trial": counts, and with verbose every change.
func (p Plan) Report(verbose bool) string {
	var b strings.Builder
	n := p.Count()
	fmt.Fprintf(&b, "rows: %d insert, %d update, %d unchanged\n", n[Insert], n[Update], n[Unchanged])
	if !verbose {
		return b.String()
	}
	for _, c := range p.Changes {
		switch c.Action {
		case Insert:
			fmt.Fprintf(&b, "  + %s  %q\n", c.Key, c.Name)
		case Update:
			fmt.Fprintf(&b, "  ~ %s  %q -> %q\n", c.Key, strings.TrimSpace(c.OldName), c.Name)
		}
	}
	return b.String()
}
