package logx

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"time"

	"__APP__/internal/window"
)

// datedLog matches exactly the daily file names New creates.
var datedLog = regexp.MustCompile(`^__APP__-(\d{8})\.log$`)

// remove is a seam so tests can make a delete fail.
var remove = os.Remove

// Prune deletes the regular files directly in dir named __APP__-YYYYMMDD.log
// whose date is earlier than the cutoff: today's WIB midnight minus keepDays
// days. A file exactly keepDays old is kept; with keepDays 0 only files dated
// before today are removed. A negative keepDays is an error and nothing is
// deleted, so the cutoff is never later than today's WIB midnight and a file
// dated today (WIB) or later is never removed. It never recurses and never
// touches any other file or directory; a name whose date does not parse is
// skipped. A missing dir is not an error. It keeps going past failed deletes
// and returns them joined, with the number of files removed.
func Prune(dir string, now time.Time, keepDays int) (removed int, err error) {
	if keepDays < 0 {
		return 0, errors.New("prune: keepDays must not be negative")
	}
	entries, err := os.ReadDir(dir)
	if errors.Is(err, fs.ErrNotExist) {
		return 0, nil
	}
	if err != nil {
		return 0, fmt.Errorf("list log dir: %w", err)
	}
	l := now.In(window.Location)
	today := time.Date(l.Year(), l.Month(), l.Day(), 0, 0, 0, 0, window.Location)
	cutoff := today.AddDate(0, 0, -keepDays)
	var errs []error
	for _, e := range entries {
		m := datedLog.FindStringSubmatch(e.Name())
		if m == nil || !e.Type().IsRegular() {
			continue
		}
		date, perr := time.ParseInLocation("20060102", m[1], window.Location)
		if perr != nil || !date.Before(cutoff) {
			continue
		}
		if rerr := remove(filepath.Join(dir, e.Name())); rerr != nil {
			errs = append(errs, rerr)
			continue
		}
		removed++
	}
	return removed, errors.Join(errs...)
}
