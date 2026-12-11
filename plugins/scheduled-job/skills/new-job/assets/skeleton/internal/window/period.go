package window

import "time"

// Kind is how often a job runs. A run's period is the stretch of time it
// belongs to: the catch-up check skips a run when the same period already
// succeeded, so a schedule that fires again within one period (a retry day,
// a missed start) does no double work.
type Kind string

const (
	Hourly  Kind = "hourly"  // period = the clock hour
	Daily   Kind = "daily"   // period = the WIB day
	Weekly  Kind = "weekly"  // period = Monday 00:00 to Sunday 24:00 WIB
	Monthly Kind = "monthly" // period = from day MonthDay of a month to the day before it next month
)

// PeriodStart returns the start (WIB) of the period of kind that t falls in.
// monthDay (1-28) is used by Monthly only: with 25, a run on 10 Jan belongs
// to the period that started on 25 Dec.
func PeriodStart(kind Kind, t time.Time, monthDay int) time.Time {
	l := t.In(Location)
	day := time.Date(l.Year(), l.Month(), l.Day(), 0, 0, 0, 0, Location)
	switch kind {
	case Hourly:
		return time.Date(l.Year(), l.Month(), l.Day(), l.Hour(), 0, 0, 0, Location)
	case Weekly:
		offset := (int(l.Weekday()) + 6) % 7 // Monday = 0
		return day.AddDate(0, 0, -offset)
	case Monthly:
		if monthDay < 1 || monthDay > 28 {
			monthDay = 1
		}
		p := time.Date(l.Year(), l.Month(), monthDay, 0, 0, 0, 0, Location)
		if l.Before(p) {
			p = p.AddDate(0, -1, 0)
		}
		return p
	}
	return day
}

// PeriodLabel names the period that starts at start, for log messages:
// "2026-12-11 02:00" (hourly), "2026-12-11" (daily), "week of 2026-12-07"
// (weekly), "2026-12" (monthly).
func PeriodLabel(kind Kind, start time.Time) string {
	l := start.In(Location)
	switch kind {
	case Hourly:
		return l.Format("2006-01-02 15:04")
	case Weekly:
		return "week of " + l.Format("2006-01-02")
	case Monthly:
		return l.Format("2006-01")
	}
	return l.Format("2006-01-02")
}
