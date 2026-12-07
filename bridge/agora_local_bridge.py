#!/usr/bin/env python3
"""枢机 · Agora Council — 本机订阅单文件零依赖桥接器 (Windows / macOS / Linux 通用).

用途：
当 Agora Council Web 服务端运行在远程服务器或云端容器，而你的 ChatGPT Plus/Pro (codex)、
Claude Pro/Max (claude) 与 Google Antigravity (agy / gemini) 订阅登录在【你自己的本地电脑】时，
只需在本地终端运行本脚本（仅依赖 Python 3.10+ 标准库，无需 pip install 任何包）：

    python3 agora_local_bridge.py --server http://127.0.0.1:8000 --token <配对码>

本脚本仅调用官方原版无头命令（codex exec / claude -p / agy -p），在只读临时目录安全执行，不提取或上传任何私钥/Token。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

SPECS = {
    "chatgpt_sub": {
        "title": "ChatGPT 订阅 (codex)",
        "candidates": ["codex", "codex.cmd", "codex.exe"],
        "strip_env": ["OPENAI_API_KEY", "CODEX_API_KEY"],
    },
    "claude_sub": {
        "title": "Claude 订阅 (claude)",
        "candidates": ["claude", "claude.cmd", "claude.exe"],
        "strip_env": ["ANTHROPIC_API_KEY"],
    },
    "antigravity_sub": {
        "title": "Antigravity 订阅 (agy / gemini)",
        "candidates": ["agy", "agy.exe", "gemini", "gemini.cmd", "gemini.exe"],
        "strip_env": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    },
}


def _extra_paths() -> str:
    home = Path.home()
    dirs = [
        home / ".local" / "bin",
        home / ".npm-global" / "bin",
        home / ".antigravity" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        dirs.append(Path(os.environ["APPDATA"]) / "npm")
    existing = [str(d) for d in dirs if d.exists()]
    return os.pathsep.join([os.environ.get("PATH", "")] + existing)


def scan_capabilities() -> Dict[str, Any]:
    search_path = _extra_paths()
    caps: Dict[str, Any] = {}
    for sub_id, spec in SPECS.items():
        found = None
        for name in spec["candidates"]:
            resolved = shutil.which(name, path=search_path)
            if resolved:
                found = resolved
                break
        ver = ""
        if found:
            try:
                p = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=5)
                ver = ANSI_RE.sub("", (p.stdout or p.stderr or "").strip()).splitlines()[0][:60]
            except Exception:
                ver = "已安装"
        caps[sub_id] = {
            "installed": bool(found),
            "binary_path": found or "",
            "version": ver,
        }
    return caps


def _post_json(url: str, token: str, payload: Dict[str, Any], timeout: float = 15.0) -> Dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json", "X-Bridge-Token": token},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str, token: str, timeout: float = 30.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, method="GET", headers={"X-Bridge-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def execute_local_cli(
    sub_id: str,
    bin_path: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    on_chunk: Any,
) -> Tuple[str, Optional[str]]:
    guard = (
        "【纯文本决策思辨模式】本次任务仅进行逻辑分析、评审或结构化输出，请勿调用任何修改文件或执行命令的工具。\n\n"
    )
    prompt = f"{guard}【角色指令】\n{system_prompt}\n\n{user_prompt}" if system_prompt else f"{guard}{user_prompt}"

    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    for k in SPECS.get(sub_id, {}).get("strip_env", []):
        env.pop(k, None)

    clean_model = model if model and model not in ("default", "auto", "subscription", "codex-default", "claude-default", "agy-default") else ""

    with tempfile.TemporaryDirectory(prefix="agora_bridge_ro_") as tmpdir:
        if sub_id == "chatgpt_sub":
            cmd = [bin_path, "exec", "--skip-git-repo-check", "--sandbox", "read-only"]
            if clean_model:
                cmd.extend(["--model", clean_model])
            cmd.append("-")
            stdin_payload: Optional[str] = prompt
        elif sub_id == "claude_sub":
            cmd = [bin_path, "-p", "--output-format", "text"]
            if clean_model:
                cmd.extend(["--model", clean_model])
            stdin_payload = prompt
        else:
            bname = Path(bin_path).name.lower()
            cmd = [bin_path, "-p", prompt if len(prompt) <= 5000 else "请阅读标准输入中的议题并作答："]
            if bname.startswith("agy"):
                cmd.extend(["--output-format", "text"])
            if clean_model:
                cmd.extend(["--model", clean_model])
            stdin_payload = None if len(prompt) <= 5000 else prompt

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if stdin_payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=tmpdir,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if stdin_payload is not None and proc.stdin is not None:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()

        pieces: List[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            clean_line = ANSI_RE.sub("", line)
            pieces.append(clean_line)
            on_chunk(clean_line)

        stderr_txt = ANSI_RE.sub("", proc.stderr.read() if proc.stderr else "")
        rc = proc.wait(timeout=150)
        full = "".join(pieces).strip()
        if rc != 0 and not full:
            return ("", f"CLI 退出码 {rc}: {stderr_txt[:280]}")
        return (full, None)


def main() -> None:
    parser = argparse.ArgumentParser(description="枢机 (Agora Council) 本机订阅远程桥接端")
    parser.add_argument("--server", required=True, help="Agora Council 服务地址，如 http://127.0.0.1:8000")
    parser.add_argument("--token", required=True, help="Web 界面『本机订阅接入』显示的桥接配对码")
    args = parser.parse_args()

    server = args.server.rstrip("/")
    token = args.token.strip()
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    caps = scan_capabilities()

    print("=" * 62)
    print("  枢机 · Agora Council 本机订阅桥接器已启动")
    print(f"  目标服务端: {server}")
    print(f"  本机节点名: {worker_id}")
    for k, info in caps.items():
        mark = "✓ 已就绪" if info["installed"] else "✕ 未安装"
        print(f"  - {SPECS[k]['title']}: {mark} {info['binary_path']} {info['version']}")
    print("=" * 62)

    stop_evt = threading.Event()

    def _heartbeat_loop() -> None:
        while not stop_evt.is_set():
            try:
                _post_json(
                    f"{server}/api/bridge/heartbeat",
                    token,
                    {"worker_id": worker_id, "hostname": socket.gethostname(), "capabilities": scan_capabilities()},
                )
            except Exception as exc:
                print(f"[心跳警告] 无法连接服务端: {exc}")
            stop_evt.wait(12.0)

    hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    hb_thread.start()

    print("[等待任务] 已连接议事厅，正在监听多模型思辨请求 (按 Ctrl+C 退出)...")
    try:
        while True:
            try:
                res = _get_json(f"{server}/api/bridge/poll", token, timeout=28.0)
            except urllib.error.URLError as exc:
                print(f"[重连中] {exc}")
                time.sleep(3.0)
                continue
            except Exception:
                continue

            task = res.get("task")
            if not task:
                continue

            tid = task["task_id"]
            sub_id = task["sub_id"]
            latest_caps = scan_capabilities()
            bin_path = (latest_caps.get(sub_id) or {}).get("binary_path", "")
            print(f"  -> 收到议事任务 {tid} [{sub_id}] ...")

            if not bin_path:
                _post_json(
                    f"{server}/api/bridge/complete",
                    token,
                    {"task_id": tid, "content": "", "error": f"本机未安装 {sub_id} 对应官方 CLI"},
                )
                continue

            def _send_chunk(delta: str) -> None:
                try:
                    _post_json(f"{server}/api/bridge/chunk", token, {"task_id": tid, "delta": delta}, timeout=8.0)
                except Exception:
                    pass

            content, err = execute_local_cli(
                sub_id=sub_id,
                bin_path=bin_path,
                model=task.get("model", ""),
                system_prompt=task.get("system_prompt", ""),
                user_prompt=task.get("user_prompt", ""),
                on_chunk=_send_chunk,
            )
            _post_json(
                f"{server}/api/bridge/complete",
                token,
                {"task_id": tid, "content": content, "error": err},
            )
            print(f"  ✓ 任务 {tid} 完成 ({len(content)} 字)")
    except KeyboardInterrupt:
        stop_evt.set()
        print("\n桥接器已安全退出。")


if __name__ == "__main__":
    main()
