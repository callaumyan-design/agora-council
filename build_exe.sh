#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p dist

echo "[1/5] 正在运行 Go 独立引擎自动化测试套件..."
go test -v ./internal/server/...

echo "[2/5] 正在生成 Windows 应用图标与资源 (.png / .syso)..."
python3 packaging/generate_win_icon.py packaging/AgoraCouncil.png
if go run github.com/tc-hib/go-winres@v0.3.3 make --in packaging/winres/winres.json --out cmd/agoracouncil/rsrc --arch amd64; then
  echo "  ✓ 已生成 rsrc_windows_amd64.syso（内嵌应用图标与 DPI Manifest）"
else
  echo "  ! go-winres 跳过，将使用内置默认窗口图标继续构建"
  rm -f cmd/agoracouncil/rsrc_*.syso
fi

echo "[3/5] 正在交叉编译原生独立桌面应用 (Windows x64 GUI · 无黑框弹窗)..."
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build \
  -trimpath \
  -ldflags="-s -w -H=windowsgui" \
  -o dist/AgoraCouncil.exe \
  ./cmd/agoracouncil

rm -f cmd/agoracouncil/rsrc_*.syso

cat > dist/Windows使用说明.txt <<'EOF'
====================================================================
  枢机 · Agora Council v2.5.0 — Windows 原生独立桌面应用 (x64)
====================================================================

【一、如何启动】
直接双击运行 `AgoraCouncil.exe` 即可打开独立桌面窗口！
- 无需安装 Python、Node.js 或任何运行库（前端界面、WebView2 桌面壳与思辨引擎全部封装于单个 .exe 中）。
- 无黑色 CMD 控制台弹窗，也不需要浏览器标签页；关闭应用窗口即自动停止内置服务。
- 如需以传统浏览器网页模式运行，可在终端执行：`AgoraCouncil.exe --web`
- 历史决策档案与配置自动保存在：%USERPROFILE%\.agora-council\

【二、如何接入本机订阅或云端 API】
打开应用后，点击左侧「⚙ 模型与连接设置」进入独立设置页：
1. 本机应用 / 订阅连接（零 API 扣费）：
   - 自动扫描本机已安装的 `codex`（ChatGPT 订阅）、`claude`（Claude 订阅）、`agy` / `gemini`（Antigravity 订阅）
   - 支持手动填写路径或点击「浏览…」用系统文件选择框指定本地可执行文件，并一键实测连接。
2. 云端 API 密钥与本地 Ollama：
   - 填写 OpenRouter（单 Key 通行多模型）或 OpenAI / Anthropic / Gemini / DeepSeek / 通义千问 / Kimi / 智谱等 API Key。
3. 挂载进 Windows 版 Google Antigravity IDE 或 Claude Desktop (MCP 模式)：
   {
     "mcpServers": {
       "agora-council": {
         "command": "C:\\你的存放路径\\AgoraCouncil.exe",
         "args": ["--mcp"]
       }
     }
   }

【三、常见提示】
首次在 Windows 10/11 双击未签名的独立开源 .exe 时，若弹出「Windows 已保护你的电脑 (SmartScreen)」，
点击「更多信息」->「仍要运行」即可正常启动。
EOF

echo "[4/5] 正在打包 Windows 发行压缩包 (AgoraCouncil-Windows-x64.zip)..."
(cd dist && rm -f AgoraCouncil-Windows-x64.zip && zip -9 AgoraCouncil-Windows-x64.zip AgoraCouncil.exe Windows使用说明.txt)

echo "[5/5] 构建完成！产物校验信息："
file dist/AgoraCouncil.exe || true
ls -lh dist/AgoraCouncil.exe dist/AgoraCouncil-Windows-x64.zip
sha256sum dist/AgoraCouncil.exe dist/AgoraCouncil-Windows-x64.zip || shasum -a 256 dist/AgoraCouncil.exe dist/AgoraCouncil-Windows-x64.zip
