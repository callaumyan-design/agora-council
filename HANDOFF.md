# 枢机 · Agora Council — 项目交接文档 (HANDOFF)

> 版本：v2.7.0 ｜ 协议：MIT ｜ 更新日期：2026-12-10

本文档面向接手维护/二次开发的工程师，帮助你 30 分钟内理解架构、跑通构建、找到关键代码。终端用户使用说明请看 [README.md](README.md)。

---

## 1. 项目定位

让多个主流大模型（GPT / Claude / Gemini / DeepSeek / Qwen / Kimi / GLM / Grok / 本地 Ollama …）就同一个重要决策进行
**独立提案 → 匿名盲评互审 → 多轮对抗辩论 → 博达计票 + Kendall's W 共识度 → 主席综合**，输出一份可追溯的「最优共同解」决策档案。

v2.7.0 起具备**双向工具枢纽**能力：
- **被外部 AI 调用**：通过 `stdio` MCP、Streamable HTTP `/mcp`、同步 REST `/api/v1/consult` & `/api/v1/deliberate` 及 `SKILL.md`，让 Antigravity / Claude / Cursor / Codex / 任意 Agent 把枢机当作多 AI 决策工具调用。
- **调用外部工具**：议事厅内各席位 AI 在立论与辩论阶段可自主调用 5 项内置安全工具、外接 `stdio`/`http` MCP 服务器工具及自定义 HTTP Webhook 工具。

支持三类模型接入：
1. **云端 API**（OpenRouter 单 Key 通行 / 各家官方 / 国内网关 / 自定义 OpenAI 兼容网关）
2. **本机订阅零额外费用**：ChatGPT Plus/Pro (`codex exec`)、Claude Pro/Max (`claude -p`)、Antigravity (`agy -p` / `gemini -p`)
3. **零 Key 沙盒模拟器**（演示 / 测试用）

## 2. 两套等价实现

| 实现 | 位置 | 用途 |
|---|---|---|
| Python 版（FastAPI + SSE） | `agora/` | 源码运行、开发调试、CLI、MCP |
| Go 原生桌面版（WebView2 / WKWebView） | `cmd/agoracouncil/`, `internal/server/`, `embed_assets.go` | 编译为单文件独立桌面应用（Windows `.exe` 无黑框、macOS `.app` 原生窗口），内嵌前端与系统文件选择框 |

两者共用 `static/` 前端与 `bridge/agora_local_bridge.py`，REST/SSE/MCP/工具协议保持 1:1 一致。**修改接口或协议时，两边都要同步改**，并各自跑测试。

## 3. 目录速查

```
agora/
  main.py          FastAPI 入口、SSE 流、Streamable HTTP /mcp、/api/v1/* 与 /api/tools/*
  engine.py        五阶段思辨引擎（集成工具调用循环与已核验工具证据账本）
  tools.py         出站工具运行时（5 项内置工具、SSRF 防护、stdio/HTTP MCP 客户端、自定义 HTTP 工具）
  mcp_server.py    入站 MCP Server（7 项工具、Prompts/Resources、智能选席、递归深度防护、Schema 生成）
  providers.py     16 个模型供应商定义 + 智能路由 + 原生/通用工具调用循环
  local_cli.py     codex / claude / agy|gemini 无头调用（只读临时目录、剥离 API_KEY、注入 AGORA_COUNCIL_DEPTH）
  bridge_hub.py    远程笔记本桥接 (LocalBridgeHub) + 网页手动接力 (ManualRelayBroker)
  scoring.py       匿名别名洗牌、容错解析、Borda Count、Kendall's W
  presets.py       议会预设（席位组合）
  demo_simulator.py 零 Key 模拟器
  storage.py       SQLite 持久化、工具配置/外部令牌存储 + Markdown 决策档案导出
  token_cost.py    Token 四桶计费、人民币/美元价目表、实时汇率缓存、余额查询与用量报表
  cli.py           `agora` Rich 命令行
static/            原生 HTML/CSS/JS 前端（UI-A2 紫宸玄漆架构：index.html, css/index.css, js/icons.js, js/token_cost.js, js/tools_ui.js）
integrations/      Agent Skill (`agora-council-skill/SKILL.md`)
bridge/            单文件远程桥接脚本（在用户自己电脑上运行）
internal/server/   Go 版等价实现（engine / providers / tools / mcp / storage / handlers / tokencost）
cmd/agoracouncil/  Go 桌面主程序（Windows WebView2 / macOS WKWebView 独立窗口、--web、--mcp）
packaging/         纯 Python 解析 SDF 渲染 Logo A4（浑天三辰仪）macOS AppIcon.icns 与 Windows 7 档原生 PNG / winres.json
tests/             pytest 测试套件（API、引擎、自动职责分配、打分、订阅、Token 计费、双向工具与 MCP）
build_exe.sh       编译 Windows x64 GUI .exe (-H=windowsgui) + 图标资源 + zip
build_mac.sh       编译 macOS arm64 + x86_64（macOS 下启用 CGO 原生 WKWebView），组装通用 .app + zip
.github/workflows/release.yml  多平台 CI：Ubuntu 测试 + Windows/macOS 原生桌面构建 + 自动发布 Release & SHA256SUMS
```

