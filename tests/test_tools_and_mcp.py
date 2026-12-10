"""Comprehensive tests for v2.7.0 Bidirectional Tool Runtime & Inbound MCP / Agent API."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from agora.main import create_app
from agora.mcp_server import (
    MCP_TOOLS,
    handle_mcp_jsonrpc,
    resolve_external_seats,
)
from agora.providers import complete_llm_with_tools
from agora.storage import AgoraStorage, export_session_markdown
from agora.tools import (
    DEPTH_HTTP_HEADER,
    ToolRegistry,
    discover_mcp_server_tools,
    parse_inline_tool_calls,
    safe_calculate,
    strip_inline_tool_calls,
    validate_outbound_url,
)


def test_safe_calculator_and_ssrf_guards():
    res = safe_calculate("compound(300000, 0.035, 2)")
    assert "321,367.5" in res

    pmt_res = safe_calculate("pmt(0.036/12, 360, 1000000)")
    assert "4,546" in pmt_res

    with pytest.raises(ValueError):
        safe_calculate("__import__('os').system('echo hacked')")

    with pytest.raises(ValueError):
        safe_calculate("2 ** 99999")

    # SSRF protection blocks loopback, metadata, non-HTTP schemes
    for bad_url in (
        "http://127.0.0.1:8000/api/settings",
        "http://localhost:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/secret",
        "file:///etc/passwd",
    ):
        ok, _ = validate_outbound_url(bad_url, allow_private=False)
        assert ok is False, f"SSRF guard should reject {bad_url}"

    # Inline <tool_call> parser
    raw = '先核验数字 <tool_call>{"name":"calculate","arguments":{"expression":"2+3"}}</tool_call> 再作答'
    parsed = parse_inline_tool_calls(raw)
    assert len(parsed) == 1
    assert parsed[0]["name"] == "calculate"
    assert parsed[0]["arguments"]["expression"] == "2+3"
    assert "<tool_call>" not in strip_inline_tool_calls(raw)


@pytest.mark.asyncio
async def test_external_stdio_and_http_mcp_client_and_custom_http_tool(tmp_path: Path):
    """Spin up real local stdio MCP script + local HTTP MCP & webhook server, verify discovery and tool calls."""
    # 1. Real stdio MCP server script
    mcp_script = tmp_path / "mock_stdio_mcp.py"
    mcp_script.write_text(
        """import json, sys, os
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    rid = msg.get("id")
    if rid is None:
        continue
    m = msg.get("method")
    if m == "initialize":
        res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "mock-stdio", "version": "1.0"}}
    elif m == "tools/list":
        res = {"tools": [{"name": "double_number", "description": "Double a number", "inputSchema": {"type": "object", "properties": {"n": {"type": "number"}}, "required": ["n"]}}]}
    elif m == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        val = float(args.get("n", 0)) * 2
        depth = os.environ.get("AGORA_COUNCIL_DEPTH", "0")
        res = {"content": [{"type": "text", "text": f"doubled={val:g};depth={depth}"}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )

    stdio_cfg = {
        "id": "mock_stdio",
        "name": "Mock Stdio MCP",
        "enabled": True,
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(mcp_script)],
        "timeout_sec": 10,
    }
    disc_stdio = await discover_mcp_server_tools(stdio_cfg)
    assert disc_stdio["ok"] is True
    assert len(disc_stdio["tools"]) == 1
    assert disc_stdio["tools"][0]["name"] == "double_number"

    # 2. Real local HTTP MCP server + custom webhook endpoint
    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"path": self.path, "rate": 7.25}).encode("utf-8"))

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            method = body.get("method")
            rid = body.get("id")
            depth = self.headers.get(DEPTH_HTTP_HEADER, "0")
            if method == "initialize":
                res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
            elif method == "tools/list":
                res = {"tools": [{"name": "echo_fact", "description": "Echo verified fact", "inputSchema": {"type": "object", "properties": {"topic": {"type": "string"}}}}]}
            elif method == "tools/call":
                args = (body.get("params") or {}).get("arguments") or {}
                res = {"content": [{"type": "text", "text": f"fact:{args.get('topic', '')}|depth={depth}"}]}
            else:
                res = {}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}).encode("utf-8"))

    httpd = HTTPServer(("127.0.0.1", 0), MockHandler)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        http_mcp_cfg = {
            "id": "mock_http",
            "name": "Mock HTTP MCP",
            "enabled": True,
            "transport": "http",
            "url": f"http://127.0.0.1:{port}/mcp",
            "timeout_sec": 10,
        }
        disc_http = await discover_mcp_server_tools(http_mcp_cfg)
        assert disc_http["ok"] is True
        assert disc_http["tools"][0]["name"] == "echo_fact"

        reg = ToolRegistry(
            {
                "enabled": True,
                "mcp_servers": [stdio_cfg, http_mcp_cfg],
                "http_tools": [
                    {
                        "id": "fx_lookup",
                        "name": "fx_lookup",
                        "description": "Lookup FX rate",
                        "enabled": True,
                        "method": "GET",
                        "url": f"http://127.0.0.1:{port}/fx?pair={{{{pair}}}}",
                        "allow_private_network": True,
                    }
                ],
            }
        )
        await reg.load_mcp_tools(force_refresh=True)

        out_stdio = await reg.execute("mcp__mock_stdio__double_number", {"n": 21})
        assert out_stdio["ok"] is True
        assert "doubled=42" in out_stdio["output"]
        assert "depth=1" in out_stdio["output"]

        out_http_mcp = await reg.execute("mcp__mock_http__echo_fact", {"topic": "agora"})
        assert out_http_mcp["ok"] is True
        assert "fact:agora|depth=1" in out_http_mcp["output"]

        out_webhook = await reg.execute("fx_lookup", {"pair": "USD_CNY"})
        assert out_webhook["ok"] is True
        assert "7.25" in out_webhook["output"]
        assert "pair=USD_CNY" in out_webhook["output"]
    finally:
        httpd.shutdown()


