package main

import (
	"context"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"syscall"
	"time"

	agoracouncil "agora-council"
	"agora-council/internal/server"
)

func openBrowser(url string) {
	switch runtime.GOOS {
	case "windows":
		_ = exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
	case "darwin":
		_ = exec.Command("open", url).Start()
	default:
		_ = exec.Command("xdg-open", url).Start()
	}
}

func bindAvailablePort(host string, preferredPort int) (net.Listener, int, error) {
	for offset := 0; offset <= 25; offset++ {
		p := preferredPort + offset
		ln, err := net.Listen("tcp", fmt.Sprintf("%s:%d", host, p))
		if err == nil {
			return ln, p, nil
		}
	}
	return nil, 0, fmt.Errorf("无法绑定端口 %d~%d", preferredPort, preferredPort+25)
}

func main() {
	host := flag.String("host", "127.0.0.1", "监听地址 (默认仅本机 127.0.0.1)")
	port := flag.Int("port", 8000, "首选监听端口 (若被占用将自动顺延)")
	dataDir := flag.String("data-dir", "", "自定义数据存储目录 (默认 ~/.agora-council)")
	webMode := flag.Bool("web", false, "以浏览器网页模式运行（不启动独立桌面窗口）")
	noBrowser := flag.Bool("no-browser", false, "配合 --web 使用：启动时不自动弹出浏览器")
	mcpMode := flag.Bool("mcp", false, "以标准 MCP (stdio JSON-RPC 2.0) 模式运行，供 Antigravity / Claude Desktop 挂载")
	flag.Parse()

	storage, err := server.NewStorage(*dataDir)
	if err != nil {
		fmt.Fprintf(os.Stderr, "[错误] 无法初始化数据目录: %v\n", err)
		os.Exit(1)
	}

	if *mcpMode {
		if err := server.RunMCPStdio(storage); err != nil {
			os.Exit(1)
		}
		return
	}

	ln, actualPort, err := bindAvailablePort(*host, *port)
	if err != nil {
		fmt.Fprintf(os.Stderr, "[错误] %v\n", err)
		os.Exit(1)
	}

	displayHost := *host
	if displayHost == "0.0.0.0" {
		displayHost = "127.0.0.1"
	}
	url := fmt.Sprintf("http://%s:%d", displayHost, actualPort)

	_ = os.WriteFile(filepath.Join(storage.DataDir(), "server.url"), []byte(url), 0o600)
	_ = os.WriteFile(filepath.Join(storage.DataDir(), "agora.pid"), []byte(fmt.Sprintf("%d", os.Getpid())), 0o600)
	defer func() {
		_ = os.Remove(filepath.Join(storage.DataDir(), "agora.pid"))
	}()

	desktopApp := !*webMode && isNativeDesktopSupported()
	handler := server.NewAppServerWithOptions(
		storage,
		agoracouncil.EmbeddedStatic,
		agoracouncil.EmbeddedBridgeScript,
		server.AppOptions{DesktopApp: desktopApp},
	)

	httpSrv := &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: 15 * time.Second,
	}

	srvErrCh := make(chan error, 1)
	go func() {
		if err := httpSrv.Serve(ln); err != nil && err != http.ErrServerClosed {
			srvErrCh <- err
		}
		close(srvErrCh)
	}()

	shutdownServer := func() {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = httpSrv.Shutdown(ctx)
	}

	if !*webMode {
		if err := runDesktopWindow(url, storage.DataDir()); err == nil {
			shutdownServer()
			return
		}
		// Fallback to browser if native webview failed to initialize
		openBrowser(url)
	} else {
		printConsoleBanner(url, storage)
		if !*noBrowser {
			go func() {
				time.Sleep(350 * time.Millisecond)
				openBrowser(url)
			}()
		}
	}

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, os.Interrupt, syscall.SIGTERM)
	select {
	case <-sigCh:
		shutdownServer()
	case err := <-srvErrCh:
		if err != nil {
			fmt.Fprintf(os.Stderr, "[服务退出] %v\n", err)
			os.Exit(1)
		}
	}
}

func printConsoleBanner(url string, storage *server.Storage) {
	snap := storage.EffectiveSettingsSnapshot()
	subs := server.DetectLocalSubscriptions(snap.CLIPaths)

	fmt.Println("================================================================")
	fmt.Println("  枢机 · Agora Council (v" + server.Version + " · 网页服务模式)")
	fmt.Println("  多模型协同思辨、匿名交叉质询、红蓝博弈与最优决策系统")
	fmt.Println("----------------------------------------------------------------")
	fmt.Printf("  工作台地址 : %s\n", url)
	fmt.Printf("  本地档案库 : %s\n", storage.DataDir())
	fmt.Println("  本机订阅自动扫描结果:")
	for _, id := range []string{"chatgpt_sub", "claude_sub", "antigravity_sub"} {
		info := subs[id]
		inst, _ := info["installed"].(bool)
		if inst {
			fmt.Printf("    [✓ 已就绪] %s -> %v (%v)\n", info["title"], info["binary_name"], info["version"])
		} else {
			fmt.Printf("    [· 未检出] %s (仍可在设置页填写本地路径或配置 API)\n", info["title"])
		}
	}
	fmt.Println("----------------------------------------------------------------")
	fmt.Println("  按 Ctrl+C 停止服务。")
	fmt.Println("================================================================")
}
