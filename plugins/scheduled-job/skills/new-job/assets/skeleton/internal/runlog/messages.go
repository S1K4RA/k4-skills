package runlog

import "strconv"

const maxMessageBytes = 500 // VMESSAGE VARCHAR(500)

// userMessages is the fixed Indonesian VMESSAGE text for each error code.
// It holds no detail, so VMESSAGE never carries row values or secrets.
var userMessages = map[Code]string{
	CodeAuth:        "Login ke database gagal",
	CodeSource:      "Gagal membaca data sumber",
	CodeData:        "Data sumber tidak valid",
	CodeDB:          "Gagal menyimpan data",
	CodeLock:        "Job sedang dijalankan proses lain",
	CodeStale:       "Proses terhenti tanpa status akhir",
	CodeFail:        "Proses gagal",
	CodeInterrupted: "Proses dihentikan sebelum selesai",
	CodeConfig:      "Konfigurasi job tidak valid",
}

// UserMessage returns the Indonesian VMESSAGE text for a failure with code
// c, or "Proses gagal" for a code it does not know.
func UserMessage(c Code) string {
	if m, ok := userMessages[c]; ok {
		return truncateBytes(m, maxMessageBytes)
	}
	return userMessages[CodeFail]
}

// SuccessMessage returns the VMESSAGE text for a SUCCESS:
// "Periode 2026-12, 312 data (baru 4, update 308)".
func SuccessMessage(period string, total, inserted, updated int) string {
	m := strconv.Itoa(total) + " data (baru " + strconv.Itoa(inserted) + ", update " + strconv.Itoa(updated) + ")"
	if period != "" {
		m = "Periode " + period + ", " + m
	}
	return truncateBytes(m, maxMessageBytes)
}