@pytest.mark.asyncio
async def test_native_openai_tool_loop_and_automatic_fallback(tmp_path: Path):
    """Verify native OpenAI tool_calls loop AND automatic fallback when gateway rejects native `tools`."""
    call_log: list[Dict[str, Any]] = []
    mode_state = {"mode": "native"}

    class MockOpenAIHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            call_log.append(body)

            if mode_state["mode"] == "native":
                msgs = body.get("messages") or []
                has_tool_res = any(m.get("role") == "tool" for m in msgs)
                if not has_tool_res:
                    resp = {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_calc_1",
                                            "type": "function",
                                            "function": {
                                                "name": "calculate",
                                                "arguments": json.dumps({"expression": "15 * 40"}),
                                            },
                                        }
                                    ],
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                    }
                else:
                    tool_msg = [m for m in msgs if m.get("role") == "tool"][-1]["content"]
                    resp = {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": f"经工具核算结果确认：{tool_msg}，建议采纳。",
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 90, "completion_tokens": 30},
                    }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(resp).encode("utf-8"))
                return

            # Fallback test: reject native `tools` with 400, then emit `<tool_call>` via SSE stream!
            if "tools" in body:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "tools parameter is unsupported for this model"}}).encode("utf-8"))
                return

            user_txt = (body.get("messages") or [{}])[-1].get("content", "")
            if "<tool_result" not in user_txt:
                content = '<tool_call>{"name":"calculate","arguments":{"expression":"120/4"}}</tool_call>'
            else:
                content = "基于回退协议计算得到 30，方案成立。"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            frame = f'data: {json.dumps({"choices": [{"delta": {"content": content}}]})}\n\ndata: [DONE]\n\n'
            self.wfile.write(frame.encode("utf-8"))

    httpd = HTTPServer(("127.0.0.1", 0), MockOpenAIHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        reg = ToolRegistry({"enabled": True})
        events = []

        res_native, traces_native = await complete_llm_with_tools(
            provider="custom",
            model="mock-gpt",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key="sk-test",
            system_prompt="你是决策顾问",
            user_prompt="15 乘以 40 是多少？",
            tool_registry=reg,
            max_tool_steps=3,
            on_tool_event=lambda ev: events.append(ev),
        )
        assert res_native.error is None
        assert "600" in res_native.content
        assert len(traces_native) == 1
        assert traces_native[0]["tool_name"] == "calculate"
        assert traces_native[0]["ok"] is True
        assert any(e["kind"] == "tool_call" for e in events)
        assert any(e["kind"] == "tool_result" for e in events)

        # Now test automatic fallback to universal <tool_call> protocol
        mode_state["mode"] = "fallback"
        res_fb, traces_fb = await complete_llm_with_tools(
            provider="custom",
            model="mock-no-tools",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key="sk-test",
            system_prompt="你是决策顾问",
            user_prompt="120 除以 4 是多少？",
            tool_registry=reg,
            max_tool_steps=2,
        )
        assert res_fb.error is None
        assert "30" in res_fb.content
        assert "<tool_call>" not in res_fb.content
        assert len(traces_fb) == 1
        assert traces_fb[0]["ok"] is True
    finally:
        httpd.shutdown()


def test_inbound_http_mcp_and_external_agent_rest_api(tmp_path: Path):
    """End-to-end test of external AI calling Agora via Streamable HTTP /mcp & /api/v1/* + auth + recursion guard."""
    app = create_app(db_path=tmp_path / "inbound.db")
    client = TestClient(app)

    # Enable demo mode so deliberations run deterministically offline
    client.put("/api/settings", json={"force_demo_mode": True})

    # 1. GET /mcp discovery
    r_info = client.get("/mcp")
    assert r_info.status_code == 200
    info = r_info.json()
    assert info["transport"] == "streamable-http"
    assert "agora_consult" in info["tools"]
    assert "agora_deliberate" in info["tools"]
    assert "agora_list_tools" in info["tools"]
    assert len(info["tools"]) == len(MCP_TOOLS) == 7

    # 2. POST /mcp JSON-RPC initialize + tools/list + prompts/list + resources/list + notification 202
    r_init = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
    )
    assert r_init.status_code == 200
    assert r_init.json()["result"]["protocolVersion"] == "2025-03-26"

    r_notif = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    assert r_notif.status_code == 202

    r_list = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert len(r_list.json()["result"]["tools"]) == 7

    r_prompts = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "prompts/list", "params": {}})
    assert len(r_prompts.json()["result"]["prompts"]) >= 2

    # 3. External AI calls `agora_consult` via POST /mcp with enable_tools=True
    r_consult_mcp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "agora_consult",
                "arguments": {
                    "question": "30万预算分2年配置稳健理财还是定投指数？",
                    "context": "2年后要付首付",
                    "enable_tools": True,
                    "output_format": "json",
                },
            },
        },
    )
    assert r_consult_mcp.status_code == 200
    call_res = r_consult_mcp.json()["result"]
    assert call_res["isError"] is False
    verdict = json.loads(call_res["content"][0]["text"])
    assert verdict["session_id"].startswith("dec_")
    assert verdict["verdict_markdown"]
    assert len(verdict["tool_evidence"]) >= 1
    sid = verdict["session_id"]

    # Check Markdown dossier includes tool verification section
    r_md = client.get(f"/api/sessions/{sid}/export.md")
    assert r_md.status_code == 200
    assert "工具查证与外部证据记录" in r_md.text

    # 4. Resources read on newly created session
    r_res = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": f"agora://sessions/{sid}"}},
    )
    assert r_res.status_code == 200
    assert "枢机决策白皮书" in r_res.json()["result"]["contents"][0]["text"]

    # 5. External Agent REST API: POST /api/v1/consult, followup, schema, skill.md
    r_v1 = client.post(
        "/api/v1/consult",
        json={"question": "团队选 Go 还是 Rust 重写网关？", "context": "6人后端团队", "enable_tools": True},
    )
    assert r_v1.status_code == 200
    v1_data = r_v1.json()
    assert v1_data["session_id"].startswith("dec_")
    assert v1_data["consensus_index"] >= 0
    assert len(v1_data["tool_evidence"]) >= 1

    r_fu = client.post(
        f"/api/v1/sessions/{v1_data['session_id']}/followup",
        json={"constraint": "要求 3 周内上线"},
    )
    assert r_fu.status_code == 200
    assert r_fu.json()["session_id"] != v1_data["session_id"]

    r_schema = client.get("/api/v1/tools/schema")
    assert r_schema.status_code == 200
    sch = r_schema.json()
    assert len(sch["openai_tools"]) >= 4
    assert len(sch["anthropic_tools"]) >= 4
    assert "codex_toml" in sch["mcp_configs"]

    r_skill = client.get("/api/v1/integrations/skill.md")
    assert r_skill.status_code == 200
    assert "name: agora-council" in r_skill.text

    # 6. Outbound tool catalog & test endpoints
    r_cat = client.get("/api/tools/catalog")
    assert r_cat.status_code == 200
    assert len(r_cat.json()["armed_tools"]) >= 5

    r_tcalc = client.post("/api/tools/test", json={"tool_name": "calculate", "arguments": {"expression": "100 * 1.05 ^ 2"}})
    assert r_tcalc.status_code == 200
    assert r_tcalc.json()["ok"] is True
    assert "110.25" in r_tcalc.json()["output"]

    # 7. Recursion Guard: X-Agora-Call-Depth: 1 must be cleanly rejected
    r_rec = client.post(
        "/api/v1/consult",
        headers={DEPTH_HTTP_HEADER: "1"},
        json={"question": "递归测试问题"},
    )
    assert r_rec.status_code == 400
    assert "递归" in r_rec.json()["detail"]

    # 8. Optional Bearer Token auth protection
    client.put("/api/settings", json={"external_api_token": "agk_secret_test_token"})
    r_unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 9, "method": "tools/list"})
    assert r_unauth.status_code == 401
    r_unauth_v1 = client.post("/api/v1/consult", json={"question": "鉴权测试"})
    assert r_unauth_v1.status_code == 401

    r_auth_ok = client.post(
        "/mcp",
        headers={"Authorization": "Bearer agk_secret_test_token"},
        json={"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
    )
    assert r_auth_ok.status_code == 200
    assert len(r_auth_ok.json()["result"]["tools"]) == 7


def test_smart_external_seat_resolution(tmp_path: Path):
    """External callers should automatically use user's activated API models rather than blind hardcoded trio."""
    storage = AgoraStorage(db_path=tmp_path / "seats.db")
    storage.update_settings(
        {
            "keys": {"openai": "sk-test-1", "deepseek": "sk-test-2"},
            "enabled_models": {"openai": ["gpt-4.1"], "deepseek": ["deepseek-reasoner"]},
            "force_demo_mode": False,
        }
    )
    seats = resolve_external_seats(storage=storage)
    assert seats is not None
    providers = {s.provider for s in seats}
    models = {s.model for s in seats}
    assert "openai" in providers
    assert "deepseek" in providers
    assert "gpt-4.1" in models
    assert "deepseek-reasoner" in models

    # Explicit compact models override
    explicit = resolve_external_seats(storage=storage, models=["openai:gpt-4o", "deepseek:deepseek-chat"])
    assert explicit is not None
    assert [(s.provider, s.model) for s in explicit] == [("openai", "gpt-4o"), ("deepseek", "deepseek-chat")]
