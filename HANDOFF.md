# 枢机 · Agora Council — 项目交接文档 (HANDOFF)

> 版本：v2.6.0 ｜ 协议：MIT ｜ 更新日期：2026-12-08

本文档面向接手维护/二次开发的工程师，帮助你 30 分钟内理解架构、跑通构建、找到关键代码。终端用户使用说明请看 [README.md](README.md)。

---

## 1. 项目定位

让多个主流大模型（GPT / Claude / Gemini / DeepSeek / Qwen / Kimi / GLM / Grok / 本地 Ollama …）就同一个重要决策进行
**独立提案 → 匿名盲评互审 → 多轮对抗辩论 → 博达计票 + Kendall's W 共识度 → 主席综合**，输出一份可追溯的「最优共同解」决策档案。

支持三类模型接入：
1. **云端 API**（OpenRouter 单 Key 通行 / 各家官方 / 国内网关 / 自定义 OpenAI 兼容网关）
2. **本机订阅零额外费用**：ChatGPT Plus/Pro (`codex exec`)、Claude Pro/Max (`claude -p`)、Antigravity (`agy -p` / `gemini -p`)
3. **零 Key 沙盒模拟器**（演示 / 测试用）

## 2. 两套等价实现

| 实现 | 位置 | 用途 |
|---|---|---|
| Python 版（FastAPI + SSE） | `agora/` | 源码运行、开发调试、CLI、MCP |
| Go 原生桌面版（WebView2 / WKWebView） | `cmd/agoracouncil/`, `internal/server/`, `embed_assets.go` | 编译为单文件独立桌面应用（Windows `.exe` 无黑框、macOS `.app` 原生窗口），内嵌前端与系统文件选择框 |

两者共用 `static/` 前端与 `bridge/agora_local_bridge.py`，REST/SSE 接口保持一致。**修改接口或协议时，两边都要同步改**，并各自跑测试。

## 3. 目录速查

```
agora/
  main.py          FastAPI 入口、SSE 流、下载路由
  engine.py        五阶段思辨引擎（提案/盲评/辩论/投票/综合）
  providers.py     16 个模型供应商定义 + 单 Key / 订阅智能路由
  local_cli.py     codex / claude / agy|gemini 无头调用（只读临时目录、剥离 API_KEY 环境变量）
  bridge_hub.py    远程笔记本桥接 (LocalBridgeHub) + 网页手动接力 (ManualRelayBroker)
  mcp_server.py    agora-mcp：JSON-RPC 2.0 stdio MCP 服务
  scoring.py       匿名别名洗牌、容错解析、Borda Count、Kendall's W
  presets.py       议会预设（席位组合）
  demo_simulator.py 零 Key 模拟器
  storage.py       SQLite 持久化 + Markdown 决策档案导出
  token_cost.py    Token 四桶计费、人民币/美元价目表、实时汇率缓存、余额查询与用量报表
  cli.py           `agora` Rich 命令行
static/            原生 HTML/CSS/JS 前端（UI-A2 紫宸玄漆架构：index.html, css/index.css, js/icons.js, js/token_cost.js 等）
bridge/            单文件远程桥接脚本（在用户自己电脑上运行）
internal/server/   Go 版引擎/打分/供应商/存储/MCP/HTTP 处理/Token 计费（tokencost.go）
cmd/agoracouncil/  Go 桌面主程序（Windows WebView2 / macOS WKWebView 独立窗口、--web、--mcp）
packaging/         纯 Python 解析 SDF 渲染 Logo A4（浑天三辰仪）macOS AppIcon.icns 与 Windows AgoraCouncil.png / winres.json
tests/             pytest 测试（API、引擎、自动职责分配、打分、订阅）
build_exe.sh       编译 Windows x64 GUI .exe (-H=windowsgui) + 图标资源 + zip
build_mac.sh       编译 macOS arm64 + x86_64（macOS 下启用 CGO 原生 WKWebView），组装通用 .app + zip
.github/workflows/release.yml  多平台 CI：Ubuntu 测试 + Windows/macOS 原生桌面构建 + 自动发布 Release & SHA256SUMS
```

## 4. 本地开发

```bash
# Python 版
uv sync --extra dev          # 或 pip install -e ".[dev]"
./start.sh                   # http://localhost:8000
.venv/bin/pytest -v          # 13 项测试

# Go 版
go test -v ./internal/server/...
go run ./cmd/agoracouncil    # 自动打开浏览器
```

配置：复制 `.env.example` 为 `.env`，或直接在网页右上角「模型与密钥」中可视化填写。
运行数据：Python 版存放在 `data/`；Go 版存放在 `~/.agora-council/`。**两者都已在 `.gitignore` 中，切勿提交。**

## 5. 构建与发布

```bash
bash build_exe.sh   # → dist/AgoraCouncil.exe, dist/AgoraCouncil-Windows-x64.zip
bash build_mac.sh   # → dist/AgoraCouncil-macOS.zip（通用 .app）, dist/agoracouncil-macos-{arm64,intel}
```

发布新版本（推荐走 CI）：
```bash
# 同步修改版本号：pyproject.toml、agora/__init__.py、internal/server/types.go、build_mac.sh
git tag -a v2.4.1 -m "v2.4.1" && git push origin v2.4.1
```
GitHub Actions 会自动测试、编译并把安装包挂到对应 Release。

## 6. 已知事项 / 注意点

- **未签名**：Windows 首次运行会出现 SmartScreen（「更多信息 → 仍要运行」）；macOS 需用压缩包内「首次打开一键解除Mac拦截并启动.command」或右键打开。如需正式分发，建议接入 Windows 代码签名与 Apple Developer ID 公证。
- **订阅 CLI 依赖**：本机订阅模式需要用户自行安装并登录 `codex` / `claude` / `agy`(或 `gemini`) CLI；官方 CLI 参数变更时需更新 `agora/local_cli.py` 与 `internal/server/providers.go`。
- **模型列表动态拉取与激活**：设置页通过 `POST /api/providers/models` 实时拉取各服务商模型列表，用户勾选后写入 `enabled_models`；主界面只外显当前有效且已激活的模型，不再依赖硬编码模型名。
- **真实模式零模板兜底与取消保护**：真实模型调用失败或客户端中断时，绝不回退至演示沙盒模板文案；通过 `ctx.Err()` 阶段边界检查、SSE 10 秒保活心跳、单席降级与汇总模型自动故障转移保障真实讨论的诚实与稳定。
- **安全**：本地 CLI 在只读临时目录中运行，并剥离多余的 `*_API_KEY` 环境变量，避免误计费或误操作；新增供应商时请保持这一约束。

## 7. 后续可选路线

- 接入代码签名 / 公证
- 更多投票规则（Condorcet / Schulze）、加权席位
- 决策档案导出 PDF、多人协作分享链接
