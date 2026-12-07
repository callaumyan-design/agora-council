#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p dist

echo "[1/5] 正在运行 Go 独立引擎自动化测试套件..."
go test -v ./internal/server/...

echo "[2/5] 正在交叉编译 macOS 原生双架构二进制 (Apple Silicon arm64 + Intel x86_64)..."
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
  <string>2.1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>2.1.0</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>AgoraCouncil</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
  <key>LSUIElement</key>
  <true/>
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

# Direct CLI / --mcp stdio pass-through when invoked with flags
if [ "$#" -gt 0 ]; then
  exec "$BIN" "$@"
fi

DATA_DIR="${AGORA_DATA_DIR:-$HOME/.agora-council}"
mkdir -p "$DATA_DIR"
PID_FILE="$DATA_DIR/agora.pid"
URL_FILE="$DATA_DIR/server.url"
LOG_FILE="$DATA_DIR/agora.log"

# If already running, simply open the active URL in browser
if [ -f "$PID_FILE" ] && [ -f "$URL_FILE" ]; then
  EXISTING_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  EXISTING_URL="$(cat "$URL_FILE" 2>/dev/null || true)"
  if [ -n "$EXISTING_PID" ] && kill -0 "$EXISTING_PID" 2>/dev/null && [ -n "$EXISTING_URL" ]; then
    if curl -sf --max-time 1 "$EXISTING_URL/api/health" >/dev/null 2>&1; then
      open "$EXISTING_URL"
      osascript -e "display notification \"已在浏览器打开工作台 ($EXISTING_URL)\" with title \"枢机 · Agora Council\"" 2>/dev/null || true
      exit 0
    fi
  fi
fi

# Launch daemon in background (binary auto-opens default browser once port is bound)
nohup "$BIN" >>"$LOG_FILE" 2>&1 </dev/null &
osascript -e 'display notification "本地多模型思辨服务已启动，正在打开浏览器…" with title "枢机 · Agora Council"' 2>/dev/null || true
exit 0
EOF
chmod 0755 "$APP_DIR/Contents/MacOS/AgoraCouncil"

cat > "$MAC_STAGE/首次打开一键解除Mac拦截并启动.command" <<'EOF'
#!/usr/bin/env bash
DIR="$(cd "$(dirname "$0")" && pwd)"
echo "正在清除 macOS 下载隔离标记 (Gatekeeper Quarantine) 并启动 枢机 · Agora Council..."
xattr -cr "$DIR/AgoraCouncil.app" 2>/dev/null || true
chmod +x "$DIR/AgoraCouncil.app/Contents/MacOS/"* 2>/dev/null || true
open "$DIR/AgoraCouncil.app"
echo "✓ 已启动！浏览器将自动打开工作台（你也可以将 AgoraCouncil.app 拖入『应用程序 / Applications』文件夹）。"
EOF

cat > "$MAC_STAGE/停止枢机后台服务.command" <<'EOF'
#!/usr/bin/env bash
PID_FILE="${AGORA_DATA_DIR:-$HOME/.agora-council}/agora.pid"
if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    rm -f "$PID_FILE"
    osascript -e 'display notification "枢机本地后台服务已安全停止。" with title "枢机 · Agora Council"' 2>/dev/null || true
    echo "✓ 枢机 (Agora Council) 后台服务已停止 (PID: $PID)。"
    exit 0
  fi
fi
echo "当前没有正在运行的枢机后台服务。"
EOF

chmod 0755 "$MAC_STAGE/首次打开一键解除Mac拦截并启动.command" "$MAC_STAGE/停止枢机后台服务.command"

cat > "$MAC_STAGE/macOS使用说明.txt" <<'EOF'
====================================================================
  枢机 · Agora Council — macOS 原生通用应用版 (Apple Silicon + Intel)
====================================================================

本应用包同时内嵌 Apple Silicon (M1/M2/M3/M4 arm64) 与 Intel (x86_64) 原生双架构引擎，
无需安装 Python、Node.js 或任何运行库，所有前端与思辨引擎均已静态封装。

【一、首次运行指南（重要：关于 macOS 未签名应用提示）】
从浏览器下载解压后，macOS Gatekeeper 默认会拦截未经过 Apple 商业公证的独立应用：
- 方法 A（最简单）：右键点击 `首次打开一键解除Mac拦截并启动.command` -> 选择「打开」，即可一键清除隔离属性并启动！
- 方法 B（终端命令）：在终端执行 `xattr -cr AgoraCouncil.app` 后即可像普通 App 一样双击 `AgoraCouncil.app`（也可拖入 /Applications 应用程序目录）。
- 方法 C（系统设置）：双击后若提示无法验证开发者，前往「系统设置 -> 隐私与安全性」底部点击「仍要打开」。

启动后：
- 自动在默认浏览器打开工作台（默认 http://127.0.0.1:8000，端口被占用会自动顺延）。
- 再次双击 `AgoraCouncil.app` 会直接唤醒浏览器打开当前工作台，不会重复启动多个进程。
- 如需关闭后台服务，双击同目录下的 `停止枢机后台服务.command` 即可。
- 历史决策档案与配置保存在：`~/.agora-council/`

【二、自动调用你 Mac 上的 ChatGPT / Claude / Antigravity 订阅（零 API 费）】
应用已针对 macOS Finder 启动环境自动注入 `/opt/homebrew/bin`、`~/.nvm`、`~/.volta`、`~/.local/bin` 等路径，
只要你在 Mac 终端登录过以下任一官方 CLI，即可零配置直调：
  1. ChatGPT Plus/Pro 订阅 : npm install -g @openai/codex && codex login
  2. Claude Pro/Max 订阅   : npm install -g @anthropic-ai/claude-code && claude
  3. Antigravity 订阅      : agy auth login  (或 npm install -g @google/gemini-cli && gemini)

不想装任何 CLI？可在网页点击「网页/桌面订阅免 CLI 接力」，与你打开的 Mac 桌面端/网页窗口一键复制粘贴协同！

【三、挂载进 Mac 版 Google Antigravity IDE 或 Claude Desktop (MCP 模式)】
编辑 `~/.gemini/config/mcp_config.json`（假设已拖入 /Applications）：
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
(cd dist/AgoraCouncil-macOS && zip -r -9 -y ../AgoraCouncil-macOS.zip AgoraCouncil.app "首次打开一键解除Mac拦截并启动.command" "停止枢机后台服务.command" "macOS使用说明.txt")

echo "[5/5] 同步刷新 Windows AgoraCouncil.exe 确保双端内嵌最新前端..."
./build_exe.sh

echo "================================================================"
echo "  macOS & Windows 全平台独立包构建完毕！"
file dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel dist/AgoraCouncil.exe
ls -lh dist/AgoraCouncil-macOS.zip dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel dist/AgoraCouncil.exe
sha256sum dist/AgoraCouncil-macOS.zip dist/agoracouncil-macos-arm64 dist/agoracouncil-macos-intel
echo "================================================================"
