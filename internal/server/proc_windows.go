//go:build windows

package server

import (
	"os/exec"
	"syscall"
)

// hideSubprocessWindow prevents console windows from flashing when a Windows GUI app runs CLI helpers.
func hideSubprocessWindow(cmd *exec.Cmd) {
	if cmd == nil {
		return
	}
	cmd.SysProcAttr = &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: 0x08000000, // CREATE_NO_WINDOW
	}
}
