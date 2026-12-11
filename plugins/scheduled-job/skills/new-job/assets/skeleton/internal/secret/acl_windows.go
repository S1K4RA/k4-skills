//go:build windows

package secret

import (
	"fmt"

	"golang.org/x/sys/windows"
)

// copyDACL copies the DACL of from onto to, together with its protection
// flag: a protected DACL (inheritance removed, as register-tasks.ps1 sets on
// secrets.dat) stays protected, an unprotected one stays unprotected.
//
// save calls it on the tmp file before the rename, because the rename keeps
// the tmp file's security descriptor, which was inherited from the directory.
func copyDACL(from, to string) error {
	sd, err := windows.GetNamedSecurityInfo(from, windows.SE_FILE_OBJECT, windows.DACL_SECURITY_INFORMATION)
	if err != nil {
		return fmt.Errorf("read ACL: %w", err)
	}
	dacl, _, err := sd.DACL()
	if err != nil {
		return fmt.Errorf("read ACL: %w", err)
	}
	ctrl, _, err := sd.Control()
	if err != nil {
		return fmt.Errorf("read ACL control: %w", err)
	}
	info := windows.SECURITY_INFORMATION(windows.DACL_SECURITY_INFORMATION)
	if ctrl&windows.SE_DACL_PROTECTED != 0 {
		info |= windows.PROTECTED_DACL_SECURITY_INFORMATION
	} else {
		info |= windows.UNPROTECTED_DACL_SECURITY_INFORMATION
	}
	if err := windows.SetNamedSecurityInfo(to, windows.SE_FILE_OBJECT, info, nil, nil, dacl, nil); err != nil {
		return fmt.Errorf("write ACL: %w", err)
	}
	return nil
}
