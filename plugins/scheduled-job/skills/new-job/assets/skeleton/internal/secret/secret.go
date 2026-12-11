// Package secret stores portal and database credentials in a DPAPI-encrypted file.
package secret

import (
	"errors"
	"strings"
)

// Credential is a username/password pair.
type Credential struct {
	Username string `json:"username"`
	Password string `json:"password"`
}

// ErrNotFound is returned when a key has no stored credential.
var ErrNotFound = errors.New("secret not found")

// Store is a credential store.
type Store interface {
	Get(key string) (Credential, error)
	Set(key string, c Credential) error
	Delete(key string) error
	// List maps key to username only; passwords are never returned.
	List() (map[string]string, error)
}

// Protector encrypts and decrypts blobs.
type Protector interface {
	Protect(plain []byte) ([]byte, error)
	Unprotect(blob []byte) ([]byte, error)
}

// Key returns the store key for a source and MD: lower(source)/md, or just
// lower(source) when md is empty.
func Key(source, md string) string {
	s := strings.ToLower(source)
	if md == "" {
		return s
	}
	return s + "/" + md
}
