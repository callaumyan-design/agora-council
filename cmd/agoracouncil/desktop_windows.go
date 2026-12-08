//go:build windows

package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"syscall"
	"unsafe"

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

func setWindowsAppID() {
	shell32 := syscall.NewLazyDLL("shell32.dll")
	proc := shell32.NewProc("SetCurrentProcessExplicitAppUserModelID")
	if proc.Find() != nil {
		return
	}
	if appID, err := syscall.UTF16PtrFromString("AgoraCouncil.Desktop.v2.6"); err == nil {
		_, _, _ = proc.Call(uintptr(unsafe.Pointer(appID)))
	}
}

func applyWindowIcons(hwnd uintptr) {
	if hwnd == 0 {
		return
	}
	kernel32 := syscall.NewLazyDLL("kernel32.dll")
	user32 := syscall.NewLazyDLL("user32.dll")
	getModuleHandleW := kernel32.NewProc("GetModuleHandleW")
	getSystemMetrics := user32.NewProc("GetSystemMetrics")
	loadImageW := user32.NewProc("LoadImageW")
	sendMessageW := user32.NewProc("SendMessageW")
	if getModuleHandleW.Find() != nil || loadImageW.Find() != nil || sendMessageW.Find() != nil {
		return
	}
	hInst, _, _ := getModuleHandleW.Call(0)
	if hInst == 0 {
		return
	}
	const (
		imageIcon   = 1
		lrShared    = 0x00008000
		wmSetIcon   = 0x0080
		iconSmall   = 0
		iconBig     = 1
		smCxIcon    = 11
		smCyIcon    = 12
		smCxSmIcon  = 49
		smCySmIcon  = 50
	)
	cxBig, _, _ := getSystemMetrics.Call(smCxIcon)
	cyBig, _, _ := getSystemMetrics.Call(smCyIcon)
	if cxBig == 0 || cyBig == 0 {
		cxBig, cyBig = 48, 48
	}
	cxSm, _, _ := getSystemMetrics.Call(smCxSmIcon)
	cySm, _, _ := getSystemMetrics.Call(smCySmIcon)
	if cxSm == 0 || cySm == 0 {
		cxSm, cySm = 16, 16
	}
	if hBig, _, _ := loadImageW.Call(hInst, uintptr(1), imageIcon, cxBig, cyBig, lrShared); hBig != 0 {
		_, _, _ = sendMessageW.Call(hwnd, wmSetIcon, iconBig, hBig)
	}
	if hSm, _, _ := loadImageW.Call(hInst, uintptr(1), imageIcon, cxSm, cySm, lrShared); hSm != 0 {
		_, _, _ = sendMessageW.Call(hwnd, wmSetIcon, iconSmall, hSm)
	}
}

func runDesktopWindow(url, dataDir string) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	enableWindowsDPI()
	setWindowsAppID()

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

	applyWindowIcons(uintptr(w.Window()))
	w.SetSize(980, 660, webview2.HintMin)
	w.SetSize(1320, 860, webview2.HintNone)
	w.Navigate(url)
	w.Run()
	return nil
}
