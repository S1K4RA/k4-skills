// Package sqlsrv opens the SQL Server connections, scrubs driver errors, and
// reads table metadata.
package sqlsrv

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net"
	"net/url"
	"strings"

	mssql "github.com/microsoft/go-mssqldb"

	"__APP__/internal/config"
	"__APP__/internal/runlog"
	"__APP__/internal/secret"
)

// DSN returns d.DSN with the credential d.SecretKey put in as URL user-info,
// or d.DSN unchanged when no secret key is set. Errors never contain the DSN
// or the secret.
func DSN(d config.DB, store secret.Store) (string, error) {
	if d.SecretKey == "" {
		return d.DSN, nil
	}
	u, err := url.Parse(d.DSN)
	if err != nil || u.Scheme != "sqlserver" || u.Host == "" {
		return "", errors.New("config: dsn must be a sqlserver://host URL when secretKey is set")
	}
	cred, err := store.Get(d.SecretKey)
	if errors.Is(err, secret.ErrNotFound) {
		return "", runlog.Errorf(runlog.CodeAuth, "no credential %q (__APP__ secret set --name %s)", d.SecretKey, d.SecretKey)
	}
	if err != nil {
		return "", runlog.Errorf(runlog.CodeAuth, "read credential %q: %v", d.SecretKey, err)
	}
	u.User = url.UserPassword(cred.Username, cred.Password)
	return u.String(), nil
}

// Open returns a pool for d. sql.Open does not connect; the first query does.
func Open(d config.DB, store secret.Store) (*sql.DB, error) {
	dsn, err := DSN(d, store)
	if err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlserver", dsn)
	if err != nil {
		return nil, errors.New("open database failed") // the driver's text may echo the DSN
	}
	return db, nil
}

// DBError builds an error of code from a fixed message, adding only facts
// that carry no values: the SQL Server error number and state, a context
// end, or a network error. The driver's message is dropped because it can
// hold row data or the login ("Login failed for user '<name>'").
// SQL Server 18456 (login failed) becomes AUTH-001 whatever code is.
func DBError(code runlog.Code, err error, msg string) error {
	var me mssql.Error
	var oe *net.OpError
	switch {
	case errors.As(err, &me):
		if me.Number == 18456 {
			code = runlog.CodeAuth
		}
		msg += fmt.Sprintf(" (mssql %d/%d)", me.Number, me.State)
	case errors.Is(err, context.Canceled):
		msg += " (context canceled)"
	case errors.Is(err, context.DeadlineExceeded):
		msg += " (context deadline exceeded)"
	case strings.Contains(err.Error(), "TLS Handshake failed"):
		msg += " (TLS handshake failed)"
	case errors.As(err, &oe):
		msg += " (" + oe.Error() + ")"
	}
	var re *runlog.Error
	if errors.As(err, &re) {
		return err
	}
	return runlog.Errorf(code, "%s", msg)
}

// Name is a parsed one-to-three part table name.
type Name struct{ DB, Schema, Table string }

// ParseName splits a validated table name. A missing schema is dbo.
func ParseName(s string) (Name, error) {
	if !config.ValidTable(s) {
		return Name{}, fmt.Errorf("invalid table name %q", s)
	}
	p := strings.Split(s, ".")
	switch len(p) {
	case 1:
		return Name{Schema: "dbo", Table: p[0]}, nil
	case 2:
		return Name{Schema: p[0], Table: p[1]}, nil
	}
	return Name{DB: p[0], Schema: p[1], Table: p[2]}, nil
}

// String returns the bracketed name for SQL text.
func (n Name) String() string {
	s := "[" + n.Schema + "].[" + n.Table + "]"
	if n.DB != "" {
		s = "[" + n.DB + "]." + s
	}
	return s
}

// sysPrefix is "<db>." or "" for catalog views.
func (n Name) sysPrefix() string {
	if n.DB == "" {
		return ""
	}
	return "[" + n.DB + "]."
}

// Column is one table column as SQL Server reports it.
type Column struct {
	Name       string
	Type       string // rendered type, e.g. nvarchar(100), decimal(18,2)
	Nullable   bool
	Identity   bool
	Computed   bool
	HasDefault bool
}

// Columns returns the columns of table in column order, or an error when
// the table does not exist.
func Columns(ctx context.Context, db *sql.DB, table string) ([]Column, error) {
	n, err := ParseName(table)
	if err != nil {
		return nil, err
	}
	sys := n.sysPrefix()
	q := "SELECT c.name, t.name, c.max_length, c.precision, c.scale, c.is_nullable, c.is_identity, c.is_computed, " +
		"CASE WHEN c.default_object_id <> 0 THEN 1 ELSE 0 END " +
		"FROM " + sys + "sys.columns c JOIN " + sys + "sys.types t ON t.user_type_id = c.user_type_id " +
		"WHERE c.object_id = OBJECT_ID(@p1) ORDER BY c.column_id"
	rows, err := db.QueryContext(ctx, q, n.String())
	if err != nil {
		return nil, DBError(runlog.CodeDB, err, "read columns of "+table+" failed")
	}
	defer rows.Close()
	var out []Column
	for rows.Next() {
		var c Column
		var typ string
		var maxLen int16
		var prec, scale uint8
		var hasDef int
		if err := rows.Scan(&c.Name, &typ, &maxLen, &prec, &scale, &c.Nullable, &c.Identity, &c.Computed, &hasDef); err != nil {
			return nil, DBError(runlog.CodeDB, err, "read columns of "+table+" failed")
		}
		c.Type, c.HasDefault = RenderType(typ, maxLen, prec, scale), hasDef == 1
		out = append(out, c)
	}
	if err := rows.Err(); err != nil {
		return nil, DBError(runlog.CodeDB, err, "read columns of "+table+" failed")
	}
	if len(out) == 0 {
		return nil, fmt.Errorf("table %s not found (or no permission to see it)", table)
	}
	return out, nil
}

// RenderType renders a sys.types name with its length, precision or scale
// the way CREATE TABLE expects it. maxLen is sys.columns.max_length (bytes,
// -1 for MAX).
func RenderType(typ string, maxLen int16, prec, scale uint8) string {
	t := strings.ToLower(typ)
	length := func(div int16) string {
		if maxLen == -1 {
			return "max"
		}
		return fmt.Sprint(maxLen / div)
	}
	switch t {
	case "varchar", "char", "varbinary", "binary":
		return fmt.Sprintf("%s(%s)", t, length(1))
	case "nvarchar", "nchar":
		return fmt.Sprintf("%s(%s)", t, length(2))
	case "decimal", "numeric":
		return fmt.Sprintf("%s(%d,%d)", t, prec, scale)
	case "datetime2", "time", "datetimeoffset":
		return fmt.Sprintf("%s(%d)", t, scale)
	}
	return t
}
