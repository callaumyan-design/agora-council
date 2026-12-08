//go:build !windows && !(darwin && cgo)

package main

import "errors"

func isNativeDesktopSupported() bool {
	return false
}

func runDesktopWindow(url, dataDir string) error {
	return errors.New("native desktop webview not enabled in this build")
}
