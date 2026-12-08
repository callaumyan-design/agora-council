"""Comprehensive tests for Local Subscription CLIs (codex/claude/agy), Remote Laptop Bridge, Manual Relay, MCP, and Portable Zip."""

from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import sys
import zipfile
import pytest
from fastapi.testclient import TestClient

from agora.bridge_hub import LocalBridgeHub, ManualRelayBroker
from agora.engine import run_deliberation_stream
from agora.local_cli import detect_local_subscription_clis, discover_subscription_models, run_subscription_cli
from agora.main import create_app
from agora.mcp_server import MCP_TOOLS, _handle_tool_call
from agora.models import DeliberationMode, DeliberationRequest, SeatConfig
from agora.providers import resolve_effective_endpoint
from agora.storage import AgoraStorage


@pytest.mark.asyncio
async def test_local_subscription_cli_adapters_and_env_stripping(tmp_path, monkeypatch):
    """Verify codex exec, claude -p (stream-json), and agy -p invoke cleanly and strip stray API keys."""
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir()

    def _make_fake_cli(name: str, py_body: str) -> Path:
        if sys.platform == "win32":
            py_file = fake_bin_dir / f"{name}_impl.py"
            py_file.write_text(py_body, encoding="utf-8")
            cmd_file = fake_bin_dir / f"{name}.cmd"
            cmd_file.write_text(f'@echo off\r\n"{sys.executable}" "{py_file}" %*\r\n', encoding="utf-8")
            return cmd_file
        script = fake_bin_dir / name
        script.write_text("#!/usr/bin/env python3\n" + py_body, encoding="utf-8")
        script.chmod(0o755)
        return script

    # 1. Fake `codex` checking OPENAI_API_KEY was stripped and stdin received
    codex_script = _make_fake_cli(
        "codex",
        "import os, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('codex-cli 1.4.0')\n"
        "    sys.exit(0)\n"
        "assert 'OPENAI_API_KEY' not in os.environ, 'OPENAI_API_KEY should be stripped!'\n"
        "data = sys.stdin.read()\n"
        "print('CODEX_SUB_OK:' + str(len(data)))\n",
    )

    # 2. Fake `claude` supporting stream-json NDJSON
    claude_script = _make_fake_cli(
        "claude",
        "import json, os, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('claude-code 2.1.0')\n"
        "    sys.exit(0)\n"
        "assert 'ANTHROPIC_API_KEY' not in os.environ, 'ANTHROPIC_API_KEY should be stripped!'\n"
        "_ = sys.stdin.read()\n"
        "print(json.dumps({'type': 'content_block_delta', 'delta': {'text': 'CLAUDE_SUB_'}}))\n"
        "print(json.dumps({'type': 'result', 'result': 'CLAUDE_SUB_STREAM_OK'}))\n",
    )

    # 3. Fake `agy` supporting -p --output-format text
    agy_script = _make_fake_cli(
        "agy",
        "import os, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('agy 1.5.16')\n"
        "    sys.exit(0)\n"
        "assert 'GEMINI_API_KEY' not in os.environ\n"
        "print('AGY_SUB_OK')\n",
    )

    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak-to-codex-sub")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-should-not-leak")

    custom_paths = {
        "chatgpt_sub": str(codex_script),
        "claude_sub": str(claude_script),
        "antigravity_sub": str(agy_script),
    }

    detected = await detect_local_subscription_clis(custom_paths)
    assert detected["chatgpt_sub"]["installed"] is True
    assert "1.4.0" in detected["chatgpt_sub"]["version"]
    assert detected["claude_sub"]["installed"] is True
    assert detected["antigravity_sub"]["installed"] is True

    out1, _, err1 = await run_subscription_cli("chatgpt_sub", "default", "sys", "hello", str(codex_script))
    assert err1 is None
    assert out1.startswith("CODEX_SUB_OK:")

    streamed_chunks = []
    out2, _, err2 = await run_subscription_cli(
        "claude_sub", "default", "sys", "hello", str(claude_script), on_chunk=streamed_chunks.append
    )
    assert err2 is None
    assert out2 == "CLAUDE_SUB_STREAM_OK"
    assert "CLAUDE_SUB_" in "".join(streamed_chunks)

    out3, _, err3 = await run_subscription_cli("antigravity_sub", "default", "sys", "hello", str(agy_script))
    assert err3 is None
    assert out3 == "AGY_SUB_OK"


