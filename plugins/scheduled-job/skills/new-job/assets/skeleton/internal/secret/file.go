package secret

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"sync"
)

// File is a Store backed by a single protected file. The file content is
// Protect(JSON map[string]Credential).
type File struct {
	path   string
	p      Protector
	mu     sync.Mutex
	rename func(old, new string) error
	// copyACL copies the existing file's DACL onto the tmp file (a seam for
	// tests; copyDACL on Windows, a no-op elsewhere).
	copyACL func(from, to string) error
}

// NewFile returns a File store at path using p for encryption.
func NewFile(path string, p Protector) *File {
	return &File{path: path, p: p, rename: os.Rename, copyACL: copyDACL}
}

// load reads and decrypts the file. A missing file is an empty store.
// Errors never include file bytes.
func (f *File) load() (map[string]Credential, error) {
	blob, err := os.ReadFile(f.path)
	if errors.Is(err, os.ErrNotExist) {
		return map[string]Credential{}, nil
	}
	if err != nil {
		return nil, fmt.Errorf("read secrets file: %w", err)
	}
	plain, err := f.p.Unprotect(blob)
	if err != nil {
		return nil, errors.New("secrets file could not be decrypted (wrong machine or corrupt file)")
	}
	m := map[string]Credential{}
	if err := json.Unmarshal(plain, &m); err != nil {
		return nil, errors.New("secrets file content is invalid")
	}
	return m, nil
}

// save encrypts m and writes it atomically via path+".tmp" and rename.
// When the file already exists, its DACL (with the protection flag) is
// copied onto the tmp file first, because the rename keeps the tmp file's
// directory-inherited ACL and would drop the locked-down one (R14). If that
// copy fails, save fails closed: no rename, the old file is kept.
func (f *File) save(m map[string]Credential) error {
	plain, err := json.Marshal(m)
	if err != nil {
		return errors.New("encode secrets")
	}
	blob, err := f.p.Protect(plain)
	if err != nil {
		return fmt.Errorf("protect secrets: %w", err)
	}
	tmp := f.path + ".tmp"
	if err := os.WriteFile(tmp, blob, 0o600); err != nil {
		return fmt.Errorf("write secrets file: %w", err)
	}
	if _, err := os.Stat(f.path); err == nil {
		if err := f.copyACL(f.path, tmp); err != nil {
			_ = os.Remove(tmp)
			return fmt.Errorf("copy secrets file ACL: %w", err)
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		_ = os.Remove(tmp)
		return fmt.Errorf("stat secrets file: %w", err)
	}
	if err := f.rename(tmp, f.path); err != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("replace secrets file: %w", err)
	}
	return nil
}

func (f *File) Get(key string) (Credential, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		return Credential{}, err
	}
	c, ok := m[key]
	if !ok {
		return Credential{}, fmt.Errorf("%w: %s", ErrNotFound, key)
	}
	return c, nil
}

func (f *File) Set(key string, c Credential) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		return err
	}
	m[key] = c
	return f.save(m)
}

func (f *File) Delete(key string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		return err
	}
	if _, ok := m[key]; !ok {
		return fmt.Errorf("%w: %s", ErrNotFound, key)
	}
	delete(m, key)
	return f.save(m)
}

func (f *File) List() (map[string]string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		return nil, err
	}
	out := make(map[string]string, len(m))
	for k, c := range m {
		out[k] = c.Username
	}
	return out, nil
}
