# 枢机 · Agora Council

> **主流多模型协同思辨、匿名交叉质询、多轮红蓝博弈与最优决策系统**  
> *Multi-LLM Collaborative Deliberation, Blind Peer Review, Adversarial Rebuttal & Optimal Decision Engine*

---

## 为什么需要「枢机 (Agora Council)」？

在面对**技术架构选型、商业战略取舍、投资资源分配、产品关键路径**等高权重决策时，直接询问单一 AI 往往存在三大结构性缺陷：

1. **单模型认知盲区与锚定偏见**：单一模型受限于自身训练语料分布与首轮生成路径依赖，容易遗漏尾部风险。
2. **顺从偏见（Sycophancy / 讨好型人格）**：单模型倾向于顺着提问者的预设倾向寻找论据，缺乏真正的逆向质疑。
3. **品牌偏见与伪共识（Groupthink）**：在普通多模型群聊中，模型看到彼此的名字或草率互评时，容易产生自我偏好或过早附和。

**枢机（Agora Council）** 融合了学术界 Multi-Agent Debate（ICML）、Mixture-of-Agents（Together AI）以及开源社区 `karpathy/llm-council`、`raiyanyahya/ensemble`、`the-ai-counsel` 的核心机制并进行了针对高价值决策的系统性重构，构建了**五阶段结构化博弈协议**：

```
问题与约束输入
   │
   ▼
[阶段 1 · 独立盲评立论]  ── 多主流 AI 搭载异构认知透镜（第一性原理 / 魔鬼代言人 / 务实执行 / 量化精算 / 终局战略）并行独立立论，彻底消除锚定效应
   │
   ▼
[阶段 2 · 匿名交叉质询]  ── 随机映射为方案 Alpha / Beta / Gamma / Delta 屏蔽厂商身份，进行四维量化打分（逻辑/可行性/风控/洞察）与致命盲点狙击
   │
   ▼
[阶段 3 · 多轮交锋演进]  ── 各模型直面针对自身的尖锐质询，执行「坚守反驳 (DEFEND) / 吸收融合 (INTEGRATE) / 转向修正 (PIVOT)」，打破群体迷思
   │
   ▼
[阶段 4 · 博达共识表决]  ── 基于演进后方案进行匿名 Borda Count 排序投票，实时解算 Kendall's W 协同系数与多维加权共识指数
   │
   ▼
[阶段 5 · 首席枢机裁决]  ── 综合全链路论据、交锋得失与少数派保留条件，输出《共同最优决策白皮书》（最优解 + 权衡矩阵 + 风险预案 + 反转触发线 + 行动路线图）
```

---

## 核心特性

- **三大思辨协议按需切换**：
  - **深度思辨博弈 (`deep_debate`)**：完整 5 阶段 + 可配置 $1\text{–}3$ 轮交锋反驳，适合重大复杂决策。
  - **快速合议 (`fast_council`)**：3 阶段极速盲评与裁决，兼顾多模型视角与低延迟。
  - **红蓝军极限施压 (`red_blue`)**：自动编排「蓝军主推 vs 红军狙击 vs 务实审计 vs 尾部风险」四方对抗，专为 Go / No-Go 拍板设计。
