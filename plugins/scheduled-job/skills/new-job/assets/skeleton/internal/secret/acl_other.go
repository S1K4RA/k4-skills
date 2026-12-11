//go:build !windows

package secret

// copyDACL is a no-op off Windows: the store is only used on Windows, where
// the file's DACL is its access control.
func copyDACL(from, to string) error { return nil }
