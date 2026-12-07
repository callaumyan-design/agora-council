#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p dist

echo "[1/4] 正在运行 Go 独立引擎自动化测试套件..."
go test -v ./internal/server/...

echo "[2/4] 正在交叉编译原生单文件 Windows 64位可执行程序 (AgoraCouncil.exe)..."
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build \
  -trimpath \
  -ldflags="-s -w" \
  -o dist/AgoraCouncil.exe \
  ./cmd/agoracouncil

cat > dist/Windows使用说明.txt <<'EOF'
====================================================================
  枢机 · Agora Council — Windows 独立单文件免安装版 (x64)
====================================================================

【一、如何启动】
直接双击运行 `AgoraCouncil.exe` 即可！
- 无需安装 Python、Node.js 或任何第三方运行库（前端界面与思辨引擎均已内嵌于单个 .exe 中）。
- 启动后会自动弹出默认浏览器打开工作台（默认 http://127.0.0.1:8000，端口冲突会自动顺延）。
- 请保持黑色控制台窗口开启；关闭窗口即停止本地服务。
- 历史决策档案与配置自动保存在：%USERPROFILE%\.agora-council\

【二、如何直接调用你电脑上的 ChatGPT / Claude / Antigravity 订阅（零 API 费）】
1. 本机 CLI 自动直调（推荐）：
   只要你的 Windows 电脑安装并登录过以下任一官方 CLI，`AgoraCouncil.exe` 启动时会自动检出并直接调用：
   - ChatGPT Plus/Pro 订阅 : npm install -g @openai/codex   然后运行 codex login
   - Claude Pro/Max 订阅   : npm install -g @anthropic-ai/claude-code   然后运行 claude
   - Antigravity 订阅      : 安装官方 agy CLI (或 npm install -g @google/gemini-cli) 并登录

2. 网页 / 桌面窗口免安装 CLI 接力：
   不想装任何命令行？在工作台点击「网页/桌面订阅免 CLI 接力」预设，每轮点击「复制提示词」粘贴至你打开的
   ChatGPT / Claude / Antigravity 窗口，再将回复粘回即可完成全流程匿名盲评与博达计票！

3. 挂载进 Windows 版 Google Antigravity IDE 或 Claude Desktop (MCP 模式)：
   在 mcp_config.json 中填入：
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

echo "[3/4] 正在打包 Windows 绿色发行压缩包 (AgoraCouncil-Windows-x64.zip)..."
(cd dist && rm -f AgoraCouncil-Windows-x64.zip && zip -9 AgoraCouncil-Windows-x64.zip AgoraCouncil.exe Windows使用说明.txt)

echo "[4/4] 构建完成！产物校验信息："
file dist/AgoraCouncil.exe
ls -lh dist/AgoraCouncil.exe dist/AgoraCouncil-Windows-x64.zip
sha256sum dist/AgoraCouncil.exe dist/AgoraCouncil-Windows-x64.zip
