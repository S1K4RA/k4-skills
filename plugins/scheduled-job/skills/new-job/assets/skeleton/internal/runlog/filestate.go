package runlog

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

// FileState is the Recorder used while the run-log table is disabled
// (logTableEnabled false, the default). Attempts are recorded only in the
// daily log file (the orchestrator logs every start, success and failure with
// "status" 2/1/0). FileState keeps one small JSON file holding each job's
// last success, which the catch-up check reads.
type FileState struct {
	path string
	mu   sync.Mutex
}

// LastSuccess is one job's entry in the state file.
type LastSuccess struct {
	Status    int       `json:"status"` // always StatusSuccess
	ServiceID string    `json:"serviceId"`
	End       time.Time `json:"end"`
	Total     int       `json:"total"`
	Message   string    `json:"message"`
}

// NewFileState returns the state kept in path.
func NewFileState(path string) *FileState { return &FileState{path: path} }

// NeedsConn is false: the catch-up check reads the file, so it works while
// the target database is down.
func (f *FileState) NeedsConn() bool { return false }

// Path returns the state file path.
func (f *FileState) Path() string { return f.path }

func (f *FileState) SweepStale(context.Context, *sql.Conn, time.Time, time.Duration) (int64, error) {
	return 0, nil
}
func (f *FileState) Start(context.Context, *sql.Conn, Attempt) error { return nil }
func (f *FileState) Fail(context.Context, *sql.Conn, string, time.Time, error) error {
	return nil
}
func (f *FileState) SucceedTx(context.Context, *sql.Tx, string, time.Time, int, string) error {
	return nil
}

// Committed records job's success, replacing the file atomically.
func (f *FileState) Committed(job uint8, serviceID string, end time.Time, total int, message string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		m = map[string]LastSuccess{} // a corrupt file is replaced
	}
	m[strconv.Itoa(int(job))] = LastSuccess{Status: StatusSuccess, ServiceID: serviceID, End: end, Total: total, Message: message}
	b, err := json.MarshalIndent(m, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(f.path), 0o755); err != nil {
		return err
	}
	tmp := f.path + ".tmp"
	if err := os.WriteFile(tmp, b, 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, f.path)
}

// HasSuccessWithRows reports whether job's last success had rows and ended
// at or after since.
func (f *FileState) HasSuccessWithRows(_ context.Context, _ *sql.Conn, job uint8, since time.Time) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	m, err := f.load()
	if err != nil {
		return false, err
	}
	s, ok := m[strconv.Itoa(int(job))]
	return ok && s.Status == StatusSuccess && s.Total > 0 && !s.End.Before(since), nil
}

func (f *FileState) load() (map[string]LastSuccess, error) {
	b, err := os.ReadFile(f.path)
	if errors.Is(err, fs.ErrNotExist) {
		return map[string]LastSuccess{}, nil
	}
	if err != nil {
		return nil, err
	}
	m := map[string]LastSuccess{}
	if err := json.Unmarshal(b, &m); err != nil {
		return nil, fmt.Errorf("state file %s is invalid", filepath.Base(f.path))
	}
	return m, nil
}
