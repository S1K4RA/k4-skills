package window

import (
	"testing"
	"time"
)

func wib(y int, m time.Month, d, h, min int) time.Time {
	return time.Date(y, m, d, h, min, 0, 0, Location)
}

func TestFromDaysBeforeFirst(t *testing.T) {
	now := wib(2026, time.October, 14, 10, 0)
	r := FromDaysBeforeFirstToToday(now, 2)
	if got := Day(r.From); got != "29-Sep-2026" {
		t.Errorf("From = %q, want 29-Sep-2026", got)
	}
	if got := Day(r.To); got != "14-Oct-2026" {
		t.Errorf("To = %q, want 14-Oct-2026", got)
	}
	if got := Month(now); got != "Oct-2026" {
		t.Errorf("Month = %q, want Oct-2026", got)
	}
}

func TestMonthToDateUTCHost(t *testing.T) {
	now := time.Date(2026, 10, 31, 18, 30, 0, 0, time.UTC) // 01-Nov 01:30 WIB
	r := MonthToDate(now)
	if got := Day(r.From); got != "01-Nov-2026" {
		t.Errorf("From = %q, want 01-Nov-2026", got)
	}
	if got := Day(r.To); got != "01-Nov-2026" {
		t.Errorf("To = %q, want 01-Nov-2026", got)
	}
}

func TestPreviousMonthJanuary(t *testing.T) {
	now := wib(2026, time.January, 5, 9, 0)
	r := PreviousMonth(now)
	if got := Day(r.From); got != "01-Dec-2025" {
		t.Errorf("From = %q, want 01-Dec-2025", got)
	}
	if got := Day(r.To); got != "31-Dec-2025" {
		t.Errorf("To = %q, want 31-Dec-2025", got)
	}
}

func TestRangesAreWIBMidnight(t *testing.T) {
	now := time.Date(2026, 10, 14, 23, 30, 0, 0, time.UTC) // 15-Oct 06:30 WIB
	ranges := map[string]Range{
		"PreviousMonth":              PreviousMonth(now),
		"MonthToDate":                MonthToDate(now),
		"FromDaysBeforeFirstToToday": FromDaysBeforeFirstToToday(now, 3),
	}
	for name, r := range ranges {
		for label, v := range map[string]time.Time{"From": r.From, "To": r.To} {
			l := v.In(Location)
			if l.Hour() != 0 || l.Minute() != 0 || l.Second() != 0 || l.Nanosecond() != 0 {
				t.Errorf("%s.%s = %v, want WIB midnight", name, label, l)
			}
		}
	}
}

func TestDayAndMonthConvertToWIB(t *testing.T) {
	// 2026-03-31 23:00 UTC is 01-Apr-2026 06:00 WIB.
	v := time.Date(2026, 3, 31, 23, 0, 0, 0, time.UTC)
	if got := Day(v); got != "01-Apr-2026" {
		t.Errorf("Day = %q, want 01-Apr-2026", got)
	}
	if got := Month(v); got != "Apr-2026" {
		t.Errorf("Month = %q, want Apr-2026", got)
	}
}

func TestLocationIsJakarta(t *testing.T) {
	if Location.String() != "Asia/Jakarta" {
		t.Errorf("Location = %q, want Asia/Jakarta", Location.String())
	}
}

func TestRangeIsZero(t *testing.T) {
	if !(Range{}).IsZero() {
		t.Error("Range{}.IsZero() = false, want true")
	}
	now := wib(2026, 10, 14, 9, 0)
	for name, r := range map[string]Range{
		"MonthToDate": MonthToDate(now),
		"From only":   {From: now},
		"To only":     {To: now},
	} {
		if r.IsZero() {
			t.Errorf("%s: IsZero() = true, want false", name)
		}
	}
}
