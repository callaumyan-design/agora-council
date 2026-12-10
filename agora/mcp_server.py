"""Official Model Context Protocol (MCP) Server (stdio + Streamable HTTP) & External Agent Tool Facade for Agora Council.

Allows ANY AI assistant or agent framework to summon Agora Council multi-model deliberations as a tool:
- Google Antigravity IDE (`~/.gemini/config/mcp_config.json` — stdio or Streamable HTTP `/mcp`)
- Claude Desktop & Claude Code (`claude mcp add ...` or HTTP `/mcp`)
- Cursor / Windsurf / Cline / Roo Code (`mcp.json`)
- OpenAI Codex CLI (`~/.codex/config.toml`)
- OpenAI Function Calling / Anthropic Tool Use / LangChain / Dify / Coze / n8n (`/api/v1/consult`, `/api/v1/deliberate`, `/api/v1/tools/schema`)
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .engine import run_deliberation_stream
from .local_cli import SUBSCRIPTION_SPECS, detect_local_subscription_clis, find_cli_binary
from .models import DeliberationMode, DeliberationRequest, SeatConfig
from .presets import PROVIDER_CATALOG, SUBSCRIPTION_TRIO_SEATS
from .storage import AgoraStorage, export_session_markdown
from .tools import ToolRegistry, current_call_depth, max_recursion_depth

MCP_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "agora_consult",
        "description": (
            "快速召集多位主流 AI（自动使用本机已登录的 ChatGPT/Claude/Antigravity 订阅与已激活的 API 模型）"
            "开展 3 阶段匿名盲评与综合，快速返回共识结论、主要分歧与行动建议，适合在决策、方案评审或拿不准时寻求多模型第二意见。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "需要多模型共同评估的问题、方案或取舍"},
                "context": {"type": "string", "description": "可选背景、约束条件、代码/业务现状或备选方案"},
                "models": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选指定参会模型，格式如 ['openai:gpt-4o', 'claude_sub:sonnet', 'deepseek:deepseek-reasoner']；留空则自动选用当前已激活的异构模型阵容",
                },
                "enable_tools": {
                    "type": "boolean",
                    "description": "是否允许参会 AI 在讨论期间调用联网搜索、计算器、外部 MCP 等核验工具",
                },
                "output_format": {
                    "type": "string",
                    "enum": ["summary", "full_markdown", "json"],
                    "default": "summary",
                    "description": "返回格式：summary（精炼结论+共识度，默认）、full_markdown（完整白皮书）、json（结构化字段）",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "agora_deliberate",
        "description": (
            "召集多个主流 AI 开展完整的深度思辨博弈（deep_debate 5 阶段多轮交锋）或红蓝对抗压测（red_blue），"
            "经过独立立论、匿名交叉挑刺、多轮反驳演进、Borda 计票与 Kendall's W 共识测算，返回权威《共同最优决策白皮书》。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "需要权衡的重大决策、技术选型或战略判断问题"},
                "context": {"type": "string", "description": "可选背景、数字约束、风险偏好与限制条件"},
                "mode": {
                    "type": "string",
                    "enum": ["deep_debate", "fast_council", "red_blue"],
                    "default": "deep_debate",
                    "description": "思辨协议：deep_debate（深度多轮辩论）、fast_council（快速盲评合议）、red_blue（红蓝对抗极限压测）",
                },
                "rebuttal_rounds": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                "models": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选参会模型列表，如 ['chatgpt_sub:default', 'claude_sub:default', 'antigravity_sub:default']",
                },
                "auto_assign_roles": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否根据议题自动为各模型分配互补认知视角（默认 true）",
                },
                "use_local_subscriptions": {
                    "type": "boolean",
                    "description": "可选显式开关：若设为 true 则强制优先使用本机订阅三联席；省略则智能混编所有已激活渠道",
                },
                "enable_tools": {
                    "type": "boolean",
                    "description": "是否允许参会 AI 在讨论期间调用内置核验工具与已连接的外部 MCP 工具",
                },
                "allowed_tools": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选工具白名单，仅在 enable_tools=true 时生效",
                },
                "output_format": {
                    "type": "string",
                    "enum": ["markdown", "json"],
                    "default": "markdown",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "agora_followup",
        "description": "基于某次已有决策会话（session_id），注入新的约束条件或反例，发起增量再博弈并更新最优建议。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "前序决策会话 ID（例如 dec_...）"},
                "constraint": {"type": "string", "description": "新增约束条件、前提变化或追问挑战"},
                "mode": {
                    "type": "string",
                    "enum": ["fast_council", "deep_debate", "red_blue"],
                    "default": "fast_council",
                },
                "rebuttal_rounds": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                "enable_tools": {"type": "boolean"},
            },
            "required": ["session_id", "constraint"],
        },
    },
    {
        "name": "agora_status",
        "description": "检测枢机当前运行状态：本机 ChatGPT/Claude/Antigravity 订阅 CLI、已配置 API 服务商、已激活模型与可用外部工具。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "agora_list_tools",
        "description": "列出当前可供议事厅内参会 AI 调用的全部工具（内置查证工具、自定义 HTTP 工具、外部已接入 MCP 工具）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "agora_list_sessions",
        "description": "列出本地历史多模型决策档案、共识度与 Token 消耗摘要。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15}},
        },
    },
    {
        "name": "agora_get_dossier",
        "description": "获取某次历史决策会话的完整 Markdown 决策白皮书或结构化 JSON 审计包。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown", "json"], "default": "markdown"},
            },
            "required": ["session_id"],
        },
    },
]

MCP_PROMPTS: List[Dict[str, Any]] = [
    {
        "name": "consult_council",
        "description": "引导当前 AI 整理决策背景与约束后，调用 agora_consult 获取多模型交叉评估与共识结论。",
        "arguments": [
            {"name": "topic", "description": "需要评估的决策问题或方案", "required": True},
            {"name": "constraints", "description": "预算、周期、技术或现实约束", "required": False},
        ],
    },
    {
        "name": "red_blue_stress_test",
        "description": "调用 agora_deliberate (mode=red_blue) 对一项重要计划或技术架构做极限红蓝对抗压力测试。",
        "arguments": [
            {"name": "proposal", "description": "拟推进的方案或架构设计", "required": True},
        ],
    },
]


# ---------------------------------------------------------------------------
# Smart Seat Resolution & Structured Verdict Builder for External Callers
# ---------------------------------------------------------------------------

def _is_provider_live_ready(pid: str, raw_settings: Dict[str, Any], bridge_hub: Any = None) -> bool:
    if pid == "manual_relay":
        return False
    if pid in SUBSCRIPTION_SPECS:
        cli_paths = raw_settings.get("cli_paths") or {}
        if find_cli_binary(SUBSCRIPTION_SPECS[pid]["candidates"], cli_paths.get(pid, "")):
            return True
        return bool(bridge_hub and bridge_hub.has_capability(pid))
    if pid == "ollama":
        return bool(raw_settings.get("ollama_enabled"))
    if pid == "custom":
        return bool(raw_settings.get("custom_base_url"))
    return bool((raw_settings.get("keys") or {}).get(pid))


def resolve_external_seats(
    *,
    storage: AgoraStorage,
    models: Optional[List[str]] = None,
    explicit_seats: Optional[List[SeatConfig]] = None,
    use_local_subscriptions: Optional[bool] = None,
    bridge_hub: Any = None,
) -> Optional[List[SeatConfig]]:
    """Resolve optimal heterogeneous council seats for an external AI caller.

    Fixes the limitation of blindly hardcoding SUBSCRIPTION_TRIO_SEATS:
    1. Explicit `seats` -> use directly.
    2. Compact `models` list (`['provider:model', ...]`) -> build seats directly.
    3. Explicit `use_local_subscriptions=True` -> prioritize ready local CLIs (fallback to SUBSCRIPTION_TRIO_SEATS).
    4. Smart default -> collect user's actual ready & activated models across diverse providers (max 4 seats).
    """
    if explicit_seats and len(explicit_seats) >= 2:
        return explicit_seats

    raw = storage.get_settings_raw()
    model_labels: Dict[str, str] = raw.get("model_labels") or {}

    if models:
        built: List[SeatConfig] = []
        for idx, spec_str in enumerate(models[:6]):
            txt = str(spec_str or "").strip()
            if not txt:
                continue
            if ":" in txt:
                pid, mid = txt.split(":", 1)
                pid = pid.strip()
                mid = mid.strip() or "default"
            else:
                # Infer provider from configured providers or default to openrouter/openai
                mid = txt
                pid = "openrouter" if "/" in mid else "openai"
                for cand_pid, mlist in (raw.get("enabled_models") or {}).items():
                    if mid in (mlist or []):
                        pid = cand_pid
                        break
            disp = model_labels.get(mid) or (PROVIDER_CATALOG.get(pid, {}).get("name", pid).split("(")[0].strip() if mid == "default" else mid)
            built.append(
                SeatConfig(
                    seat_id=f"seat_{idx + 1}",
                    display_name=disp[:40],
                    provider=pid,
                    model=mid,
                    stance_id="auto",
                )
            )
        if len(built) >= 2:
            return built

    if use_local_subscriptions is True:
        return SUBSCRIPTION_TRIO_SEATS

    if raw.get("force_demo_mode"):
        return None

    # Smart auto-roster from user's actually configured & activated channels
    enabled_map: Dict[str, List[str]] = raw.get("enabled_models") or {}
    candidate_pools: List[Tuple[str, List[str]]] = []

    for pid in PROVIDER_CATALOG.keys():
        if not _is_provider_live_ready(pid, raw, bridge_hub=bridge_hub):
            continue
        act = [m for m in (enabled_map.get(pid) or []) if m]
        if act:
            candidate_pools.append((pid, act))
        elif pid in SUBSCRIPTION_SPECS:
            candidate_pools.append((pid, ["default"]))
        elif pid == "custom" and raw.get("custom_model_hint"):
            candidate_pools.append((pid, [raw["custom_model_hint"]]))
        else:
            rec = PROVIDER_CATALOG[pid].get("recommended_models") or []
            if rec:
                candidate_pools.append((pid, [rec[0]]))

    if not candidate_pools:
        return None

    picked: List[Tuple[str, str]] = []
    # Round-robin across distinct providers first for maximum cognitive diversity
    round_idx = 0
    while len(picked) < 4 and round_idx < 4:
        added_this_round = False
        for pid, mlist in candidate_pools:
            if round_idx < len(mlist):
                picked.append((pid, mlist[round_idx]))
                added_this_round = True
                if len(picked) >= 4:
                    break
        if not added_this_round:
            break
        round_idx += 1

    # If only 1 live model exists, spawn 2 diverse-lens seats on it so blind review works
    if len(picked) == 1:
        picked.append(picked[0])

    seats_out: List[SeatConfig] = []
    for idx, (pid, mid) in enumerate(picked):
        p_short = PROVIDER_CATALOG.get(pid, {}).get("name", pid).split("(")[0].strip()
        disp = model_labels.get(mid) or (p_short if mid == "default" else f"{mid}")
        if len(picked) == 2 and picked[0] == picked[1]:
            disp = f"{disp} · 视角 {idx + 1}"
        seats_out.append(
            SeatConfig(
                seat_id=f"seat_{idx + 1}",
                display_name=disp[:44],
                provider=pid,
                model=mid,
                stance_id="auto",
            )
        )
    return seats_out


def build_structured_verdict(session: Dict[str, Any], include_full_markdown: bool = False) -> Dict[str, Any]:
    """Build a crisp, agent-friendly structured JSON result from a completed Agora session."""
    sb = session.get("final_scoreboard") or session.get("initial_scoreboard") or {}
    leaderboard = sb.get("leaderboard") or []
    winner = leaderboard[0] if leaderboard else None
    syn = session.get("synthesis") or {}
    proposals_brief = [
        {
            "seat_id": p.get("seat_id"),
            "display_name": p.get("display_name"),
            "provider": p.get("provider"),
            "model": p.get("model"),
            "stance_name": p.get("stance_name"),
            "alias": p.get("alias"),
            "failed": bool(p.get("failed")),
            "excerpt": str(p.get("content") or "")[:450],
            "tool_calls_count": len(p.get("tool_calls") or []),
        }
        for p in (session.get("proposals") or [])
    ]
    tool_evidence = [
        {
            "phase": tc.get("phase"),
            "seat_name": tc.get("seat_name"),
            "tool_name": tc.get("tool_name"),
            "arguments": tc.get("arguments") or {},
            "ok": bool(tc.get("ok")),
            "output": str(tc.get("output") or "")[:500],
            "latency_ms": int(tc.get("latency_ms") or 0),
        }
        for tc in (session.get("tool_calls") or [])
    ]
    out: Dict[str, Any] = {
        "session_id": session.get("session_id"),
        "status": session.get("status"),
        "mode": session.get("mode"),
        "live_mode": bool(session.get("live_mode")),
        "question": session.get("question"),
        "consensus_index": int(sb.get("consensus_index") or 0),
        "consensus_label": sb.get("consensus_label") or "",
        "kendalls_w": float(sb.get("kendalls_w") or 0.0),
        "winner": (
            {
                "alias": winner.get("alias"),
                "display_name": winner.get("display_name"),
                "model": winner.get("model"),
                "stance_name": winner.get("stance_name"),
                "composite_score": winner.get("composite_score"),
                "borda_points": winner.get("borda_points"),
            }
            if winner
            else None
        ),
        "rankings": [
            {
                "rank": idx + 1,
                "alias": row.get("alias"),
                "display_name": row.get("display_name"),
                "model": row.get("model"),
                "composite_score": row.get("composite_score"),
                "borda_points": row.get("borda_points"),
            }
            for idx, row in enumerate(leaderboard)
        ],
        "verdict_markdown": syn.get("content") or "",
        "arbiter": {
            "name": syn.get("arbiter_name"),
            "provider": syn.get("provider"),
            "model": syn.get("model"),
        },
        "proposals": proposals_brief,
        "tool_evidence": tool_evidence,
        "metrics": session.get("metrics") or {},
        "dossier_md_url": f"/api/sessions/{session.get('session_id')}/export.md",
    }
    if include_full_markdown:
        out["full_markdown"] = export_session_markdown(session)
    return out


def format_concise_consult_markdown(session: Dict[str, Any]) -> str:
    """Compact high-signal decision brief tailored for an external AI reading tool output."""
    sb = session.get("final_scoreboard") or session.get("initial_scoreboard") or {}
    syn = (session.get("synthesis") or {}).get("content") or ""
    seats_str = " / ".join(
        f"{p.get('display_name')}({p.get('stance_name')})"
        for p in (session.get("proposals") or [])
        if not p.get("failed")
    )
    lines = [
        f"## 枢机多 AI 协同结论（会话 `{session.get('session_id')}`）",
        f"- **参会阵容**：{seats_str or '暂无'}",
        f"- **共识一致度**：**{sb.get('consensus_index', 0)}%**（{sb.get('consensus_label', '')} · Kendall's W = `{sb.get('kendalls_w', 0)}`）",
        f"- **运行模式**：{'真实模型联席' if session.get('live_mode') else '离线推演沙盒'}",
    ]
    tool_calls = session.get("tool_calls") or []
    if tool_calls:
        ok_cnt = sum(1 for tc in tool_calls if tc.get("ok"))
        lines.append(f"- **工具核验**：共执行 `{len(tool_calls)}` 次查证（成功 `{ok_cnt}` 次）")
    lines.extend(["", syn.strip()])
    if tool_calls:
        lines.extend(["", "### 附：讨论期间核验的客观证据"])
        for tc in tool_calls[:8]:
            out_short = str(tc.get("output") or "").strip().replace("\n", " ")[:220]
            lines.append(f"- `{tc.get('tool_name')}` ({tc.get('seat_name')}): {out_short}")
    return "\n".join(lines).strip()


def _check_recursion_guard(incoming_http_depth: int = 0) -> None:
    eff_depth = max(current_call_depth(), max(0, int(incoming_http_depth or 0)))
    limit = max_recursion_depth()
    if eff_depth >= limit:
        raise RuntimeError(
            f"检测到递归调用环路（当前嵌套深度 {eff_depth} >= 上限 {limit}）："
            "枢机内部参会 AI 不允许再次反向调用枢机自身，以避免无限循环。"
        )


async def execute_external_deliberation(
    *,
    storage: AgoraStorage,
    question: str,
    context: str = "",
    mode: str = "fast_council",
    rebuttal_rounds: int = 1,
    models: Optional[List[str]] = None,
    explicit_seats: Optional[List[SeatConfig]] = None,
    use_local_subscriptions: Optional[bool] = None,
    auto_assign_roles: bool = True,
    enable_tools: Optional[bool] = None,
    allowed_tools: Optional[List[str]] = None,
    max_tool_steps: Optional[int] = None,
    parent_session_id: Optional[str] = None,
    bridge_hub: Any = None,
    incoming_http_depth: int = 0,
) -> Dict[str, Any]:
    """Run a complete deliberation synchronously and return the stored session payload."""
    _check_recursion_guard(incoming_http_depth=incoming_http_depth)

    raw = storage.get_settings_raw()
    tools_cfg = raw.get("tools_config") or {}
    eff_enable_tools = (
        bool(enable_tools)
        if enable_tools is not None
        else bool(tools_cfg.get("enabled", True) and tools_cfg.get("default_on_compose", True))
    )

    prior = storage.get_session(parent_session_id) if parent_session_id else None
    seats = resolve_external_seats(
        storage=storage,
        models=models,
        explicit_seats=explicit_seats,
        use_local_subscriptions=use_local_subscriptions,
        bridge_hub=bridge_hub,
    )
    if prior and not seats and prior.get("seats"):
        seats = [SeatConfig(**s) for s in prior["seats"] if isinstance(s, dict)]

    req = DeliberationRequest(
        question=question,
        context=context or (prior.get("context", "") if prior else ""),
        mode=DeliberationMode(mode or "fast_council"),
        rebuttal_rounds=max(1, min(3, int(rebuttal_rounds or 1))),
        auto_assign_roles=bool(auto_assign_roles),
        seats=seats,
        parent_session_id=parent_session_id,
        enable_tools=eff_enable_tools,
        allowed_tools=allowed_tools,
        max_tool_steps=max_tool_steps,
    )

    sid = ""
    async for ev in run_deliberation_stream(req, storage, prior_session=prior, bridge_hub=bridge_hub):
        if ev.get("type") == "session_init":
            sid = ev["session_id"]

    sess = storage.get_session(sid)
    if not sess:
        raise RuntimeError("未能生成决策会话结果")
    return sess


# ---------------------------------------------------------------------------
# Integration Schemas (OpenAI / Anthropic / MCP Configs / Agent Skill)
# ---------------------------------------------------------------------------

def build_skill_markdown(server_url: str = "http://127.0.0.1:8000") -> str:
    base = server_url.rstrip("/")
    return f"""---
