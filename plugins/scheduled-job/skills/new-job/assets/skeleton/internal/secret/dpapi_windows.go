//go:build windows

package secret

import (
	"errors"
	"unsafe"

	"golang.org/x/sys/windows"
)

var dpapiEntropy = []byte("__APP__/v1")

const dpapiFlags = windows.CRYPTPROTECT_LOCAL_MACHINE | windows.CRYPTPROTECT_UI_FORBIDDEN

type dpapi struct{}

// NewDPAPI returns a machine-scope DPAPI Protector.
func NewDPAPI() Protector { return dpapi{} }

func blob(b []byte) *windows.DataBlob {
	if len(b) == 0 {
		return &windows.DataBlob{}
	}
	return &windows.DataBlob{Size: uint32(len(b)), Data: &b[0]}
}

func takeOutput(out *windows.DataBlob) []byte {
	res := make([]byte, out.Size)
	if out.Size > 0 {
		copy(res, unsafe.Slice(out.Data, out.Size))
	}
	_, _ = windows.LocalFree(windows.Handle(unsafe.Pointer(out.Data)))
	return res
}

func (dpapi) Protect(plain []byte) ([]byte, error) {
	var out windows.DataBlob
	if err := windows.CryptProtectData(blob(plain), nil, blob(dpapiEntropy), 0, nil, dpapiFlags, &out); err != nil {
		return nil, errors.New("dpapi protect failed: " + err.Error())
	}
	return takeOutput(&out), nil
}

func (dpapi) Unprotect(b []byte) ([]byte, error) {
	var out windows.DataBlob
	if err := windows.CryptUnprotectData(blob(b), nil, blob(dpapiEntropy), 0, nil, dpapiFlags, &out); err != nil {
		return nil, errors.New("dpapi unprotect failed: " + err.Error())
	}
	return takeOutput(&out), nil
}