@pytest.mark.asyncio
async def test_remote_laptop_bridge_dispatch_and_auto_upgrade(monkeypatch):
    """Verify a remote laptop running agora_local_bridge.py can fulfill subscription requests."""
    monkeypatch.setattr("agora.local_cli.find_cli_binary", lambda *a, **kw: None)
    hub = LocalBridgeHub(pairing_token="agb_secret_test")
    assert hub.verify_token("agb_secret_test") is True
    assert hub.verify_token("wrong") is False

    hub.register_heartbeat(
        worker_id="macbook-pro-1",
        hostname="My-MacBook",
        capabilities={
            "chatgpt_sub": {"installed": True, "binary_path": "/opt/homebrew/bin/codex"},
            "claude_sub": {"installed": True, "binary_path": "/opt/homebrew/bin/claude"},
            "antigravity_sub": {"installed": True, "binary_path": "/opt/homebrew/bin/agy"},
        },
    )
    assert hub.has_capability("antigravity_sub") is True

    # Auto-upgrade: openai seat with zero API keys upgrades automatically to bridged chatgpt_sub!
    raw_empty = {"keys": {}, "cli_paths": {}, "force_demo_mode": False}
    ep = resolve_effective_endpoint("openai", "gpt-4o", raw_empty, seat_index=0, bridge_hub=hub)
    assert ep[0] == "chatgpt_sub"
    assert ep[2] == "remote_bridge"

    # Simulate laptop polling and completing a bridged task concurrently
    chunks = []

    async def _simulated_laptop_worker():
        task = await hub.poll_next_task(timeout_sec=5.0)
        assert task is not None
        assert task["sub_id"] == "antigravity_sub"
        await hub.push_chunk(task["task_id"], "来自本机 Antigravity ")
        await hub.push_chunk(task["task_id"], "订阅的立论方案")
        hub.complete_task(task["task_id"], "来自本机 Antigravity 订阅的立论方案", None)

    worker_task = asyncio.create_task(_simulated_laptop_worker())
    content, _, err = await hub.dispatch_to_bridge(
        "antigravity_sub", "default", "sys", "question", on_chunk=chunks.append, timeout_sec=5.0
    )
    await worker_task
    assert err is None
    assert content == "来自本机 Antigravity 订阅的立论方案"
    assert "".join(chunks) == "来自本机 Antigravity 订阅的立论方案"


@pytest.mark.asyncio
async def test_manual_desktop_relay_deliberation(tmp_path):
    """Verify desktop/web clipboard relay pauses for user paste and resumes seamlessly."""
    storage = AgoraStorage(db_path=tmp_path / "relay.db")
    broker = ManualRelayBroker()

    req = DeliberationRequest(
        question="选择方案 A 还是方案 B？",
        mode=DeliberationMode.FAST_COUNCIL,
        seats=[
            SeatConfig(
                seat_id="s1",
                display_name="ChatGPT 网页窗口",
                provider="manual_relay",
                model="ChatGPT Plus",
                stance_id="first_principles",
                stance_name="第一性原理架构师",
            ),
            SeatConfig(
                seat_id="s2",
                display_name="Claude 网页窗口",
                provider="manual_relay",
                model="Claude Pro",
                stance_id="devils_advocate",
                stance_name="红队质疑官",
            ),
        ],
    )

    relay_events = []
    completed = False

    async for ev in run_deliberation_stream(req, storage, relay_broker=broker):
        if ev["type"] == "manual_relay_needed":
            rel = ev["relay"]
            relay_events.append(rel)
            # Immediately simulate user pasting response from their local browser/app
            if "盲评" in rel["phase_label"] or "质询" in rel["phase_label"]:
                broker.submit_relay(rel["relay_id"], "RANKING: Alpha > Beta")
            else:
                broker.submit_relay(rel["relay_id"], f"### {rel['seat_name']} 亲笔回复\n推荐稳健双轨制推进。")
        elif ev["type"] == "session_complete":
            completed = True

    assert completed is True
    # 2 proposals + 2 peer reviews + 1 arbiter synthesis = 5 relay interactions
    assert len(relay_events) == 5


@pytest.mark.asyncio
async def test_mcp_tools_and_portable_zip_endpoint(tmp_path):
    """Verify MCP server tools and 1-click portable .zip download route."""
    storage = AgoraStorage(db_path=tmp_path / "mcp.db")
    storage.update_settings({"force_demo_mode": True})
    assert len(MCP_TOOLS) == 4

    status_txt = await _handle_tool_call("agora_status", {}, storage)
    status_obj = json.loads(status_txt)
    assert "chatgpt_sub" in status_obj["local_subscriptions"]
    assert "antigravity_sub" in status_obj["local_subscriptions"]

    dossier_md = await _handle_tool_call(
        "agora_deliberate",
        {"question": "选单体架构还是微服务？", "mode": "fast_council", "use_local_subscriptions": True},
        storage,
    )
    assert "枢机决策白皮书" in dossier_md

    # Verify REST portable zip & subscription status endpoints
    app = create_app(db_path=tmp_path / "zip_api.db")
    client = TestClient(app)

    r_sub = client.get("/api/subscription/status")
    assert r_sub.status_code == 200
    assert "pairing_token" in r_sub.json()["bridge"]

    r_script = client.get("/api/bridge/script")
    assert r_script.status_code == 200
    assert "agora_local_bridge" in r_script.text

    r_zip = client.get("/api/download/portable.zip")
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
        names = set(zf.namelist())
        assert "agora-council/start.sh" in names
        assert "agora-council/start.bat" in names
        assert "agora-council/start_mac.command" in names
        assert "agora-council/bridge/agora_local_bridge.py" in names
        assert "agora-council/agora/local_cli.py" in names


