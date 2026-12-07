"""Official Model Context Protocol (MCP) stdio JSON-RPC 2.0 server for Agora Council.

Allows Google Antigravity IDE (`~/.gemini/config/mcp_config.json`), Claude Desktop / Claude Code,
and OpenAI Codex CLI to summon Agora Council multi-model deliberations natively using local subscriptions & APIs.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, List

from . import __version__
from .engine import run_deliberation_stream
from .local_cli import detect_local_subscription_clis
from .models import DeliberationMode, DeliberationRequest
from .storage import AgoraStorage, export_session_markdown

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "agora_status",
        "description": "检测本机 ChatGPT(codex) / Claude(claude) / Antigravity(agy/gemini) 订阅 CLI 状态与已配置的 API 模型源。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "agora_deliberate",
        "description": "召集多个主流 AI（支持混编本机 ChatGPT/Claude/Antigravity 订阅与 API）开展独立盲评、交叉质询、多轮辩论与 Borda 投票，返回《共同最优决策白皮书》。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "需要权衡的重大决策或判断问题"},
                "context": {"type": "string", "description": "可选背景与约束条件"},
                "mode": {
                    "type": "string",
                    "enum": ["deep_debate", "fast_council", "red_blue"],
                    "default": "deep_debate",
                },
                "rebuttal_rounds": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "use_local_subscriptions": {
                    "type": "boolean",
                    "description": "若为 true，优先编排本机已安装的 ChatGPT(codex) + Claude(claude) + Antigravity(agy) 订阅席位出战",
                    "default": True,
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "agora_list_sessions",
        "description": "列出本地历史多模型决策档案与共识度。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 15}},
        },
    },
    {
        "name": "agora_get_dossier",
        "description": "获取某次历史决策会话的完整 Markdown 决策白皮书。",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
    },
]


async def _handle_tool_call(name: str, args: Dict[str, Any], storage: AgoraStorage) -> str:
    if name == "agora_status":
        raw = storage.get_settings_raw()
        clis = await detect_local_subscription_clis(raw.get("cli_paths"))
        pub = storage.get_public_settings()
        return json.dumps(
            {
                "version": __version__,
                "local_subscriptions": clis,
                "effective_live_mode": pub["effective_live_mode"],
                "configured_providers": [
                    k for k, v in (pub.get("providers") or {}).items() if v.get("configured")
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    if name == "agora_deliberate":
        from .presets import SUBSCRIPTION_TRIO_SEATS

        use_subs = args.get("use_local_subscriptions", True)
        req = DeliberationRequest(
            question=str(args["question"]),
            context=str(args.get("context", "")),
            mode=DeliberationMode(args.get("mode", "deep_debate")),
            rebuttal_rounds=int(args.get("rebuttal_rounds", 2)),
            seats=SUBSCRIPTION_TRIO_SEATS if use_subs else None,
        )
        sid = ""
        async for ev in run_deliberation_stream(req, storage):
            if ev.get("type") == "session_init":
                sid = ev["session_id"]
        sess = storage.get_session(sid)
        return export_session_markdown(sess) if sess else "未能生成决策结果"

    if name == "agora_list_sessions":
        rows = storage.list_sessions(limit=int(args.get("limit", 15)))
        return json.dumps(rows, ensure_ascii=False, indent=2)

    if name == "agora_get_dossier":
        sess = storage.get_session(str(args["session_id"]))
        if not sess:
            return f"未找到会话: {args['session_id']}"
        return export_session_markdown(sess)

    raise ValueError(f"Unknown MCP tool: {name}")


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

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        # Notifications have no id
        if req_id is None:
            continue

        try:
            if method == "initialize":
                result: Dict[str, Any] = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agora-council", "version": __version__},
                }
            elif method == "tools/list":
                result = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                t_name = params.get("name", "")
                t_args = params.get("arguments") or {}
                text_out = await _handle_tool_call(t_name, t_args, storage)
                result = {"content": [{"type": "text", "text": text_out}]}
            elif method == "ping":
                result = {}
            else:
                raise KeyError(f"Method not found: {method}")

            resp = {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": str(exc)},
            }

        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main() -> None:
    asyncio.run(_run_stdio_loop())


if __name__ == "__main__":
    main()