- **全主流大模型原生兼容（本机订阅免 API 费 + 国际/国内 API + 本地模型 + 沙盒演示）**：
  - **本机三大订阅直调（零 API 扣费，100% 官方合规通道）**：
    - **ChatGPT Plus / Pro 订阅**：通过官方 OpenAI Codex CLI (`codex exec --sandbox read-only`) 直接复用本机登录额度。
    - **Claude Pro / Max 订阅**：通过官方 Claude Code CLI (`claude -p --output-format stream-json`) 直接复用本机订阅并实时流式输出。
    - **Google Antigravity / AI Pro 订阅**：通过官方 Antigravity CLI (`agy -p`) 或 Gemini CLI (`gemini -p`) 直接复用 Google 订阅。
    - *安全隔离设计*：调用本机订阅时自动在只读临时沙盒目录运行，并自动剥离冲突的环境变量 API Key，确保走你的个人订阅 OAuth 而不误扣 API 余额。
  - **四种本机订阅使用形态全覆盖**：
    1. **本机直跑（最推荐）**：下载运行包到本地电脑，双击 `start.bat` (Windows) 或 `start_mac.command` / `./start.sh` (macOS/Linux)，自动识别本机已登录订阅。
    2. **单文件跨网桥接 (`bridge/agora_local_bridge.py`)**：服务端跑在云端/容器时，在本机终端运行零依赖桥接脚本即可将本机三大订阅实时桥接至议事厅。
    3. **网页/桌面窗口免 CLI 接力 (`manual_relay`)**：不想装任何命令行？系统在每阶段自动生成脱敏提示词卡片，一键复制到你打开的 ChatGPT / Claude / Antigravity 窗口并粘贴回传。
    4. **原生 MCP Server (`agora-mcp`)**：直接挂载进 Google Antigravity (`~/.gemini/config/mcp_config.json`)、Claude Desktop 或 Codex。
  - **国际/国内官方 API 与聚合网关**：OpenRouter、OpenAI、Anthropic、Google Gemini、DeepSeek、硅基流动 SiliconFlow、通义千问、Kimi、智谱 GLM、xAI、Ollama 本地推理与自定义网关（支持**订阅席位 + API 席位自由混编**）。
- **数学级共识度量**：内置 **Borda Count（博达计数法）**、四维准则加权分与 **Kendall's $W$ 协同一致度系数**，精确量化模型间是「高度收敛」还是「存在结构性分歧」。
- **人工追问与约束注入**：在得出最优解后，可随时追加新约束（如「预算砍半」「周期压缩至 6 周」）发起增量再博弈。
- **全链路本地持久化与一键导出**：基于本地 SQLite (`data/agora.db`) 留存全部历史会话、轮次演进与投票矩阵，支持一键导出 Markdown 决策白皮书或 JSON 审计包，同时提供终端 `agora` CLI 工具。

---

## 快速启动

### 方式零：免安装原生独立桌面应用（Windows & macOS，零黑框弹窗）

