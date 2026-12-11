package sqlsrv

import (
	"errors"
	"net/url"
	"strings"
	"testing"

	mssql "github.com/microsoft/go-mssqldb"

	"__APP__/internal/config"
	"__APP__/internal/runlog"
	"__APP__/internal/secret"
)

func TestDSNInjectsCredentialWithEscaping(t *testing.T) {
	store := secret.NewMemory()
	_ = store.Set("orange", secret.Credential{Username: "svc", Password: "p@ss:w/rd;?"})
	got, err := DSN(config.DB{DSN: "sqlserver://h:1433?database=orange_prod", SecretKey: "orange"}, store)
	if err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(got)
	if err != nil {
		t.Fatal(err)
	}
	if pw, _ := u.User.Password(); u.User.Username() != "svc" || pw != "p@ss:w/rd;?" || u.Host != "h:1433" {
		t.Fatalf("DSN does not round-trip the credential")
	}
}

func TestDSNMissingCredentialIsAuthAndHidesDSN(t *testing.T) {
	_, err := DSN(config.DB{DSN: "sqlserver://secret-host?database=x", SecretKey: "mpmax"}, secret.NewMemory())
	if runlog.CodeOf(err) != runlog.CodeAuth || strings.Contains(err.Error(), "secret-host") {
		t.Fatalf("err = %v", err)
	}
}

func TestDBErrorDropsDriverText(t *testing.T) {
	err := DBError(runlog.CodeDB, mssql.Error{Number: 18456, State: 1, Message: "Login failed for user 'bob'."}, "connect failed")
	if strings.Contains(err.Error(), "bob") || runlog.CodeOf(err) != runlog.CodeAuth {
		t.Fatalf("err = %v", err)
	}
	err = DBError(runlog.CodeSource, errors.New("row value 12345"), "read failed")
	if err.Error() != "SRC-001: read failed" {
		t.Fatalf("err = %v", err)
	}
}

func TestParseName(t *testing.T) {
	n, err := ParseName("TGT.dbo.DEPARTMENT")
	if err != nil || n.String() != "[TGT].[dbo].[DEPARTMENT]" {
		t.Fatalf("%v %v", n, err)
	}
	n, _ = ParseName("organization_unit_tbl")
	if n.String() != "[dbo].[organization_unit_tbl]" {
		t.Fatal(n.String())
	}
	if _, err := ParseName("a];DROP"); err == nil {
		t.Fatal("accepted unsafe name")
	}
}

func TestRenderType(t *testing.T) {
	cases := []struct {
		typ        string
		max        int16
		prec, scal uint8
		want       string
	}{
		{"nvarchar", 200, 0, 0, "nvarchar(100)"},
		{"varchar", -1, 0, 0, "varchar(max)"},
		{"decimal", 9, 18, 2, "decimal(18,2)"},
		{"datetime2", 8, 27, 7, "datetime2(7)"},
		{"uniqueidentifier", 16, 0, 0, "uniqueidentifier"},
		{"INT", 4, 10, 0, "int"},
	}
	for _, c := range cases {
		if got := RenderType(c.typ, c.max, c.prec, c.scal); got != c.want {
			t.Errorf("%s: got %s want %s", c.typ, got, c.want)
		}
	}
}