_DIST_DIR = Path(__file__).resolve().parent.parent / "dist"


@pytest.mark.skipif(
    not (_DIST_DIR / "AgoraCouncil.exe").exists() or not (_DIST_DIR / "AgoraCouncil-macOS.zip").exists(),
    reason="Prebuilt dist/ binaries not present in clean checkout",
)
def test_built_distribution_download_routes(tmp_path):
    """Verify compiled Windows & macOS desktop bundles when dist/ artifacts are built."""
    app = create_app(db_path=tmp_path / "dist_api.db")
    client = TestClient(app)

    r_exe = client.get("/api/download/AgoraCouncil.exe")
    assert r_exe.status_code == 200
    assert r_exe.content[:2] == b"MZ"

    r_win_zip = client.get("/api/download/AgoraCouncil-Windows-x64.zip")
    assert r_win_zip.status_code == 200
    assert r_win_zip.content[:2] == b"PK"

    r_mac_zip = client.get("/api/download/AgoraCouncil-macOS.zip")
    assert r_mac_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_mac_zip.content)) as mzf:
        mnames = set(mzf.namelist())
        assert "AgoraCouncil.app/Contents/Info.plist" in mnames
        assert "AgoraCouncil.app/Contents/Resources/AppIcon.icns" in mnames
        assert "AgoraCouncil.app/Contents/MacOS/AgoraCouncil" in mnames
        assert "AgoraCouncil.app/Contents/MacOS/agoracouncil-darwin-arm64" in mnames
        assert "AgoraCouncil.app/Contents/MacOS/agoracouncil-darwin-amd64" in mnames
        assert mzf.read("AgoraCouncil.app/Contents/Resources/AppIcon.icns")[:4] == b"icns"
        launcher_mode = (mzf.getinfo("AgoraCouncil.app/Contents/MacOS/AgoraCouncil").external_attr >> 16) & 0o111
        assert launcher_mode == 0o111

    r_arm64 = client.get("/api/download/agoracouncil-macos-arm64")
    assert r_arm64.status_code == 200
    assert r_arm64.content[:4] == b"\xcf\xfa\xed\xfe"

    r_intel = client.get("/api/download/agoracouncil-macos-intel")
    assert r_intel.status_code == 200
    assert r_intel.content[:4] == b"\xcf\xfa\xed\xfe"


@pytest.mark.asyncio
async def test_discover_local_subscription_models_codex_and_agy(tmp_path, monkeypatch):
    # 1. Codex models_cache.json discovery
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir()
    (codex_dir / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide", "priority": 1},
                    {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol", "visibility": "list", "priority": 2},
                    {"slug": "gpt-6.2-astra", "display_name": "GPT-6.2-Astra", "visibility": "list", "priority": 3},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_dir))
    res_codex = await discover_subscription_models("chatgpt_sub")
    assert res_codex["ok"] is True
    assert res_codex["source"] == "codex_cache"
    by_id = {m["id"]: m for m in res_codex["models"]}
    assert by_id["gpt-6.2-sol"]["name"] == "GPT-6.2-Sol"
    assert by_id["gpt-6.2-sol"]["is_chat"] is True
    assert by_id["gpt-reserve"]["is_chat"] is False

    # 2. Fake agy CLI `agy models` live discovery
    bin_dir = tmp_path / "agy_bin"
    bin_dir.mkdir()
    py_body = (
        "import sys\n"
        "if 'models' in sys.argv:\n"
        "    print('Fetching available models...')\n"
        "    print('gemini-4-neon-high\\tGemini 4 Neon (High)')\n"
        "    print('claude-opus-5-5-high\\tClaude Opus 5.5 (High)')\n"
    )
    if sys.platform == "win32":
        py_f = bin_dir / "agy_impl.py"
        py_f.write_text(py_body, encoding="utf-8")
        agy_bin = bin_dir / "agy.cmd"
        agy_bin.write_text(f'@echo off\r\n"{sys.executable}" "{py_f}" %*\r\n', encoding="utf-8")
    else:
        agy_bin = bin_dir / "agy"
        agy_bin.write_text("#!/usr/bin/env python3\n" + py_body, encoding="utf-8")
        agy_bin.chmod(0o755)

    res_agy = await discover_subscription_models("antigravity_sub", custom_binary_path=str(agy_bin))
    assert res_agy["ok"] is True
    assert res_agy["source"] == "agy_cli"
    agy_by_id = {m["id"]: m for m in res_agy["models"]}
    assert agy_by_id["gemini-4-neon-high"]["name"] == "Gemini 4 Neon (High)"
    assert agy_by_id["claude-opus-5-5-high"]["name"] == "Claude Opus 5.5 (High)"


