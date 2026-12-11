// Package runlog holds job-run error codes and the run-log table writes.
package runlog

import (
	"errors"
	"fmt"
)

// Code is a stable error code stored in VERRORMESSAGE.
type Code string

const (
	CodeAuth        Code = "AUTH-001"     // a database credential is missing or the login was refused
	CodeSource      Code = "SRC-001"      // reading the source database failed
	CodeData        Code = "DATA-001"     // the source rows cannot be loaded as they are (duplicate key, ...)
	CodeDB          Code = "DB-001"       // writing the target database failed
	CodeLock        Code = "JOB-LOCK-001" // another run holds the job lock
	CodeStale       Code = "JOB-STALE-001"
	CodeFail        Code = "JOB-FAIL-001"
	CodeInterrupted Code = "JOB-INT-001" // the run's context ended (operator interrupt or deadline)
	CodeConfig      Code = "JOB-CFG-001" // the job's configuration is invalid
)

// Error is a classified error rendered as "<Code>: <Detail>".
type Error struct {
	Code   Code
	Detail string
}

func (e *Error) Error() string { return string(e.Code) + ": " + e.Detail }

// Errorf builds a classified error.
func Errorf(code Code, format string, a ...any) *Error {
	return &Error{Code: code, Detail: fmt.Sprintf(format, a...)}
}

// CodeOf returns the code of the first *Error in err's chain, or CodeFail
// when err is not classified.
func CodeOf(err error) Code {
	var e *Error
	if errors.As(err, &e) {
		return e.Code
	}
	return CodeFail
}