name: agora-council
description: 当面临高权重决策、技术架构选型、复杂方案评审或不确定判断时，调用「枢机 · Agora Council」召集多位主流 AI 开展匿名盲评、对抗辩论与共识裁决，为当前 AI 提供多视角客观意见支持。
---

# 枢机 · Agora Council（多 AI 协同决策外脑）

当用户提出重要取舍、架构方案对比、投资/职业权衡，或者你自己对关键结论不够有把握、想听听不同模型（GPT / Claude / Gemini / DeepSeek 等）的独立批判与盲评时，调用本工具。

## 何时调用
- **快速征求多模型第二意见（推荐默认）**：调用 `agora_consult`（或 `POST {base}/api/v1/consult`），3 阶段匿名盲评 + 综合结论。
- **重大决策深度辩论**：调用 `agora_deliberate`（`mode: "deep_debate"`），5 阶段多轮反驳演进 + Borda 投票。
- **方案极限压测（找漏洞/防踩坑）**：调用 `agora_deliberate`（`mode: "red_blue"`），红蓝军对抗审计。
- **追问新约束**：基于前序 `session_id` 调用 `agora_followup`。

## 传参最佳实践
1. `question`：一句话说清核心取舍或需要评估的方案。
2. `context`：把已知的客观背景、数字预算、时间周期、现有代码/架构约束整理清楚传进去，避免参会 AI 泛泛而谈。
3. `enable_tools`：若问题依赖最新事实、网页数据或财务/容量计算，设为 `true`，让参会 AI 自主调用搜索与计算工具核验。
4. 拿到返回结果后，向用户提炼：**最终共识建议 + 共识一致度 + 核心分歧点/少数派警告**，并在需要时引用 `session_id` 供用户在枢机界面追溯全文。

