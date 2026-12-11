// Package window provides date ranges in Asia/Jakarta (WIB) time, independent
// of the host's local timezone.
package window

import (
	"time"
	_ "time/tzdata" // embed tz database so Asia/Jakarta resolves on Windows
)

// Location is the business timezone for all date windows and labels.
var Location = mustLoad("Asia/Jakarta")

func mustLoad(name string) *time.Location {
	loc, err := time.LoadLocation(name)
	if err != nil {
		panic("window: load " + name + ": " + err.Error())
	}
	return loc
}

// Range is an inclusive date range. From and To are WIB midnights.
type Range struct {
	From time.Time
	To   time.Time
}

// IsZero reports whether r is the zero Range: both From and To are zero. A
// job that uses no dates declares this window.
func (r Range) IsZero() bool {
	return r.From.IsZero() && r.To.IsZero()
}

// PreviousMonth returns the full calendar month before now's WIB month.
func PreviousMonth(now time.Time) Range {
	first := firstOfMonth(now)
	return Range{
		From: first.AddDate(0, -1, 0),
		To:   first.AddDate(0, 0, -1),
	}
}

// MonthToDate returns from the first of now's WIB month through now's WIB date.
func MonthToDate(now time.Time) Range {
	return Range{
		From: firstOfMonth(now),
		To:   today(now),
	}
}

// FromDaysBeforeFirstToToday returns the range starting n days before the
// first of now's WIB month, through now's WIB date.
func FromDaysBeforeFirstToToday(now time.Time, n int) Range {
	return Range{
		From: firstOfMonth(now).AddDate(0, 0, -n),
		To:   today(now),
	}
}

// Day formats t's WIB date as "02-Jan-2006".
func Day(t time.Time) string {
	return t.In(Location).Format("02-Jan-2006")
}

// Month formats t's WIB month as "Jan-2006".
func Month(t time.Time) string {
	return t.In(Location).Format("Jan-2006")
}

func today(now time.Time) time.Time {
	l := now.In(Location)
	return time.Date(l.Year(), l.Month(), l.Day(), 0, 0, 0, 0, Location)
}

func firstOfMonth(now time.Time) time.Time {
	l := now.In(Location)
	return time.Date(l.Year(), l.Month(), 1, 0, 0, 0, 0, Location)
}
