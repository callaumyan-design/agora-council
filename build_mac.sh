#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p dist

echo "[1/5] 正在运行 Go 独立引擎自动化测试套件..."
go test -v ./internal/server/...

HOST_OS="$(uname -s)"
if [ "$HOST_OS" = "Darwin" ]; then
  echo "[2/5] 检测到 macOS 构建环境，启用 CGO 编译原生 WKWebView 独立桌面应用 (arm64 + x86_64)..."
  CGO_ENABLED=1 GOOS=darwin GOARCH=arm64 go build \
    -trimpath \
    -ldflags="-s -w" \
    -o dist/agoracouncil-macos-arm64 \
    ./cmd/agoracouncil

  CGO_ENABLED=1 GOOS=darwin GOARCH=amd64 go build \
    -trimpath \
    -ldflags="-s -w" \
    -o dist/agoracouncil-macos-intel \
    ./cmd/agoracouncil
else
  echo "[2/5] 当前为非 macOS 交叉编译环境 ($HOST_OS)，使用 CGO_ENABLED=0 编译双架构二进制..."
  CGO_ENABLED=0 GOOS=darwin GOARCH=arm64 go build \
    -trimpath \
    -ldflags="-s -w" \
    -o dist/agoracouncil-macos-arm64 \
    ./cmd/agoracouncil

  CGO_ENABLED=0 GOOS=darwin GOARCH=amd64 go build \
    -trimpath \
    -ldflags="-s -w" \
    -o dist/agoracouncil-macos-intel \
    ./cmd/agoracouncil
fi

chmod +x dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel

echo "[3/5] 正在组装 macOS 原生通用应用程序包 (AgoraCouncil.app)..."
MAC_STAGE="dist/AgoraCouncil-macOS"
APP_DIR="$MAC_STAGE/AgoraCouncil.app"
rm -rf "$MAC_STAGE"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"

python3 packaging/generate_mac_icon.py "$APP_DIR/Contents/Resources/AppIcon.icns"

cp dist/agoracouncil-macos-arm64 "$APP_DIR/Contents/MacOS/agoracouncil-darwin-arm64"
cp dist/agoracouncil-macos-intel "$APP_DIR/Contents/MacOS/agoracouncil-darwin-amd64"
chmod 0755 "$APP_DIR/Contents/MacOS/agoracouncil-darwin-arm64" "$APP_DIR/Contents/MacOS/agoracouncil-darwin-amd64"

cat > "$APP_DIR/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>枢机 Agora Council</string>
  <key>CFBundleDisplayName</key>
  <string>枢机 Agora Council</string>
  <key>CFBundleIdentifier</key>
  <string>local.agora.council</string>
  <key>CFBundleVersion</key>
  <string>2.4.1</string>
  <key>CFBundleShortVersionString</key>
  <string>2.4.1</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>AgoraCouncil</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

cat > "$APP_DIR/Contents/MacOS/AgoraCouncil" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

MACOS_DIR="$(cd "$(dirname "$0")" && pwd)"
ARCH="$(uname -m)"
if [ "$ARCH" = "arm64" ]; then
  BIN="$MACOS_DIR/agoracouncil-darwin-arm64"
else
  BIN="$MACOS_DIR/agoracouncil-darwin-amd64"
fi

# Enrich PATH for Finder-launched .app so Homebrew / NVM / Volta / Claude / Codex / Agy are discovered
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.antigravity/bin:$HOME/.claude/local:$HOME/.volta/bin:$HOME/.bun/bin:$HOME/Library/pnpm:$PATH"
if [ -d "$HOME/.nvm/versions/node" ]; then
  LATEST_NVM="$(ls -1d "$HOME/.nvm/versions/node"/*/bin 2>/dev/null | tail -n 1 || true)"
  if [ -n "$LATEST_NVM" ]; then
    export PATH="$LATEST_NVM:$PATH"
  fi
fi

# Launch native desktop app window directly (or pass through --mcp / --web flags)
exec "$BIN" "$@"
EOF
chmod 0755 "$APP_DIR/Contents/MacOS/AgoraCouncil"

cat > "$MAC_STAGE/首次打开一键解除Mac拦截并启动.command" <<'EOF'
#!/usr/bin/env bash
DIR="$(cd "$(dirname "$0")" && pwd)"
echo "正在清除 macOS 下载隔离标记 (Gatekeeper Quarantine) 并启动 枢机 · Agora Council..."
xattr -cr "$DIR/AgoraCouncil.app" 2>/dev/null || true
chmod +x "$DIR/AgoraCouncil.app/Contents/MacOS/"* 2>/dev/null || true
open "$DIR/AgoraCouncil.app"
echo "✓ 已启动独立桌面应用！（你也可以将 AgoraCouncil.app 拖入『应用程序 / Applications』文件夹）。"
EOF

chmod 0755 "$MAC_STAGE/首次打开一键解除Mac拦截并启动.command"

cat > "$MAC_STAGE/macOS使用说明.txt" <<'EOF'
====================================================================
  枢机 · Agora Council v2.4.1 — macOS 原生通用独立桌面应用 (M系 + Intel)
====================================================================

本应用包同时内嵌 Apple Silicon (arm64) 与 Intel (x86_64) 原生双架构 WKWebView 桌面引擎，
双击直接以独立原生应用窗口启动（无终端窗口、无需浏览器标签页），关闭窗口即自动退出服务。

【一、首次运行指南（关于 macOS 未签名应用提示）】
- 方法 A（推荐）：右键点击 `首次打开一键解除Mac拦截并启动.command` -> 选择「打开」，一键清除隔离属性并启动。
- 方法 B（终端命令）：执行 `xattr -cr AgoraCouncil.app` 后即可直接双击或拖入 `/Applications`。
- 方法 C（系统设置）：前往「系统设置 -> 隐私与安全性」底部点击「仍要打开」。

【二、接入本机订阅或 API】
打开应用后点击左侧「⚙ 模型与连接设置」，可直接手动填写或点击「浏览…」选择本机 `codex` / `claude` / `agy` 路径，或填入云端 API Key。
历史档案与配置保存在：`~/.agora-council/`

【三、MCP 模式挂载】
{
  "mcpServers": {
    "agora-council": {
      "command": "/Applications/AgoraCouncil.app/Contents/MacOS/AgoraCouncil",
      "args": ["--mcp"]
    }
  }
}
EOF

echo "[4/5] 正在压缩打包 AgoraCouncil-macOS.zip (保留 Unix 可执行权限位)..."
rm -f dist/AgoraCouncil-macOS.zip
(cd dist/AgoraCouncil-macOS && zip -r -9 -y ../AgoraCouncil-macOS.zip AgoraCouncil.app "首次打开一键解除Mac拦截并启动.command" "macOS使用说明.txt")

if [ "${SKIP_WINDOWS_BUILD:-0}" != "1" ]; then
  echo "[5/5] 同步构建 Windows AgoraCouncil.exe..."
  ./build_exe.sh
else
  echo "[5/5] 已设置 SKIP_WINDOWS_BUILD=1，跳过 Windows 构建。"
fi

echo "================================================================"
echo "  macOS 独立应用包构建完毕！"
file dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel || true
ls -lh dist/AgoraCouncil-macOS.zip dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel
echo "================================================================"
