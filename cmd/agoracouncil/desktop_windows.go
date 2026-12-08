//go:build windows

package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"syscall"

	webview2 "github.com/jchv/go-webview2"
)

func isNativeDesktopSupported() bool {
	return true
}

func enableWindowsDPI() {
	user32 := syscall.NewLazyDLL("user32.dll")
	// DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
	if proc := user32.NewProc("SetProcessDpiAwarenessContext"); proc.Find() == nil {
		_, _, _ = proc.Call(^uintptr(3))
		return
	}
	if proc := user32.NewProc("SetProcessDPIAware"); proc.Find() == nil {
		_, _, _ = proc.Call()
	}
}

func tryEdgeAppWindow(url, dataDir string) bool {
	candidates := []string{
		filepath.Join(os.Getenv("ProgramFiles(x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
		filepath.Join(os.Getenv("ProgramFiles"), "Microsoft", "Edge", "Application", "msedge.exe"),
		filepath.Join(os.Getenv("ProgramFiles"), "Google", "Chrome", "Application", "chrome.exe"),
		filepath.Join(os.Getenv("LOCALAPPDATA"), "Google", "Chrome", "Application", "chrome.exe"),
	}
	for _, bin := range candidates {
		if bin == "" {
			continue
		}
		if st, err := os.Stat(bin); err == nil && !st.IsDir() {
			profileDir := filepath.Join(dataDir, "app-profile")
			_ = os.MkdirAll(profileDir, 0o700)
			cmd := exec.Command(bin,
				"--app="+url,
				"--window-size=1320,860",
				"--user-data-dir="+profileDir,
			)
			if err := cmd.Start(); err == nil {
				_ = cmd.Wait()
				return true
			}
		}
	}
	return false
}

func runDesktopWindow(url, dataDir string) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	enableWindowsDPI()

	wvData := filepath.Join(dataDir, "webview2")
	_ = os.MkdirAll(wvData, 0o700)

	w := webview2.NewWithOptions(webview2.WebViewOptions{
		Debug:     false,
		AutoFocus: true,
		DataPath:  wvData,
		WindowOptions: webview2.WindowOptions{
			Title:  "枢机 · Agora Council",
			Width:  1320,
			Height: 860,
			IconId: 1,
			Center: true,
		},
	})
	if w == nil {
		if tryEdgeAppWindow(url, dataDir) {
			return nil
		}
		return fmt.Errorf("WebView2 Runtime unavailable")
	}
	defer w.Destroy()

	w.SetSize(980, 660, webview2.HintMin)
	w.SetSize(1320, 860, webview2.HintNone)
	w.Navigate(url)
	w.Run()
	return nil
}
