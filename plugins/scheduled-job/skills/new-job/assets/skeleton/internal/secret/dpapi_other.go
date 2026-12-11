//go:build !windows

package secret

import "errors"

type dpapiStub struct{}

// NewDPAPI returns a Protector that always fails on non-Windows platforms.
func NewDPAPI() Protector { return dpapiStub{} }

func (dpapiStub) Protect([]byte) ([]byte, error)   { return nil, errors.New("dpapi requires windows") }
func (dpapiStub) Unprotect([]byte) ([]byte, error) { return nil, errors.New("dpapi requires windows") }
