package secret

import "sync"

// Memory is an in-memory Store for tests.
type Memory struct {
	mu sync.Mutex
	m  map[string]Credential
}

// NewMemory returns an empty Memory store.
func NewMemory() *Memory { return &Memory{m: map[string]Credential{}} }

func (s *Memory) Get(key string) (Credential, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	c, ok := s.m[key]
	if !ok {
		return Credential{}, ErrNotFound
	}
	return c, nil
}

func (s *Memory) Set(key string, c Credential) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.m[key] = c
	return nil
}

func (s *Memory) Delete(key string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.m[key]; !ok {
		return ErrNotFound
	}
	delete(s.m, key)
	return nil
}

func (s *Memory) List() (map[string]string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make(map[string]string, len(s.m))
	for k, c := range s.m {
		out[k] = c.Username
	}
	return out, nil
}
