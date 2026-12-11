package secret

// overlay is a Store that answers Get from a fixed set of credentials (the
// credentials object of __APP__.json) before asking its fallback (the
// secrets file). Set, Delete and List act on the fallback only.
type overlay struct {
	cfg      map[string]Credential
	fallback Store
}

// NewOverlay returns a Store whose Get returns cfg[key] when present and
// otherwise fallback.Get(key), passing the fallback's errors (ErrNotFound
// included) through unchanged. A key found in cfg never touches the
// fallback, so a missing or undecryptable secrets file does not matter for
// it. Set, Delete and List delegate to fallback, so the secret commands
// never see cfg. cfg is copied. Its keys must already be store keys with an
// upper-case MD, as config.Load leaves them.
func NewOverlay(cfg map[string]Credential, fallback Store) Store {
	m := make(map[string]Credential, len(cfg))
	for k, c := range cfg {
		m[k] = c
	}
	return &overlay{cfg: m, fallback: fallback}
}

func (o *overlay) Get(key string) (Credential, error) {
	if c, ok := o.cfg[key]; ok {
		return c, nil
	}
	return o.fallback.Get(key)
}

func (o *overlay) Set(key string, c Credential) error { return o.fallback.Set(key, c) }

func (o *overlay) Delete(key string) error { return o.fallback.Delete(key) }

func (o *overlay) List() (map[string]string, error) { return o.fallback.List() }
