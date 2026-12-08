//go:build !windows && !darwin

package server

import "errors"

var errFilePickerUnsupported = errors.New("当前无头环境不支持原生文件选择框，请直接手动输入文件路径")

func PickLocalExecutableFile(title string) (string, bool, error) {
	return "", false, errFilePickerUnsupported
}
