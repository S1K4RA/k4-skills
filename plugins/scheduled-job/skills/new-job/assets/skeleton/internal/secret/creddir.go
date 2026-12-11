package secret

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

// CredDir is a read-only Store over a directory of credential files: what
// systemd hands a service with LoadCredential= / LoadCredentialEncrypted=
// in $CREDENTIALS_DIRECTORY (Linux). The file named <key> holds the
// username on its first line and the password on its second. systemd keeps
// the directory private to the service and decrypts encrypted credentials
// only for it, so the login never sits readable on disk.
type CredDir struct{ dir string }

// NewCredDir returns the store over dir.
func NewCredDir(dir string) *CredDir { return &CredDir{dir: dir} }

var credKeyRe = regexp.MustCompile(`^[A-Za-z0-9_.-]+$`)

func (c *CredDir) Get(key string) (Credential, error) {
	if !credKeyRe.MatchString(key) {
		return Credential{}, fmt.Errorf("invalid credential key %q", key)
	}
	b, err := os.ReadFile(filepath.Join(c.dir, key))
	if errors.Is(err, fs.ErrNotExist) {
		return Credential{}, ErrNotFound
	}
	if err != nil {
		return Credential{}, fmt.Errorf("read credential %s: %w", key, err)
	}
	user, pw, _ := strings.Cut(strings.ReplaceAll(string(b), "\r\n", "\n"), "\n")
	pw = strings.TrimRight(pw, "\n")
	if user == "" {
		return Credential{}, fmt.Errorf("credential %s: first line (username) is empty", key)
	}
	return Credential{Username: user, Password: pw}, nil
}

func (c *CredDir) Set(string, Credential) error {
	return errors.New("systemd credentials are read-only here: use systemd-creds encrypt (see README)")
}

func (c *CredDir) Delete(string) error {
	return errors.New("systemd credentials are read-only here: remove the LoadCredential line (see README)")
}

// List maps every credential file to its username.
func (c *CredDir) List() (map[string]string, error) {
	entries, err := os.ReadDir(c.dir)
	if err != nil {
		return nil, err
	}
	out := map[string]string{}
	for _, e := range entries {
		if cred, err := c.Get(e.Name()); err == nil {
			out[e.Name()] = cred.Username
		}
	}
	return out, nil
}

// chain asks each store in turn; a store that has no such key (ErrNotFound)
// passes to the next. Set, Delete and List act on the last store.
type chain []Store

// NewChain returns a Store over stores, first match wins.
func NewChain(stores ...Store) Store { return chain(stores) }

func (c chain) Get(key string) (Credential, error) {
	for _, s := range c {
		cred, err := s.Get(key)
		if errors.Is(err, ErrNotFound) {
			continue
		}
		return cred, err
	}
	return Credential{}, ErrNotFound
}

func (c chain) Set(key string, cr Credential) error { return c[len(c)-1].Set(key, cr) }
func (c chain) Delete(key string) error             { return c[len(c)-1].Delete(key) }
func (c chain) List() (map[string]string, error) {
	out := map[string]string{}
	for _, s := range c {
		m, err := s.List()
		if err != nil {
			continue
		}
		for k, v := range m {
			out[k] = v
		}
	}
	keys := make([]string, 0, len(out))
	for k := range out {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return out, nil
}
