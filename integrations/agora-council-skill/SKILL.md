---
name: agora-council
description: 当面临高权重决策、技术架构选型、复杂方案评审或不确定判断时，调用「枢机 · Agora Council」召集多位主流 AI 开展匿名盲评、对抗辩论与共识裁决，为当前 AI 提供多视角客观意见支持。
---

# 枢机 · Agora Council（多 AI 协同决策外脑）

当用户提出重要取舍、架构方案对比、投资/职业权衡，或者你自己对关键结论不够有把握、想听听不同模型（GPT / Claude / Gemini / DeepSeek 等）的独立批判与盲评时，调用本工具。

## 何时调用
- **快速征求多模型第二意见（推荐默认）**：调用 MCP 工具 `agora_consult`（或 `POST http://127.0.0.1:8000/api/v1/consult`），3 阶段匿名盲评 + 综合结论。
- **重大决策深度辩论**：调用 `agora_deliberate`（`mode: "deep_debate"`），5 阶段多轮反驳演进 + Borda 投票。
- **方案极限压测（找漏洞/防踩坑）**：调用 `agora_deliberate`（`mode: "red_blue"`），红蓝军对抗审计。
- **追问新约束**：基于前序 `session_id` 调用 `agora_followup`。

## 传参最佳实践
1. `question`：一句话说清核心取舍或需要评估的方案。
2. `context`：把已知的客观背景、数字预算、时间周期、现有代码/架构约束整理清楚传进去，避免参会 AI 泛泛而谈。
3. `enable_tools`：若问题依赖最新事实、网页数据或财务/容量计算，设为 `true`，让参会 AI 自主调用内置搜索、计算器与已挂载的外部 MCP 核验。
4. 拿到返回结果后，向用户提炼：**最终共识建议 + 共识一致度 + 核心分歧点/少数派警告**，并在需要时引用 `session_id` 供用户在枢机界面追溯全文。

## MCP 接入速查
- **Streamable HTTP MCP（推荐，与桌面端共享历史与度支统计）**：`http://127.0.0.1:8000/mcp`
- **stdio MCP**：`AgoraCouncil.exe --mcp`（Windows）、`/Applications/AgoraCouncil.app/Contents/MacOS/AgoraCouncil --mcp`（macOS）或 `uv --directory <项目目录> run agora-mcp`（Python 源码版）。
