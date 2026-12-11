package window

import (
	"testing"
	"time"
)

func wibAt(y int, m time.Month, d, h int) time.Time { return time.Date(y, m, d, h, 30, 0, 0, Location) }

func TestPeriodStart(t *testing.T) {
	cases := []struct {
		kind Kind
		day  int
		at   time.Time
		want time.Time
	}{
		{Hourly, 0, wibAt(2026, 12, 11, 2), time.Date(2026, 12, 11, 2, 0, 0, 0, Location)},
		{Daily, 0, wibAt(2026, 12, 11, 23), time.Date(2026, 12, 11, 0, 0, 0, 0, Location)},
		{Weekly, 0, wibAt(2026, 12, 13, 9), time.Date(2026, 12, 7, 0, 0, 0, 0, Location)}, // Sunday -> Monday 7th
		{Weekly, 0, wibAt(2026, 12, 7, 0), time.Date(2026, 12, 7, 0, 0, 0, 0, Location)},  // Monday itself
		{Monthly, 25, wibAt(2027, 1, 10, 9), time.Date(2026, 12, 25, 0, 0, 0, 0, Location)},
		{Monthly, 25, wibAt(2026, 12, 25, 6), time.Date(2026, 12, 25, 0, 0, 0, 0, Location)},
		{Monthly, 1, wibAt(2026, 12, 31, 6), time.Date(2026, 12, 1, 0, 0, 0, 0, Location)},
	}
	for _, c := range cases {
		if got := PeriodStart(c.kind, c.at, c.day); !got.Equal(c.want) {
			t.Errorf("%s/%d at %v = %v, want %v", c.kind, c.day, c.at, got, c.want)
		}
	}
	// 19:30 UTC on the 10th is 02:30 WIB on the 11th: the host zone must not matter
	if got := PeriodStart(Daily, time.Date(2026, 12, 10, 19, 30, 0, 0, time.UTC), 0); got.Day() != 11 {
		t.Errorf("UTC input: %v", got)
	}
}

func TestPeriodLabel(t *testing.T) {
	s := time.Date(2026, 12, 7, 0, 0, 0, 0, Location)
	for kind, want := range map[Kind]string{Hourly: "2026-12-07 00:00", Daily: "2026-12-07", Weekly: "week of 2026-12-07", Monthly: "2026-12"} {
		if got := PeriodLabel(kind, s); got != want {
			t.Errorf("%s: %q want %q", kind, got, want)
		}
	}
}
