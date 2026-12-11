package config

import (
	"os"
	"strings"
	"testing"
)

const valid = `{
  "source": {"dsn": "sqlserver://source-host:1433?database=SRC", "secretKey": "source"},
  "target": {"dsn": "sqlserver://target-host:1433?database=TGT", "secretKey": "target"},
  "lockDatabase": "TGT",
  "job": {"example": true}
}`

func TestParseValidAppliesDefaults(t *testing.T) {
	c, err := Parse([]byte(valid))
	if err != nil {
		t.Fatal(err)
	}
	if c.LogTableEnabled || c.Retry.MaxAttempts != 3 || c.LockWaitMinutes != 30 || c.LogLevel != "info" {
		t.Fatalf("defaults not applied: %+v", c)
	}
}

func TestParseRejects(t *testing.T) {
	cases := map[string]struct{ from, to, want string }{
		"unknown key":       {`"job": {`, `"jbo": {`, "unknown field"},
		"injection lock db": {`"lockDatabase": "TGT"`, `"lockDatabase": "x; DROP"`, "lockDatabase"},
		"non-sqlserver dsn": {`sqlserver://source-host`, `mysql://source-host`, "source.dsn"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			in := strings.Replace(valid, tc.from, tc.to, 1)
			if in == valid {
				t.Fatalf("replacement %q not found", tc.from)
			}
			if _, err := Parse([]byte(in)); err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("err = %v, want it to mention %q", err, tc.want)
			}
		})
	}
}

// Logins inline in the DSN: both forms load.
func TestParseAcceptsInlineLoginDSNs(t *testing.T) {
	in := `{"source": {"dsn": "sqlserver://src_user:fakepw@10.0.0.1:1433?database=SRC"},
	        "target": {"dsn": "server=10.0.0.2;user id=tgt_user;password=fakepw;database=TGT"}}`
	if _, err := Parse([]byte(in)); err != nil {
		t.Fatal(err)
	}
}

func TestDecodeJobRejectsUnknownKeys(t *testing.T) {
	c, err := Parse([]byte(valid))
	if err != nil {
		t.Fatal(err)
	}
	var ok struct {
		Example bool `json:"example"`
	}
	if err := c.DecodeJob(&ok); err != nil || !ok.Example {
		t.Fatalf("%v %+v", err, ok)
	}
	var other struct {
		Other bool `json:"other"`
	}
	if err := c.DecodeJob(&other); err == nil {
		t.Fatal("unknown job key accepted")
	}
}

func TestExampleConfigParses(t *testing.T) {
	b, err := os.ReadFile("../../__APP__.example.json")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Parse(b); err != nil {
		t.Fatalf("__APP__.example.json: %v", err)
	}
}