## 快速 HTTP 调用示例（未挂载 MCP 时可用）
```bash
curl -sS -X POST "{base}/api/v1/consult" \\
  -H "Content-Type: application/json" \\
  -d '{{"question":"重构单体为微服务还是模块化单体？","context":"6人研发团队，QPS 300，交付周期 2 个月","enable_tools":true}}'
```
"""


def build_integration_schemas(
    *,
    server_url: str = "http://127.0.0.1:8000",
    command: str = "uv",
    args: Optional[List[str]] = None,
    has_token: bool = False,
) -> Dict[str, Any]:
    base = server_url.rstrip("/")
    mcp_http_url = f"{base}/mcp"
    cmd_args = args if args is not None else ["run", "agora-mcp"]
    auth_headers = {"Authorization": "Bearer <你的AGORA_API_TOKEN>"} if has_token else {}

    openai_tools = [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["inputSchema"],
            },
        }
        for t in MCP_TOOLS
        if t["name"] in ("agora_consult", "agora_deliberate", "agora_followup", "agora_status")
    ]
    anthropic_tools = [
        {
            "name": t["name"],
            "description": t["description"],
            "input_schema": t["inputSchema"],
        }
        for t in MCP_TOOLS
        if t["name"] in ("agora_consult", "agora_deliberate", "agora_followup", "agora_status")
    ]

    stdio_entry: Dict[str, Any] = {"command": command, "args": cmd_args}
    http_entry: Dict[str, Any] = {"url": mcp_http_url}
    if auth_headers:
        http_entry["headers"] = auth_headers

    codex_args_toml = ", ".join(json.dumps(a) for a in cmd_args)
    codex_toml = (
        f"[mcp_servers.agora_council]\n"
        f"command = {json.dumps(command)}\n"
        f"args = [{codex_args_toml}]\n"
        f"\n# 或直连正在运行的枢机桌面端 HTTP MCP：\n"
        f"# [mcp_servers.agora_council_http]\n"
        f"# url = {json.dumps(mcp_http_url)}\n"
    )
    claude_cli_stdio = f"claude mcp add agora-council -- {command} {' '.join(cmd_args)}"
    claude_cli_http = f"claude mcp add --transport http agora-council {mcp_http_url}"
    if has_token:
        claude_cli_http += ' --header "Authorization: Bearer <你的TOKEN>"'

    return {
        "version": __version__,
        "endpoints": {
            "mcp_http": mcp_http_url,
            "consult": f"{base}/api/v1/consult",
            "deliberate": f"{base}/api/v1/deliberate",
            "schema": f"{base}/api/v1/tools/schema",
            "skill_md": f"{base}/api/v1/integrations/skill.md",
        },
        "mcp_tools": MCP_TOOLS,
        "openai_tools": openai_tools,
        "anthropic_tools": anthropic_tools,
        "mcp_configs": {
            "antigravity_and_claude": {"mcpServers": {"agora-council": stdio_entry}},
            "http_mcp_json": {"mcpServers": {"agora-council": http_entry}},
            "cursor_mcp_json": {"mcpServers": {"agora-council": http_entry}},
            "codex_toml": codex_toml,
            "claude_cli_stdio": claude_cli_stdio,
            "claude_cli_http": claude_cli_http,
            "antigravity_config_path": "~/.gemini/config/mcp_config.json",
            "claude_desktop_config_path": "~/Library/Application Support/Claude/claude_desktop_config.json",
            "cursor_config_path": "~/.cursor/mcp.json",
            "codex_config_path": "~/.codex/config.toml",
        },
        "skill_markdown": build_skill_markdown(base),
    }


# ---------------------------------------------------------------------------
# Shared MCP JSON-RPC 2.0 Dispatcher (stdio & Streamable HTTP)
# ---------------------------------------------------------------------------

async def _handle_tool_call(
    name: str,
    args: Dict[str, Any],
    storage: AgoraStorage,
    bridge_hub: Any = None,
    incoming_http_depth: int = 0,
) -> str:
    if name == "agora_status":
        raw = storage.get_settings_raw()
        clis = await detect_local_subscription_clis(raw.get("cli_paths"))
        pub = storage.get_public_settings(bridge_hub=bridge_hub)
        reg = ToolRegistry(raw.get("tools_config") or {}, storage=storage)
        await reg.load_mcp_tools()
        return json.dumps(
            {
                "version": __version__,
                "effective_live_mode": pub["effective_live_mode"],
                "local_subscriptions": clis,
                "configured_providers": [
                    k for k, v in (pub.get("providers") or {}).items() if v.get("configured") and k != "manual_relay"
                ],
                "enabled_models": raw.get("enabled_models") or {},
                "available_council_tools": [t["name"] for t in reg.list_tools()],
                "recursion_depth": max(current_call_depth(), incoming_http_depth),
            },
            ensure_ascii=False,
            indent=2,
        )

    if name == "agora_list_tools":
        raw = storage.get_settings_raw()
        reg = ToolRegistry(raw.get("tools_config") or {}, storage=storage)
        await reg.load_mcp_tools()
        return json.dumps(
            {
                "tools_enabled_globally": bool((raw.get("tools_config") or {}).get("enabled", True)),
                "count": len(reg.list_tools()),
                "tools": reg.list_tools(),
            },
            ensure_ascii=False,
            indent=2,
        )

    if name == "agora_consult":
        sess = await execute_external_deliberation(
            storage=storage,
            question=str(args["question"]),
            context=str(args.get("context", "")),
            mode="fast_council",
            rebuttal_rounds=1,
            models=args.get("models") if isinstance(args.get("models"), list) else None,
            auto_assign_roles=True,
            enable_tools=args.get("enable_tools") if "enable_tools" in args else None,
            bridge_hub=bridge_hub,
            incoming_http_depth=incoming_http_depth,
        )
        fmt = str(args.get("output_format") or "summary").lower()
        if fmt == "json":
            return json.dumps(build_structured_verdict(sess), ensure_ascii=False, indent=2)
        if fmt == "full_markdown":
            return export_session_markdown(sess)
        return format_concise_consult_markdown(sess)

    if name == "agora_deliberate":
        use_subs = args.get("use_local_subscriptions") if "use_local_subscriptions" in args else None
        sess = await execute_external_deliberation(
            storage=storage,
            question=str(args["question"]),
            context=str(args.get("context", "")),
            mode=str(args.get("mode", "deep_debate")),
            rebuttal_rounds=int(args.get("rebuttal_rounds", 1)),
            models=args.get("models") if isinstance(args.get("models"), list) else None,
            use_local_subscriptions=bool(use_subs) if use_subs is not None else None,
            auto_assign_roles=bool(args.get("auto_assign_roles", True)),
            enable_tools=args.get("enable_tools") if "enable_tools" in args else None,
            allowed_tools=args.get("allowed_tools") if isinstance(args.get("allowed_tools"), list) else None,
            bridge_hub=bridge_hub,
            incoming_http_depth=incoming_http_depth,
        )
        if str(args.get("output_format") or "markdown").lower() == "json":
            return json.dumps(build_structured_verdict(sess, include_full_markdown=True), ensure_ascii=False, indent=2)
        return export_session_markdown(sess)

    if name == "agora_followup":
        sid = str(args["session_id"]).strip()
        prior = storage.get_session(sid)
        if not prior:
            raise ValueError(f"未找到原决策会话: {sid}")
        sess = await execute_external_deliberation(
            storage=storage,
            question=f"【基于前序决策追加约束】{args['constraint']}",
            context=prior.get("context", ""),
            mode=str(args.get("mode", "fast_council")),
            rebuttal_rounds=int(args.get("rebuttal_rounds", 1)),
            parent_session_id=sid,
            enable_tools=args.get("enable_tools") if "enable_tools" in args else None,
            bridge_hub=bridge_hub,
            incoming_http_depth=incoming_http_depth,
        )
        return format_concise_consult_markdown(sess)

    if name == "agora_list_sessions":
        rows = storage.list_sessions(limit=max(1, min(50, int(args.get("limit", 15) or 15))))
        return json.dumps(rows, ensure_ascii=False, indent=2)

    if name == "agora_get_dossier":
        sess = storage.get_session(str(args["session_id"]))
        if not sess:
            return f"未找到会话: {args['session_id']}"
        if str(args.get("format") or "markdown").lower() == "json":
            return json.dumps(build_structured_verdict(sess, include_full_markdown=True), ensure_ascii=False, indent=2)
        return export_session_markdown(sess)

    raise ValueError(f"Unknown MCP tool: {name}")


async def handle_mcp_jsonrpc(
    msg: Dict[str, Any],
    storage: AgoraStorage,
    bridge_hub: Any = None,
    incoming_http_depth: int = 0,
) -> Optional[Dict[str, Any]]:
    """Process a single MCP JSON-RPC 2.0 request. Returns None for notifications (no id)."""
    req_id = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") or {}

    if req_id is None:
        return None

    try:
        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "2024-11-05")
            negotiated = client_proto if client_proto in MCP_PROTOCOL_VERSIONS else "2024-11-05"
            result: Dict[str, Any] = {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "prompts": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": "agora-council", "version": __version__},
                "instructions": (
                    "枢机 · Agora Council 是多 AI 协同思辨与决策工具。"
                    "当需要听取多个不同 AI 模型的交叉评审、对抗辩论或第二意见时，可调用 agora_consult（快速）或 agora_deliberate（深度/红蓝对抗）。"
                ),
            }
        elif method == "tools/list":
            result = {"tools": MCP_TOOLS}
        elif method == "tools/call":
            t_name = str(params.get("name") or "")
            t_args = params.get("arguments") or {}
            text_out = await _handle_tool_call(
                t_name,
                t_args,
                storage,
                bridge_hub=bridge_hub,
                incoming_http_depth=incoming_http_depth,
            )
            result = {"content": [{"type": "text", "text": text_out}], "isError": False}
        elif method == "prompts/list":
            result = {"prompts": MCP_PROMPTS}
        elif method == "prompts/get":
            p_name = str(params.get("name") or "")
            p_args = params.get("arguments") or {}
            if p_name == "consult_council":
                topic = p_args.get("topic", "待决策问题")
                constraints = p_args.get("constraints", "")
                prompt_text = (
                    f"请调用 `agora_consult` 工具，就以下问题召集多模型进行匿名盲评与综合研判：\n"
                    f"- 问题：{topic}\n"
                    + (f"- 已知约束：{constraints}\n" if constraints else "")
                    + "拿到多模型共识结论与主要分歧后，结合你的理解给我清晰建议。"
                )
            elif p_name == "red_blue_stress_test":
                proposal = p_args.get("proposal", "待压测方案")
                prompt_text = (
                    f"请调用 `agora_deliberate`（`mode: 'red_blue'`）对以下方案做红蓝对抗极限压测：\n{proposal}\n"
                    "重点总结最致命的风险漏洞与结论反转条件。"
                )
            else:
                raise KeyError(f"Prompt not found: {p_name}")
            result = {
                "description": f"Agora prompt: {p_name}",
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            }
        elif method == "resources/list":
            resources: List[Dict[str, Any]] = [
                {
                    "uri": "agora://status",
                    "name": "Agora Council Live Status",
                    "description": "当前已配置的模型渠道、订阅 CLI 与可用工具状态",
                    "mimeType": "application/json",
                }
            ]
            for r in storage.list_sessions(limit=10):
                resources.append(
                    {
                        "uri": f"agora://sessions/{r['session_id']}",
                        "name": f"决策档案：{r.get('title', r['session_id'])}",
                        "description": f"共识度 {r.get('consensus_index', 0)}% · {r.get('created_at', '')[:10]}",
                        "mimeType": "text/markdown",
                    }
                )
            result = {"resources": resources}
        elif method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri == "agora://status":
                status_txt = await _handle_tool_call("agora_status", {}, storage, bridge_hub=bridge_hub)
                result = {"contents": [{"uri": uri, "mimeType": "application/json", "text": status_txt}]}
            elif uri.startswith("agora://sessions/"):
                sid = uri[len("agora://sessions/") :].strip()
                sess = storage.get_session(sid)
                if not sess:
                    raise KeyError(f"Session not found: {sid}")
                result = {
                    "contents": [{"uri": uri, "mimeType": "text/markdown", "text": export_session_markdown(sess)}]
                }
            else:
                raise KeyError(f"Resource not found: {uri}")
        elif method == "ping":
            result = {}
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": str(exc)},
        }


async def _run_stdio_loop() -> None:
    storage = AgoraStorage()
    loop = asyncio.get_running_loop()

    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue

        if not isinstance(msg, dict):
            continue
        resp = await handle_mcp_jsonrpc(msg, storage)
        if resp is None:
            continue
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main() -> None:
    asyncio.run(_run_stdio_loop())


if __name__ == "__main__":
    main()
