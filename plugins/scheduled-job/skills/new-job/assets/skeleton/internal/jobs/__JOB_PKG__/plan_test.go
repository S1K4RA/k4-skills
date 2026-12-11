package __JOB_PKG__

import (
	"strings"
	"testing"

	"__APP__/internal/runlog"
)

// TODO(job): one test per business rule, with cases taken from real data
// (read through dbhub, never copied from production into fixtures as-is).

func TestBuildPlanInsertUpdateUnchanged(t *testing.T) {
	src := Source{Rows: []Row{{"A1", "Alpha"}, {"B2 ", "Beta (new)"}, {"C3", "Gamma"}}}
	tgt := []Row{{"B2", "Beta"}, {"C3", "Gamma "}, {"Z9", "Only in target"}}
	p, err := BuildPlan(src, tgt)
	if err != nil {
		t.Fatal(err)
	}
	n := p.Count()
	if n[Insert] != 1 || n[Update] != 1 || n[Unchanged] != 1 {
		t.Fatalf("counts %v: %+v", n, p.Changes)
	}
	for _, c := range p.Changes {
		if c.Key == "Z9" {
			t.Fatal("a target-only row must never be touched (nothing is deleted)")
		}
	}
}

func TestBuildPlanRejectsDuplicateAndEmptyKeysWithoutValues(t *testing.T) {
	_, err := BuildPlan(Source{Rows: []Row{{"A1", "secret-name"}, {"A1 ", "x"}}}, nil)
	if runlog.CodeOf(err) != runlog.CodeData || strings.Contains(err.Error(), "secret-name") {
		t.Fatalf("duplicate: %v", err)
	}
	if _, err := BuildPlan(Source{Rows: []Row{{" ", "x"}}}, nil); runlog.CodeOf(err) != runlog.CodeData {
		t.Fatalf("empty key: %v", err)
	}
}

func TestBuildPlanRejectsDuplicateTargetKeys(t *testing.T) {
	_, err := BuildPlan(Source{Rows: []Row{{"A1", "x"}}}, []Row{{"A1", "one"}, {" A1", "two"}})
	if runlog.CodeOf(err) != runlog.CodeData {
		t.Fatalf("duplicate target key: %v", err)
	}
}

func TestBuildPlanIsIdempotent(t *testing.T) {
	src := Source{Rows: []Row{{"A1", "Alpha"}, {"B2", "Beta"}}}
	p, _ := BuildPlan(src, nil)
	var tgt []Row
	for _, c := range p.Changes {
		tgt = append(tgt, Row{Key: c.Key, Name: c.Name})
	}
	p2, _ := BuildPlan(src, tgt)
	if n := p2.Count(); n[Insert]+n[Update] != 0 {
		t.Fatalf("second run would change rows: %v", n)
	}
}

func TestSettingsValidation(t *testing.T) {
	ok := Settings{SourceTable: "SRC.dbo.T", SourceKey: "id", SourceName: "name", TargetTable: "TGT.dbo.T", TargetKey: "ID", TargetName: "NAME"}
	if err := ok.validate(); err != nil {
		t.Fatal(err)
	}
	bad := ok
	bad.TargetTable = "x; DROP TABLE y"
	if err := bad.validate(); err == nil {
		t.Fatal("unsafe table name accepted")
	}
}