从 [GitHub Releases](https://github.com/callaumyan-design/agora-council/releases/latest) 直接下载对应平台安装包，无需安装 Python、Node.js 或任何运行库，双击即以**独立桌面窗口**启动（关闭窗口即自动退出内置服务）：

- **Windows 原生桌面版（WebView2，无 CMD 弹窗）**：[`AgoraCouncil.exe`](https://github.com/callaumyan-design/agora-council/releases/latest/download/AgoraCouncil.exe) / [`AgoraCouncil-Windows-x64.zip`](https://github.com/callaumyan-design/agora-council/releases/latest/download/AgoraCouncil-Windows-x64.zip)
  - 双击直接打开独立窗口（默认 1320×860，支持高分屏 DPI 与原生文件选择框）；支持 `AgoraCouncil.exe --mcp` 挂载至 Antigravity / Claude Desktop，或 `AgoraCouncil.exe --web` 以浏览器模式启动。
- **macOS 原生通用桌面版（WKWebView，Apple Silicon M1–M4 + Intel 二合一）**：[`AgoraCouncil-macOS.zip`](https://github.com/callaumyan-design/agora-council/releases/latest/download/AgoraCouncil-macOS.zip)
  - 解压后内含原生 **`AgoraCouncil.app`**（带 `AppIcon.icns` 图标与自动芯片架构识别）与 `首次打开一键解除Mac拦截并启动.command`（自动执行 `xattr -cr` 清除隔离标记）。
  - 针对 macOS Finder 启动环境自动注入 `/opt/homebrew/bin`、`~/.nvm`、`~/.volta`、`~/.local/bin` 等路径，确保直接识别 Mac 上的订阅 CLI；支持 `/Applications/AgoraCouncil.app/Contents/MacOS/AgoraCouncil --mcp`。
  - 同时提供终端单文件二进制：[`agoracouncil-macos-arm64`](https://github.com/callaumyan-design/agora-council/releases/latest/download/agoracouncil-macos-arm64) 与 [`agoracouncil-macos-intel`](https://github.com/callaumyan-design/agora-council/releases/latest/download/agoracouncil-macos-intel)。
- **一键重构建全平台发行包**：执行 `./build_mac.sh` 或 `./build_exe.sh`。

### 双向工具枢纽：被任意 AI 调用 & 议事厅自主调用工具（v2.7.0）

- **被其他 AI / Agent 调用（Inbound MCP Server + 同步 REST API + Agent Skill）**：
  - **双传输 MCP Server**：同时支持 `stdio`（`AgoraCouncil.exe --mcp` / `uv run agora-mcp`）与 **Streamable HTTP MCP（`POST /mcp`）**，运行桌面端后即可让 **Google Antigravity IDE、Claude Code / Desktop、Cursor / Windsurf、OpenAI Codex CLI** 直连 `http://127.0.0.1:8000/mcp`，外部 AI 发起的讨论实时同步至历史卷宗与度支费用统计。
  - **7 项标准 MCP 工具 + Prompts + Resources**：提供 `agora_consult`（快速多 AI 第二意见）、`agora_deliberate`（深度多轮辩论 / 红蓝对抗）、`agora_followup`（追加约束再博弈）、`agora_status`、`agora_list_tools`、`agora_list_sessions`、`agora_get_dossier`，自动选用你在设置页已激活的真实模型阵容（并内置 `AGORA_COUNCIL_DEPTH` 递归深度防环路保护与可选 Bearer Token 鉴权）。
  - **任意 Agent 框架同步调用**：提供 `POST /api/v1/consult`、`POST /api/v1/deliberate`、`GET /api/v1/tools/schema`（直出 OpenAI / Anthropic Function Calling JSON Schema）与可一键下载的 `SKILL.md`（`/api/v1/integrations/skill.md` 或仓库 `integrations/agora-council-skill/SKILL.md`）。
- **让议事厅里的 AI 调用工具（Outbound Tool Runtime & MCP Client）**：
  - **5 项内置免 Key 安全工具**：`web_search`（联网检索，支持自建 SearXNG）、`fetch_url`（网页正文抓取 + 内网 SSRF 防护）、`calculate`（AST/纯解析器确定性数学与财务计算，含 `compound()` 复利与 `pmt()` 等额本息）、`current_time`（权威当前时间）、`query_past_decisions`（检索本地历史廷议档案）。
  - **外接任意外部 MCP 服务器与自定义 HTTP Webhook 工具**：在「枢机设置 → 双向工具枢纽」中可视化添加 `stdio` 或 `http` 外部 MCP 服务器（支持一键「探测工具」）以及无代码自定义 HTTP 工具。
  - **全渠道兼容与全程留痕**：OpenAI 兼容接口与 Anthropic 接口优先使用原生 Function Calling，遇到不支持 `tools` 参数的网关及本机订阅 CLI（Codex / Claude / Antigravity）自动无感切换至通用 `<tool_call>` 核验协议；每次工具调用实时流式展示在席位卡片与「5. 工具查证」审计页签，并写入 Markdown 决策白皮书。

### 紫宸玄漆视觉体系与「浑天三辰仪」图腾（v2.6.0）

- **UI-A2「紫宸玄漆 · 泥金诏策」顶部匾额中轴架构**：
  - 彻底取消拥挤的常驻左侧边栏，升级为**顶部紫宸玄漆匾额导航栏**（`议政主殿` / `历史卷宗` / `度支费用` / `枢机设置` / `启奏新议`）+ 宽幅对称议政画布；历史档案与实时进行中任务卡收纳至一键滑出的**金匮历史卷宗抽屉**，视野更舒展。
  - **错金回纹角花 + 倾斜朱砂「枢机钦定」方印**：奏疏输入台、综合决策白皮书与度支汇总卡片配备精致泥金角框，综合结论完成时自动盖印「枢机钦定」朱砂篆框印记；支持**玄漆（暗色默认）**与**宋宣金石（昼色）**一键切换，双轴费用图表随昼夜主题自动同步配色。
- **「浑天三辰仪」纯图形 Logo（Logo A4）与 20+ 定制金石矢量图标**：
  - 桌面端 `.exe` / `.app` 图标与网页 Favicon 全面升级为纯 Python 解析 SDF 抗锯齿渲染的**汉唐铜铸浑天仪图腾**（玄漆方印 + 泥金子午环 + 斜交黄道游仪 + 朱砂天枢宝珠 + 云座，彻底零文字）。
  - 全站彻底移除粗糙 Emoji，替换为统一的 1.65px 金石线性 SVG 图标库（`static/js/icons.js`）。

### Token 计费与用量统计（v2.5.0，参考 `dshx-token-cost`）

- **独立「度支费用」面板 + 会话级实时消耗展示**：
  - **严格四桶互斥统计**：流式接口自动请求 `stream_options.include_usage`（不兼容旧网关自动无感回退）与 Anthropic `message_start`/`message_delta`，精确区分 `输入（未缓存）`、`输出`、`缓存读`、`缓存写` 四项之和，推理/思考 token 单列展示不重复计费；同时自动回溯历史真实会话，离线演示沙盒不污染费用统计。
  - **API 实付 vs 本机订阅折算价值**：清晰区分云端 API 估算花费与本机订阅 CLI（Codex / Claude Code / Antigravity）按官方 API 牌价折算的等价价值；内置多厂商价目表，通义千问、DeepSeek、智谱、Kimi 按官方人民币牌价直算不受汇率漂移影响，同时支持 `¥ 人民币` / `$ 美元` 实时切换与 24 小时磁盘缓存汇率（`open.er-api.com` → `frankfurter.app`）。
  - **多平台余额直读 + 可视化图表**：支持自动查询 DeepSeek、OpenRouter、硅基流动账户余额；提供「当天 / 当月 / 7 天 / 14 天 / 30 天 / 90 天 / 自定义」区间筛选、按小时「时间线 / 24 小时分布」双轴堆叠图、可点击展开模型明细的每日用量表与多路由合并的按模型汇总表（固定百分比列宽，窄屏零横向溢出）。
  - **每场讨论随处可见消耗**：讨论页顶部、综合结论 KPI 栏、历史卷宗抽屉与导出的 Markdown 白皮书均展示本场 Token 与估算费用，点击即可直达用量明细。

### 简洁工作台体验与真实讨论质量优化（v2.4.1）

- **实时进度条与自由切换页面不丢进度**：
  - 讨论页顶部配备可视化动态进度条、精确百分比、各阶段已完成 AI 计数（如 `阶段 1/3 · 独立发表观点（已完成 1/2 位 AI）`）与实时耗时。
  - 发起讨论后立即置顶显示带脉冲指示灯和迷你进度条的实时任务卡；思考期间随时切去设置页、历史记录或新讨论页都不会中断后台运行，顶栏持续展示「● 讨论进行中 · 返回查看 →」胶囊，随时一键回到正在进行的讨论。

- **说人话、讲具体的真实多 AI 讨论体验**：
  - 全面重写分工、独立观点、匿名挑刺、回应修正与综合总结提示词：强制紧扣用户具体背景与数字说大白话，杜绝无关的抽象商学院/互联网黑话；默认交锋轮数精简为 **1 轮**，兼顾深度与效率。
  - **零模板污染与诚实报错**：真实模型调用失败、超时或手动停止时，绝不再偷偷塞入演示沙盒模板文字冒充真实回复；支持单席失败优雅降级、汇总模型自动故障转移、10 秒 SSE 心跳保活以及顶部「停止讨论」一键中断。
  - **推理模型与本机 CLI 深度适配**：修复 `agy` CLI 传参方式（直接通过 `-p` 传递完整提示词），并将 OpenAI 兼容接口 `max_tokens` 下限提升至 8192，彻底解决思考模型正文截断或空输出问题。
- **全渠道实时获取模型列表 + 按需激活**：不再依赖硬编码静态列表。
  - **本机订阅直连**：Antigravity (`agy`) 自动执行 `agy models` 实时获取最新模型；ChatGPT (`codex`) 自动读取本机 `~/.codex/models_cache.json`；Claude Code 自动读取本机配置与最新别名。
  - **云端 API / 本地 Ollama / 自定义网关**：点击「获取模型」实时拉取 `/models`（Anthropic `/v1/models`、Gemini `/v1beta/models`、Ollama `/api/tags` 等），支持搜索、隐藏/非对话模型过滤、一键激活与手动添加模型 ID。
- **主界面只外显有效且已激活的 AI**：议事台参会区彻底告别未配置的灰色模型堆砌，只展示当前真正可用并已激活的模型（已检出的本机订阅 + 设置页激活的云端/本地模型），零配置或单模型场景均有清晰的引导与同模型多视角分身支持。
- **默认自动职责分配**：勾选参会 AI 后默认开启「自动分配职责」，系统会结合具体议题与各模型特性自动分派互不重叠的分析视角（优先使用快速接口分工并即时呈现页面，也可随时切回手动指定）。
- **独立「模型与连接设置」页面**：本机应用路径支持手动填写 + 系统原生文件选择框「浏览…」+ 一键实测；云端 API、Ollama / 自定义网关、双向工具与 MCP 枢纽分区清晰收纳。

### 方式一：一键脚本启动（macOS / Linux / Windows 源码版）

```bash
./start.sh
```

服务默认监听 `http://0.0.0.0:8000`（可通过环境变量 `AGORA_PORT` 修改）。

### 方式二：手动运行

```bash
uv sync --extra dev
uv run uvicorn agora.main:app --host 0.0.0.0 --port 8000
```

### 方式三：命令行 CLI 直接发起多模型决策

```bash
# 使用当前配置或沙盒模式直接在终端运行一场多模型辩论并输出最优解
uv run agora debate "初创团队做 ToB AI SaaS，应该优先做私有化部署大客户还是公有云 PLG 订阅？" --mode deep_debate --rounds 2

# 导出某次历史决策为 Markdown 报告
uv run agora list
uv run agora export <session_id> --output decision_report.md
```

### 运行自动化测试套件

```bash
uv run pytest -v
go test -v ./internal/server/...
```

---

## 目录结构

```text
agora-council/
├── agora/
│   ├── main.py            # FastAPI 服务、实时 SSE、Streamable HTTP /mcp 与 /api/v1/* 外部工具接口
│   ├── engine.py          # 五阶段思辨与多轮博弈状态机引擎（集成工具调用与证据账本）
│   ├── tools.py           # 双向工具运行时：5 项内置安全工具 + stdio/HTTP MCP 客户端 + 自定义 HTTP 工具
│   ├── mcp_server.py      # MCP Server (stdio & HTTP) 7 项工具、Prompts/Resources、智能选席与递归防护
│   ├── providers.py       # 16 类大模型/本机订阅异步网关 + 原生/通用工具调用循环
│   ├── local_cli.py       # 本机 ChatGPT(codex)/Claude(claude)/Antigravity(agy) 订阅无头适配器
│   ├── token_cost.py      # 四桶互斥 Token 计费、多平台余额查询与汇率缓存
│   ├── scoring.py         # 匿名映射、容错解析器、Borda 计数与 Kendall's W 算法
│   ├── presets.py         # 供应商目录、8 大认知透镜与预设席位阵容
│   ├── demo_simulator.py  # 零密钥开箱即用多视角推演沙盒引擎
│   ├── storage.py         # SQLite 会话持久化、密钥脱敏存储与 Markdown 报告导出
│   ├── models.py          # Pydantic 强类型数据契约
│   └── cli.py             # 终端交互与批处理命令行工具
├── cmd/agoracouncil/      # Go 原生桌面端入口（WebView2 / WKWebView / --web / --mcp）
├── internal/server/       # Go 原生等价引擎（engine / providers / tools / mcp / tokencost / handlers）
├── integrations/          # Agent Skill (SKILL.md) 等外部 AI 客户端开箱即用接入文件
├── static/
│   ├── index.html         # UI-A2 紫宸玄漆语义化前端工作台
│   ├── css/index.css      # 原生 CSS 设计系统（玄漆暗色 + 宋宣昼色双主题）
│   └── js/                # 模块化 ES6 前端（app / api / render / icons / token_cost / tools_ui）
├── tests/                 # Python 单元测试与端到端 API / 工具 / MCP 测试套件
└── HANDOFF.md             # 开发者交接文档
```
