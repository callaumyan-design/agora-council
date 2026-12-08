//go:build darwin

package server

import (
	"bytes"
	"fmt"
	"os/exec"
	"strings"
)

// PickLocalExecutableFile opens a native macOS file chooser via osascript.
func PickLocalExecutableFile(title string) (string, bool, error) {
	if title == "" {
		title = "选择本地 AI 应用或 CLI 可执行文件"
	}
	safeTitle := strings.ReplaceAll(title, `"`, `'`)
	script := fmt.Sprintf(`POSIX path of (choose file with prompt "%s")`, safeTitle)
	cmd := exec.Command("osascript", "-e", script)
	var out, errBuf bytes.Buffer
	cmd.Stdout = &out
	cmd.Stderr = &errBuf
	if err := cmd.Run(); err != nil {
		if strings.Contains(errBuf.String(), "-128") || strings.Contains(strings.ToLower(errBuf.String()), "cancel") {
			return "", true, nil
		}
		return "", false, fmt.Errorf("无法打开文件选择框: %s", strings.TrimSpace(errBuf.String()))
	}
	picked := strings.TrimSpace(out.String())
	if picked == "" {
		return "", true, nil
	}
	return picked, false, nil
}