## 4. 本地开发

```bash
# Python 版
uv sync --extra dev          # 或 pip install -e ".[dev]"
./start.sh                   # http://localhost:8000
.venv/bin/pytest -v          # 全部自动化测试

# Go 版
go vet ./...
go test -v ./internal/server/...
go run ./cmd/agoracouncil    # 自动打开桌面窗口（或加 --web / --mcp）
```

配置：复制 `.env.example` 为 `.env`，或直接在「枢机设置」中可视化填写。
运行数据：Python 版存放在 `data/`；Go 版存放在 `~/.agora-council/`。**两者都已在 `.gitignore` 中，切勿提交。**

## 5. 构建与发布

```bash
bash build_exe.sh   # → dist/AgoraCouncil.exe, dist/AgoraCouncil-Windows-x64.zip
bash build_mac.sh   # → dist/AgoraCouncil-macOS.zip（通用 .app）, dist/agoracouncil-macos-{arm64,intel}
```

发布新版本（推荐走 CI）：
```bash
# 同步修改版本号：pyproject.toml、agora/__init__.py、internal/server/types.go、build_mac.sh、build_exe.sh、packaging/winres/winres.json、static/index.html
git tag -a v2.7.0 -m "v2.7.0" && git push origin v2.7.0
```
GitHub Actions 会自动测试、编译并把全平台安装包与 `SHA256SUMS.txt` 挂到对应 Release。

## 6. 已知事项 / 注意点

- **未签名**：Windows 首次运行会出现 SmartScreen（「更多信息 → 仍要运行」）；macOS 需用压缩包内「首次打开一键解除Mac拦截并启动.command」或右键打开。如需正式分发，建议接入 Windows 代码签名与 Apple Developer ID 公证。
- **订阅 CLI 依赖**：本机订阅模式需要用户自行安装并登录 `codex` / `claude` / `agy`(或 `gemini`) CLI；官方 CLI 参数变更时需更新 `agora/local_cli.py` 与 `internal/server/providers.go`。
- **防递归环路与安全**：
  - 每次派发本地订阅 CLI 或外部 MCP 工具时，自动递增 `AGORA_COUNCIL_DEPTH` 环境变量与 `X-Agora-Call-Depth` HTTP 头；入站 `/mcp` 和 `/api/v1/*` 检测到深度 `>= AGORA_MAX_RECURSION_DEPTH`（默认 1）时立即拒绝，杜绝「外部 AI → 枢机 → 本地 CLI → 再调枢机」死循环。
  - `fetch_url` 与自定义 HTTP 工具默认拦截环回/私网/云元数据 IP（SSRF 防护）；`calculate` 使用纯 AST/递归下降解析器，零 `eval`。
  - 如需将 `/mcp` 或 `/api/v1/*` 暴露至局域网，务必在「枢机设置 → 双向工具枢纽」中启用 Bearer Token 令牌。
- **真实模式零模板兜底与取消保护**：真实模型调用失败或客户端中断时，绝不回退至演示沙盒模板文案。

## 7. 后续可选路线

- 接入代码签名 / 公证
- 更多投票规则（Condorcet / Schulze）、加权席位
- 决策档案导出 PDF、多人协作分享链接

