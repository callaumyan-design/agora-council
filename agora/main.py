"""FastAPI application serving Agora Council REST API, Subscription CLI/Bridge/Relay endpoints, and Web Studio."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .bridge_hub import LocalBridgeHub, ManualRelayBroker
from .engine import run_deliberation_stream
from .local_cli import detect_local_subscription_clis, run_subscription_cli
from .models import (
    BridgeChunkRequest,
    BridgeCompleteRequest,
    BridgeHeartbeatRequest,
    DeliberationRequest,
    FollowUpRequest,
    ProviderKeyUpdate,
    ProviderModelsRequest,
    ProviderTestRequest,
    RelaySubmitRequest,
    SubscriptionTestRequest,
)
from .presets import (
    COGNITIVE_STANCES,
    COUNCIL_LINEUP_TEMPLATES,
    PROVIDER_CATALOG,
)
from .providers import fetch_provider_models, test_provider_connection
from .storage import AgoraStorage, export_session_markdown
from .token_cost import (
    TokenCostService,
    build_token_cost_usage_report,
    resolve_cost_window,
    summarize_connected_channels,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "static"
BRIDGE_SCRIPT_PATH = ROOT_DIR / "bridge" / "agora_local_bridge.py"


def _build_portable_zip_bytes() -> bytes:
    """Package clean project source into a portable .zip for 1-click local Windows/macOS/Linux deployment."""
    buf = io.BytesIO()
    include_files = [
        "pyproject.toml",
        "README.md",
        ".env.example",
        "Dockerfile",
        "start.sh",
        "start_mac.command",
        "start.bat",
    ]
    include_dirs = ["agora", "static", "bridge", "tests"]

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_name in include_files:
            fp = ROOT_DIR / rel_name
            if fp.exists():
                info = zipfile.ZipInfo(f"agora-council/{rel_name}")
                info.external_attr = (0o755 if rel_name.endswith((".sh", ".command")) else 0o644) << 16
                zf.writestr(info, fp.read_bytes())

        for dname in include_dirs:
            dpath = ROOT_DIR / dname
            if not dpath.exists():
                continue
            for fp in sorted(dpath.rglob("*")):
                if fp.is_dir() or "__pycache__" in fp.parts or fp.suffix in (".pyc", ".pyo"):
                    continue
                rel = fp.relative_to(ROOT_DIR).as_posix()
                info = zipfile.ZipInfo(f"agora-council/{rel}")
                info.external_attr = (0o755 if rel.endswith(".py") and "bridge" in rel else 0o644) << 16
                zf.writestr(info, fp.read_bytes())

    return buf.getvalue()


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    app = FastAPI(
        title="枢机 · Agora Council API",
        version=__version__,
        description="主流多模型协同思辨系统 — 同时支持本机 ChatGPT/Claude/Antigravity 订阅与云端 API",
    )
    cors_env = os.environ.get("AGORA_CORS_ORIGINS", "").strip()
    if cors_env == "*":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
            allow_methods=["*"],
            allow_headers=["*"],
        )

    storage = AgoraStorage(db_path=db_path)
    bridge_hub = LocalBridgeHub(pairing_token=storage.get_or_create_bridge_token())
    relay_broker = ManualRelayBroker()
    token_cost_svc = TokenCostService(data_dir=storage.db_path.parent)

    app.state.storage = storage
    app.state.bridge_hub = bridge_hub
    app.state.relay_broker = relay_broker
    app.state.token_cost = token_cost_svc

    @app.get("/api/token-cost/report")
    async def token_cost_report(
        days: Optional[str] = None,
        from_: Optional[str] = Query(default=None, alias="from"),
        to: Optional[str] = None,
        force: Optional[str] = None,
    ) -> Response:
        import time as _time

        raw_settings = storage.get_settings_raw()
        is_force = force == "1"
        window = resolve_cost_window(days, from_, to)
        fx = await token_cost_svc.ensure_rate(force=is_force)
        balances = await token_cost_svc.fetch_balances(raw_settings, force=is_force)
        sessions = storage.load_all_session_payloads()
        usage = build_token_cost_usage_report(sessions, window, fx)
        channels = summarize_connected_channels(raw_settings, bridge_hub=bridge_hub)
        return Response(
            content=json.dumps(
                {
                    "at": int(_time.time() * 1000),
                    "balances": balances,
                    "connectedChannels": channels,
                    "usage": usage,
                },
                ensure_ascii=False,
            ),
            media_type="application/json; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        pub = storage.get_public_settings(bridge_hub=bridge_hub)
        return {
            "status": "ok",
            "version": __version__,
            "desktop_app": False,
            "effective_live_mode": pub["effective_live_mode"],
            "any_live_provider": pub["any_live_provider"],
            "active_bridge_workers": len(bridge_hub.get_active_workers()),
        }

    @app.post("/api/system/pick-file")
    async def pick_local_file() -> Dict[str, Any]:
        """Open a native OS file picker dialog so users can choose a local CLI/app path."""
        try:
            if sys.platform == "win32":
                ps_script = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
                    "$dlg.Title = '选择本地 AI 应用或 CLI 可执行文件'; "
                    "$dlg.Filter = '可执行文件 (*.exe;*.cmd;*.bat)|*.exe;*.cmd;*.bat|所有文件 (*.*)|*.*'; "
                    "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.FileName }"
                )
                proc = await asyncio.create_subprocess_exec(
                    "powershell",
                    "-NoProfile",
                    "-STA",
                    "-Command",
                    ps_script,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=120.0)
                picked = (out or b"").decode("utf-8", errors="replace").strip()
                if not picked:
                    return {"ok": False, "cancelled": True}
                return {"ok": True, "path": picked}
            if sys.platform == "darwin":
                proc = await asyncio.create_subprocess_exec(
                    "osascript",
                    "-e",
                    'POSIX path of (choose file with prompt "选择本地 AI 应用或 CLI 可执行文件")',
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(proc.communicate(), timeout=120.0)
                if proc.returncode != 0:
                    return {"ok": False, "cancelled": True}
                picked = (out or b"").decode("utf-8", errors="replace").strip()
                return {"ok": True, "path": picked} if picked else {"ok": False, "cancelled": True}
            return {
                "ok": False,
                "unsupported": True,
                "detail": "当前环境不支持图形文件选择框，请直接手动输入文件路径。",
            }
        except Exception as exc:
            return {"ok": False, "unsupported": True, "detail": str(exc)}

    @app.get("/api/catalog")
    async def get_catalog() -> Dict[str, Any]:
        return {
            "providers": PROVIDER_CATALOG,
            "stances": COGNITIVE_STANCES,
            "templates": COUNCIL_LINEUP_TEMPLATES,
        }

    @app.get("/api/settings")
    async def get_settings() -> Dict[str, Any]:
        return storage.get_public_settings(bridge_hub=bridge_hub)

    @app.put("/api/settings")
    async def update_settings(payload: ProviderKeyUpdate) -> Dict[str, Any]:
        dump = payload.model_dump(exclude_none=True)
        return storage.update_settings(dump, bridge_hub=bridge_hub)

    # --- Local Subscription CLI, Bridge & MCP Endpoints ---

    @app.get("/api/subscription/status")
    async def subscription_status() -> Dict[str, Any]:
        raw = storage.get_settings_raw()
        local_clis = await detect_local_subscription_clis(raw.get("cli_paths"))
        workers = bridge_hub.get_active_workers()

        # Merge remote bridge worker status into subscription view
        for sub_id, info in local_clis.items():
            bridged_by = [
                w["hostname"]
                for w in workers
                if isinstance((w.get("capabilities") or {}).get(sub_id), dict)
                and w["capabilities"][sub_id].get("installed")
            ]
            info["bridged"] = bool(bridged_by)
            info["bridged_hosts"] = bridged_by

        project_dir_str = str(ROOT_DIR)
        mcp_antigravity = {
            "mcpServers": {
                "agora-council": {
                    "command": "uv",
                    "args": ["--directory", project_dir_str, "run", "agora-mcp"],
                }
            }
        }
        return {
            "subscriptions": local_clis,
            "bridge": {
                "pairing_token": bridge_hub.pairing_token,
                "active_workers": workers,
            },
            "mcp_configs": {
                "antigravity_and_claude": mcp_antigravity,
                "antigravity_config_path": "~/.gemini/config/mcp_config.json",
                "claude_cli_cmd": f"claude mcp add agora-council -- uv --directory {project_dir_str} run agora-mcp",
            },
        }

    @app.post("/api/subscription/test")
    async def test_subscription(req: SubscriptionTestRequest) -> Dict[str, Any]:
        raw = storage.get_settings_raw()
        custom_bin = (req.binary_path or "").strip() or (raw.get("cli_paths") or {}).get(req.sub_id, "")
        eff_model = req.model or "default"

        # Prefer local CLI if installed; else try connected remote laptop bridge
        local_clis = await detect_local_subscription_clis({req.sub_id: custom_bin})
        if local_clis.get(req.sub_id, {}).get("installed"):
            content, latency_ms, err = await run_subscription_cli(
                sub_id=req.sub_id,
                model=eff_model,
                system_prompt="",
                user_prompt="请仅回复 OK 两个字母。",
                custom_binary_path=custom_bin,
                timeout_sec=35.0,
            )
            source = "本机直调"
        elif bridge_hub.has_capability(req.sub_id):
            content, latency_ms, err = await bridge_hub.dispatch_to_bridge(
                sub_id=req.sub_id,
                model=eff_model,
                system_prompt="",
                user_prompt="请仅回复 OK 两个字母。",
                timeout_sec=40.0,
            )
            source = "远程桥接"
        else:
            return {
                "ok": False,
                "message": f"未在当前环境或桥接节点检测到 {req.sub_id}。若程序部署在云端，请下载本机包在本地电脑运行，或运行桥接脚本连接本机订阅。",
            }

        if err:
            return {"ok": False, "message": err, "latency_ms": latency_ms}
        return {
            "ok": True,
            "message": f"{source}验证成功 ({latency_ms}ms): {content[:40]}",
            "latency_ms": latency_ms,
        }

    @app.post("/api/relay/{relay_id}/submit")
    async def submit_manual_relay(relay_id: str, req: RelaySubmitRequest) -> Dict[str, Any]:
        ok = relay_broker.submit_relay(
            relay_id=relay_id,
            content=req.content,
            use_demo_fallback=req.use_demo_fallback,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="该手动接力请求已完成或不存在")
        return {"ok": True, "relay_id": relay_id}

    def _require_bridge_auth(token_header: Optional[str]) -> None:
        if not token_header or not bridge_hub.verify_token(token_header):
            raise HTTPException(status_code=401, detail="无效的桥接配对码 (Invalid X-Bridge-Token)")

    @app.get("/api/bridge/script")
    async def download_bridge_script() -> PlainTextResponse:
        if not BRIDGE_SCRIPT_PATH.exists():
            raise HTTPException(status_code=404, detail="桥接脚本不存在")
        headers = {"Content-Disposition": 'attachment; filename="agora_local_bridge.py"'}
        return PlainTextResponse(
            content=BRIDGE_SCRIPT_PATH.read_text(encoding="utf-8"),
            media_type="text/x-python; charset=utf-8",
            headers=headers,
        )

    @app.post("/api/bridge/heartbeat")
    async def bridge_heartbeat(
        payload: BridgeHeartbeatRequest,
        x_bridge_token: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _require_bridge_auth(x_bridge_token)
        bridge_hub.register_heartbeat(payload.worker_id, payload.hostname, payload.capabilities)
        return {"ok": True}

    @app.get("/api/bridge/poll")
    async def bridge_poll(x_bridge_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        _require_bridge_auth(x_bridge_token)
        task = await bridge_hub.poll_next_task(timeout_sec=20.0)
        return {"task": task}

    @app.post("/api/bridge/chunk")
    async def bridge_chunk(
        payload: BridgeChunkRequest,
        x_bridge_token: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _require_bridge_auth(x_bridge_token)
        await bridge_hub.push_chunk(payload.task_id, payload.delta)
        return {"ok": True}

    @app.post("/api/bridge/complete")
    async def bridge_complete(
        payload: BridgeCompleteRequest,
        x_bridge_token: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _require_bridge_auth(x_bridge_token)
        bridge_hub.complete_task(payload.task_id, payload.content, payload.error)
        return {"ok": True}

    @app.get("/api/download/portable.zip")
    async def download_portable_zip() -> Response:
        zip_bytes = _build_portable_zip_bytes()
        headers = {"Content-Disposition": 'attachment; filename="agora-council-local.zip"'}
        return Response(content=zip_bytes, media_type="application/zip", headers=headers)

    @app.get("/api/download/AgoraCouncil.exe")
    async def download_windows_exe() -> FileResponse:
        exe_path = ROOT_DIR / "dist" / "AgoraCouncil.exe"
        if not exe_path.exists():
            raise HTTPException(status_code=404, detail="Windows EXE 尚未构建，请先运行 ./build_exe.sh")
        return FileResponse(
            path=str(exe_path),
            media_type="application/vnd.microsoft.portable-executable",
            filename="AgoraCouncil.exe",
        )

    @app.get("/api/download/AgoraCouncil-Windows-x64.zip")
    async def download_windows_zip() -> FileResponse:
        zip_path = ROOT_DIR / "dist" / "AgoraCouncil-Windows-x64.zip"
        if not zip_path.exists():
            raise HTTPException(status_code=404, detail="Windows 压缩包尚未构建，请先运行 ./build_exe.sh")
        return FileResponse(
            path=str(zip_path),
            media_type="application/zip",
            filename="AgoraCouncil-Windows-x64.zip",
        )

    @app.get("/api/download/AgoraCouncil-macOS.zip")
    async def download_macos_app_zip() -> FileResponse:
        zip_path = ROOT_DIR / "dist" / "AgoraCouncil-macOS.zip"
        if not zip_path.exists():
            raise HTTPException(status_code=404, detail="macOS 应用包尚未构建，请先运行 ./build_mac.sh")
        return FileResponse(
            path=str(zip_path),
            media_type="application/zip",
            filename="AgoraCouncil-macOS.zip",
        )

    @app.get("/api/download/agoracouncil-macos-arm64")
    async def download_macos_arm64() -> FileResponse:
        bin_path = ROOT_DIR / "dist" / "agoracouncil-macos-arm64"
        if not bin_path.exists():
            raise HTTPException(status_code=404, detail="macOS Apple Silicon 二进制尚未构建")
        return FileResponse(
            path=str(bin_path),
            media_type="application/octet-stream",
            filename="agoracouncil-macos-arm64",
        )

    @app.get("/api/download/agoracouncil-macos-intel")
    async def download_macos_intel() -> FileResponse:
        bin_path = ROOT_DIR / "dist" / "agoracouncil-macos-intel"
        if not bin_path.exists():
            raise HTTPException(status_code=404, detail="macOS Intel 二进制尚未构建")
        return FileResponse(
            path=str(bin_path),
            media_type="application/octet-stream",
            filename="agoracouncil-macos-intel",
        )

    # --- Cloud/Local HTTP API Test & Session Endpoints ---

    @app.post("/api/providers/models")
    async def list_provider_models(req: ProviderModelsRequest) -> Dict[str, Any]:
        raw = storage.get_settings_raw()
        eff_key = (req.api_key or "").strip() or raw["keys"].get(req.provider, "")
        eff_url = (req.base_url or "").strip()
        eff_bin = (req.binary_path or "").strip() or (raw.get("cli_paths") or {}).get(req.provider, "")
        if not eff_url:
            if req.provider == "ollama":
                eff_url = raw.get("ollama_base_url", "")
            elif req.provider == "custom":
                eff_url = raw.get("custom_base_url", "")
        result = await fetch_provider_models(
            provider=req.provider,
            api_key=eff_key,
            base_url=eff_url,
            binary_path=eff_bin,
        )
        if result.get("ok") and result.get("models"):
            cached_ids = [m["id"] for m in result["models"]][:400]
            labels_delta = {
                m["id"]: m["name"]
                for m in result["models"][:400]
                if m.get("name") and m["name"] != m["id"]
            }
            update_delta: Dict[str, Any] = {"fetched_models": {req.provider: cached_ids}}
            if labels_delta:
                update_delta["model_labels"] = labels_delta
            storage.update_settings(update_delta, bridge_hub=bridge_hub)
        return result

    @app.post("/api/providers/test")
    async def test_provider(req: ProviderTestRequest) -> Dict[str, Any]:
        if req.provider in ("chatgpt_sub", "claude_sub", "antigravity_sub"):
            return await test_subscription(
                SubscriptionTestRequest(sub_id=req.provider, model=req.model)  # type: ignore[arg-type]
            )
        if req.provider == "manual_relay":
            return {"ok": True, "message": "桌面/网页客户端复制粘贴接力模式无需网络预检，随时可用。"}

        raw = storage.get_settings_raw()
        eff_key = (req.api_key or "").strip() or raw["keys"].get(req.provider, "")
        eff_url = req.base_url
        if not eff_url:
            if req.provider == "ollama":
                eff_url = raw.get("ollama_base_url")
            elif req.provider == "custom":
                eff_url = raw.get("custom_base_url")
        eff_model = req.model
        if not eff_model:
            en = (raw.get("enabled_models") or {}).get(req.provider) or []
            if en:
                eff_model = en[0]
        return await test_provider_connection(
            provider=req.provider,
            api_key=eff_key,
            model=eff_model,
            base_url=eff_url,
        )

    @app.get("/api/sessions")
    async def list_sessions(limit: int = 50) -> Dict[str, Any]:
        return {"sessions": storage.list_sessions(limit=limit)}

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> Dict[str, Any]:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        return sess

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> Dict[str, Any]:
        deleted = storage.delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        return {"deleted": True, "session_id": session_id}

    @app.get("/api/sessions/{session_id}/export.md")
    async def export_markdown(session_id: str) -> PlainTextResponse:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        md = export_session_markdown(sess)
        headers = {"Content-Disposition": f'attachment; filename="{session_id}_dossier.md"'}
        return PlainTextResponse(content=md, media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/api/sessions/{session_id}/export.json")
    async def export_json(session_id: str) -> Response:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        raw_bytes = json.dumps(sess, ensure_ascii=False, indent=2).encode("utf-8")
        headers = {"Content-Disposition": f'attachment; filename="{session_id}_audit.json"'}
        return Response(content=raw_bytes, media_type="application/json; charset=utf-8", headers=headers)

    async def _sse_wrap(gen: AsyncGenerator[Dict[str, Any], None]) -> AsyncGenerator[str, None]:
        next_task: Optional[asyncio.Task[Any]] = None
        try:
            while True:
                if next_task is None:
                    next_task = asyncio.create_task(gen.__anext__())
                done, _ = await asyncio.wait({next_task}, timeout=10.0)
                if not done:
                    yield ": keepalive\n\n"
                    continue
                try:
                    event = next_task.result()
                except StopAsyncIteration:
                    break
                finally:
                    next_task = None
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            if next_task is not None and not next_task.done():
                next_task.cancel()
            await gen.aclose()
            raise
        except Exception as exc:
            err_pkt = {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
            yield f"data: {json.dumps(err_pkt, ensure_ascii=False)}\n\n"
        finally:
            if next_task is not None and not next_task.done():
                next_task.cancel()
        yield "data: [DONE]\n\n"

    @app.post("/api/deliberate/stream")
    async def deliberate_stream(req: DeliberationRequest) -> StreamingResponse:
        prior = storage.get_session(req.parent_session_id) if req.parent_session_id else None
        gen = run_deliberation_stream(
            req=req,
            storage=storage,
            prior_session=prior,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
        )
        return StreamingResponse(
            _sse_wrap(gen),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/sessions/{session_id}/followup/stream")
    async def followup_stream(session_id: str, f_req: FollowUpRequest) -> StreamingResponse:
        prior = storage.get_session(session_id)
        if not prior:
            raise HTTPException(status_code=404, detail="原决策会话不存在")
        delib_req = DeliberationRequest(
            question=f"【基于前序决策追加约束】{f_req.constraint}",
            context=prior.get("context", ""),
            mode=f_req.mode,
            rebuttal_rounds=f_req.rebuttal_rounds,
            seats=prior.get("seats"),
            parent_session_id=session_id,
        )
        gen = run_deliberation_stream(
            req=delib_req,
            storage=storage,
            prior_session=prior,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
        )
        return StreamingResponse(
            _sse_wrap(gen),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/")
        async def index_page() -> FileResponse:
            return FileResponse(str(STATIC_DIR / "index.html"))

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("AGORA_HOST", "127.0.0.1")
    port = int(os.environ.get("AGORA_PORT", "8000"))
    uvicorn.run("agora.main:app", host=host, port=port, reload=False)
