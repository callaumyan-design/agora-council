"""Official local subscription CLI adapters for ChatGPT (Codex CLI), Claude (Claude Code CLI), and Google Antigravity (agy / gemini CLI).

Strictly uses unmodified, vendor-documented headless CLI modes:
- OpenAI Codex CLI (`codex exec - --sandbox read-only --skip-git-repo-check`) -> reuses local ChatGPT Plus/Pro/Team login
- Anthropic Claude Code CLI (`claude -p --output-format stream-json/text`) -> reuses local Claude Pro/Max login
- Google Antigravity CLI (`agy -p --output-format text`) / Gemini CLI (`gemini -p`) -> reuses local Antigravity / Google AI Pro/Ultra login
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# Explicitly exclude internal container harness paths so we only ever pick user-installed CLIs
_EXCLUDED_PREFIXES = ("/opt/antigravity/",)


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "")


def _extra_search_dirs() -> List[Path]:
    home = Path.home()
    dirs = [
        home / ".local" / "bin",
        home / ".npm-global" / "bin",
        home / ".antigravity" / "bin",
        home / ".claude" / "local",
        home / ".cargo" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        localappdata = os.environ.get("LOCALAPPDATA")
        if appdata:
            dirs.append(Path(appdata) / "npm")
        if localappdata:
            dirs.append(Path(localappdata) / "Programs" / "Antigravity" / "bin")
    return [d for d in dirs if d.exists()]


def find_cli_binary(candidates: List[str], custom_path: str = "") -> Optional[str]:
    """Locate an official CLI executable safely on the host machine."""
    if custom_path and custom_path.strip():
        expanded = os.path.expanduser(custom_path.strip())
        if os.path.isfile(expanded) and os.access(expanded, os.X_OK):
            return expanded
        via_which = shutil.which(expanded)
        if via_which:
            return via_which

    extra_path = os.pathsep.join([os.environ.get("PATH", "")] + [str(d) for d in _extra_search_dirs()])
    for name in candidates:
        resolved = shutil.which(name, path=extra_path)
        if resolved and not any(resolved.startswith(p) for p in _EXCLUDED_PREFIXES):
            return resolved
    return None


SUBSCRIPTION_SPECS: Dict[str, Dict[str, Any]] = {
    "chatgpt_sub": {
        "id": "chatgpt_sub",
        "title": "ChatGPT Plus / Pro 订阅 (OpenAI Codex CLI)",
        "candidates": ["codex", "codex.cmd", "codex.exe"],
        "strip_env_keys": ["OPENAI_API_KEY", "CODEX_API_KEY"],
        "install_cmd": "npm install -g @openai/codex && codex login",
        "login_hint": "终端运行 `codex login`，在浏览器选择『Sign in with ChatGPT』即可绑定订阅额度。",
    },
    "claude_sub": {
        "id": "claude_sub",
        "title": "Claude Pro / Max 订阅 (Claude Code CLI)",
        "candidates": ["claude", "claude.cmd", "claude.exe"],
        "strip_env_keys": ["ANTHROPIC_API_KEY"],
        "install_cmd": "npm install -g @anthropic-ai/claude-code && claude",
        "login_hint": "终端运行 `claude` 并按提示使用 Claude Pro / Max 订阅账号登录授权。",
    },
    "antigravity_sub": {
        "id": "antigravity_sub",
        "title": "Google Antigravity / AI Pro 订阅 (agy / gemini CLI)",
        # Note: 'agy' is the official headless Antigravity CLI; 'antigravity' is the GUI editor launcher
        "candidates": ["agy", "agy.exe", "gemini", "gemini.cmd", "gemini.exe"],
        "strip_env_keys": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "install_cmd": "agy auth login   # 或安装 Gemini CLI: npm install -g @google/gemini-cli && gemini",
        "login_hint": "支持官方 Antigravity CLI (`agy -p`) 或 Gemini CLI (`gemini -p`)，直接复用 Google 订阅。",
    },
}


def _wrap_windows_cmd(cmd: List[str]) -> List[str]:
    if sys.platform == "win32" and cmd and cmd[0].lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/d", "/s", "/c", *cmd]
    return cmd


def _subprocess_win_kwargs() -> Dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


async def _probe_version(binary_path: str) -> str:
    try:
        cmd = _wrap_windows_cmd([binary_path, "--version"])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **_subprocess_win_kwargs(),
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        out = strip_ansi((stdout or b"").decode("utf-8", errors="replace")).strip()
        err = strip_ansi((stderr or b"").decode("utf-8", errors="replace")).strip()
        first_line = (out or err).splitlines()[0] if (out or err) else "已安装"
        return first_line[:80]
    except Exception:
        return "已检测到可执行文件"


async def detect_local_subscription_clis(custom_paths: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """Scan local machine for installed official subscription CLIs."""
    custom_paths = custom_paths or {}
    results: Dict[str, Dict[str, Any]] = {}

    for sub_id, spec in SUBSCRIPTION_SPECS.items():
        bin_path = find_cli_binary(spec["candidates"], custom_paths.get(sub_id, ""))
        version = await _probe_version(bin_path) if bin_path else ""
        results[sub_id] = {
            "id": sub_id,
            "title": spec["title"],
            "installed": bool(bin_path),
            "binary_path": bin_path or "",
            "binary_name": Path(bin_path).name if bin_path else "",
            "version": version,
            "install_cmd": spec["install_cmd"],
            "login_hint": spec["login_hint"],
        }
    return results


_MODEL_ID_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{2,}$")


async def discover_subscription_models(sub_id: str, custom_binary_path: str = "") -> Dict[str, Any]:
    """Discover real live models available via local subscription CLIs (agy models, Codex models_cache.json, Claude CLI)."""
    spec = SUBSCRIPTION_SPECS.get(sub_id)
    if not spec:
        return {"ok": False, "models": [], "message": f"未知本机订阅类型: {sub_id}", "source": "error"}

    bin_path = find_cli_binary(spec["candidates"], custom_binary_path)
    models: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def _add(mid: str, name: str = "", is_chat: bool = True) -> None:
        m = (mid or "").strip()
        if not m or m in seen:
            return
        seen.add(m)
        models.append({"id": m, "name": (name or m).strip(), "is_chat": bool(is_chat)})

    if sub_id == "antigravity_sub":
        if not bin_path:
            return {
                "ok": False,
                "models": [],
                "message": "未在本机检出 agy / gemini CLI，请先安装或手动填写路径。",
                "source": "not_installed",
            }
        bname = Path(bin_path).name.lower()
        if bname.startswith("agy"):
            try:
                cmd = _wrap_windows_cmd([bin_path, "models"])
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=_build_clean_subscription_env(sub_id),
                    **_subprocess_win_kwargs(),
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
                raw_out = strip_ansi((stdout or b"").decode("utf-8", errors="replace"))
                for line in raw_out.splitlines():
                    ln = line.strip()
                    if not ln or ln.lower().startswith(("fetching", "usage", "error", "available")):
                        continue
                    if "\t" in ln:
                        parts = [p.strip() for p in ln.split("\t", 1)]
                        mid, disp = parts[0], parts[1] if len(parts) > 1 else parts[0]
                    else:
                        toks = ln.split(None, 1)
                        mid = toks[0]
                        disp = toks[1].strip() if len(toks) > 1 else mid
                    if _MODEL_ID_TOKEN_RE.match(mid):
                        is_chat = "embedding" not in mid.lower()
                        _add(mid, disp, is_chat=is_chat)
            except Exception as exc:
                _add("default", "订阅默认模型 (自动)", is_chat=True)
                return {
                    "ok": False,
                    "models": models,
                    "message": f"执行 `agy models` 失败：{exc}",
                    "source": "agy_cli_error",
                }
        _add("default", "订阅默认模型 (自动)", is_chat=True)
        real_cnt = max(0, len(models) - 1)
        if real_cnt > 0:
            return {
                "ok": True,
                "models": models,
                "message": f"已通过 `agy models` 实时获取 {real_cnt} 个可用模型",
                "source": "agy_cli",
            }
        return {
            "ok": True,
            "models": models,
            "message": "当前 CLI 未返回独立模型列表，已提供默认模型，也可在下方手动输入模型 ID。",
            "source": "cli_default",
        }

    if sub_id == "chatgpt_sub":
        codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        cache_file = codex_home / "models_cache.json"
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8", errors="replace"))
                raw_list = data.get("models") if isinstance(data, dict) else []
                parsed_entries = []
                for idx, item in enumerate(raw_list or []):
                    if not isinstance(item, dict):
                        continue
                    slug = str(item.get("slug") or item.get("id") or "").strip()
                    if not slug:
                        continue
                    disp = str(item.get("display_name") or item.get("name") or slug).strip()
                    vis = str(item.get("visibility") or "list").lower()
                    prio = item.get("priority")
                    prio_num = int(prio) if isinstance(prio, (int, float)) else (1000 + idx)
                    is_chat = (vis != "hide") and ("embedding" not in slug.lower())
                    parsed_entries.append((0 if is_chat else 1, prio_num, slug, disp, is_chat))
                parsed_entries.sort(key=lambda t: (t[0], t[1], t[2].lower()))
                for _, _, slug, disp, is_chat in parsed_entries:
                    _add(slug, disp, is_chat=is_chat)
            except Exception:
                pass

        # Also check config.toml for configured model = "..."
        cfg_file = codex_home / "config.toml"
        if cfg_file.exists():
            try:
                cfg_txt = cfg_file.read_text(encoding="utf-8", errors="replace")
                m_match = re.search(r'(?m)^\s*model\s*=\s*"([^"]+)"', cfg_txt)
                if m_match:
                    _add(m_match.group(1), m_match.group(1), is_chat=True)
            except Exception:
                pass

        _add("default", "订阅默认模型 (自动)", is_chat=True)
        real_cnt = max(0, len(models) - 1)
        if real_cnt > 0:
            chat_cnt = sum(1 for m in models if m["is_chat"] and m["id"] != "default")
            return {
                "ok": True,
                "models": models,
                "message": f"已从本机 Codex 缓存拉取 {real_cnt} 个模型（其中 {chat_cnt} 个主推模型）",
                "source": "codex_cache",
            }
        if not bin_path:
            return {
                "ok": False,
                "models": [],
                "message": "未在本机检出 Codex CLI 或模型缓存，请先安装登录或手动指定路径。",
                "source": "not_installed",
            }
        return {
            "ok": True,
            "models": models,
            "message": "未找到 ~/.codex/models_cache.json（运行一次 `codex` 后会自动生成），已提供默认模型，也可手动输入模型 ID。",
            "source": "cli_default",
        }

    # claude_sub
    claude_dir = Path.home() / ".claude"
    for cfg_path in (claude_dir / "settings.json", Path.home() / ".claude.json"):
        if cfg_path.exists():
            try:
                obj = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(obj, dict):
                    m_val = str(obj.get("model") or "").strip()
                    if m_val:
                        _add(m_val, m_val, is_chat=True)
            except Exception:
                pass

    for alias_id, alias_name in (
        ("opus", "Claude Opus (订阅最新)"),
        ("sonnet", "Claude Sonnet (订阅最新)"),
        ("haiku", "Claude Haiku (订阅最新)"),
        ("default", "订阅默认模型 (自动)"),
    ):
        _add(alias_id, alias_name, is_chat=True)

    return {
        "ok": True,
        "models": models,
        "message": "已加载 Claude Code 订阅模型别名与本机配置，也可在下方手动输入任意模型 ID。",
        "source": "claude_cli",
    }


def _build_clean_subscription_env(sub_id: str, preserve_api_env: bool = False) -> Dict[str, str]:
    """Build subprocess environment ensuring subscription OAuth is preferred over stray API keys."""
    from .tools import DEPTH_ENV_VAR, current_call_depth

    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    env[DEPTH_ENV_VAR] = str(current_call_depth() + 1)
    if not preserve_api_env:
        for k in SUBSCRIPTION_SPECS.get(sub_id, {}).get("strip_env_keys", []):
            env.pop(k, None)
    return env


def _combine_prompts(system_prompt: str, user_prompt: str) -> str:
    if "<tool_call>" in (system_prompt or ""):
        guard = (
            "请勿自行执行本地 Shell 命令、不要读写本地文件；"
            "如需核验信息，请严格按下方提示输出 <tool_call> 标签由枢机代为安全执行。\n\n"
        )
    else:
        guard = "请直接用纯文本或要求的 JSON 回答，不要调用任何本地工具、不要读写文件或执行命令。\n\n"
    if system_prompt:
        return f"{guard}【角色与要求】\n{system_prompt}\n\n{user_prompt}"
    return f"{guard}{user_prompt}"


async def run_subscription_cli(
    sub_id: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    custom_binary_path: str = "",
    on_chunk: Optional[Callable[[str], Any]] = None,
    timeout_sec: float = 180.0,
) -> Tuple[str, int, Optional[str]]:
    """
    Execute a single headless prompt against an official local subscription CLI.
    Returns (content, latency_ms, error_str_or_None).
    """
    t0 = time.perf_counter()
    spec = SUBSCRIPTION_SPECS.get(sub_id)
    if not spec:
        return ("", 0, f"未知本机订阅类型: {sub_id}")

    bin_path = find_cli_binary(spec["candidates"], custom_binary_path)
    if not bin_path:
        return (
            "",
            0,
            f"本机未检测到 {spec['title']} 可执行文件。请先在本地电脑执行 `{spec['install_cmd']}`，或使用远程桥接脚本 / 网页剪贴板接力模式。",
        )

    full_prompt = _combine_prompts(system_prompt, user_prompt)
    env = _build_clean_subscription_env(sub_id)
    specific_model = (
        model.strip()
        if model and model.strip() and model.strip() not in ("default", "auto", "subscription", "codex-default", "claude-default", "agy-default")
        else ""
    )

    with tempfile.TemporaryDirectory(prefix="agora_sub_ro_") as sandbox_dir:
        if sub_id == "chatgpt_sub":
            content, err = await _invoke_codex_cli(
                bin_path, specific_model, full_prompt, sandbox_dir, env, on_chunk, timeout_sec
            )
        elif sub_id == "claude_sub":
            content, err = await _invoke_claude_cli(
                bin_path, specific_model, full_prompt, sandbox_dir, env, on_chunk, timeout_sec
            )
        else:
            content, err = await _invoke_agy_or_gemini_cli(
                bin_path, specific_model, full_prompt, sandbox_dir, env, on_chunk, timeout_sec
            )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return (content, elapsed_ms, err)


async def _run_raw_subprocess(
    cmd: List[str],
    stdin_text: Optional[str],
    cwd: str,
    env: Dict[str, str],
    on_line: Optional[Callable[[str], Any]],
    timeout_sec: float,
) -> Tuple[int, str, str]:
    exec_cmd = _wrap_windows_cmd(cmd)
    proc = await asyncio.create_subprocess_exec(
        *exec_cmd,
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
        **_subprocess_win_kwargs(),
    )

    if stdin_text is not None and proc.stdin is not None:
        proc.stdin.write(stdin_text.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

    stdout_lines: List[str] = []

    async def _read_stdout() -> None:
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            decoded = strip_ansi(raw_line.decode("utf-8", errors="replace"))
            stdout_lines.append(decoded)
            if on_line:
                res = on_line(decoded)
                if asyncio.iscoroutine(res):
                    await res

    async def _read_stderr() -> str:
        assert proc.stderr is not None
        data = await proc.stderr.read()
        return strip_ansi(data.decode("utf-8", errors="replace"))

    try:
        _, stderr_text = await asyncio.wait_for(
            asyncio.gather(_read_stdout(), _read_stderr()),
            timeout=timeout_sec,
        )
        rc = await asyncio.wait_for(proc.wait(), timeout=5.0)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return (-1, "".join(stdout_lines), f"本机订阅 CLI 响应超时 (>{int(timeout_sec)}s)")

    return (rc, "".join(stdout_lines), stderr_text)


async def _invoke_codex_cli(
    bin_path: str,
    model: str,
    prompt: str,
    cwd: str,
    env: Dict[str, str],
    on_chunk: Optional[Callable[[str], Any]],
    timeout_sec: float,
) -> Tuple[str, Optional[str]]:
    """Official OpenAI Codex CLI headless execution (`codex exec -`)."""
    cmd = [bin_path, "exec", "--skip-git-repo-check", "--sandbox", "read-only"]
    if model:
        cmd.extend(["--model", model])
    cmd.append("-")

    rc, out, err = await _run_raw_subprocess(cmd, prompt, cwd, env, on_chunk, timeout_sec)
    if rc != 0 and ("unknown" in err.lower() or "unexpected argument" in err.lower() or "unrecognized" in err.lower()):
        # Graceful fallback for older Codex CLI releases
        fallback_cmd = [bin_path, "exec"]
        if model:
            fallback_cmd.extend(["--model", model])
        fallback_cmd.append("-")
        rc, out, err = await _run_raw_subprocess(fallback_cmd, prompt, cwd, env, on_chunk, timeout_sec)

    cleaned = out.strip()
    if rc != 0 and not cleaned:
        return ("", f"Codex CLI 退出码 {rc}: {(err or out).strip()[:320]}")
    return (cleaned, None)


async def _invoke_claude_cli(
    bin_path: str,
    model: str,
    prompt: str,
    cwd: str,
    env: Dict[str, str],
    on_chunk: Optional[Callable[[str], Any]],
    timeout_sec: float,
) -> Tuple[str, Optional[str]]:
    """Official Anthropic Claude Code CLI print mode (`claude -p`)."""
    # Use stream-json when streaming callback is active, otherwise clean text format
    if on_chunk is not None:
        cmd = [bin_path, "-p", "--output-format", "stream-json", "--verbose"]
        if model:
            cmd.extend(["--model", model])

        collected_text: List[str] = []
        final_result_field: List[str] = []

        async def _handle_ndjson_line(line: str) -> None:
            s = line.strip()
            if not s:
                return
            try:
                pkt = json.loads(s)
            except json.JSONDecodeError:
                return
            ptype = pkt.get("type")
            if ptype == "assistant":
                msg = pkt.get("message") or {}
                for blk in msg.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                        txt = blk["text"]
                        collected_text.append(txt)
                        res = on_chunk(txt)
                        if asyncio.iscoroutine(res):
                            await res
            elif ptype == "content_block_delta":
                delta_txt = (pkt.get("delta") or {}).get("text") or ""
                if delta_txt:
                    collected_text.append(delta_txt)
                    res = on_chunk(delta_txt)
                    if asyncio.iscoroutine(res):
                        await res
            elif ptype == "result" and pkt.get("result"):
                final_result_field.append(str(pkt["result"]))

        rc, out, err = await _run_raw_subprocess(cmd, prompt, cwd, env, _handle_ndjson_line, timeout_sec)
        merged = (final_result_field[-1] if final_result_field else "".join(collected_text)).strip()
        if merged:
            return (merged, None)
        # Fallback to plain `-p --output-format text` if stream-json unsupported

    cmd_txt = [bin_path, "-p", "--output-format", "text"]
    if model:
        cmd_txt.extend(["--model", model])
    rc, out, err = await _run_raw_subprocess(cmd_txt, prompt, cwd, env, on_chunk, timeout_sec)
    cleaned = out.strip()
    if rc != 0 and not cleaned:
        return ("", f"Claude CLI 退出码 {rc}: {(err or out).strip()[:320]}")
    return (cleaned, None)


async def _invoke_agy_or_gemini_cli(
    bin_path: str,
    model: str,
    prompt: str,
    cwd: str,
    env: Dict[str, str],
    on_chunk: Optional[Callable[[str], Any]],
    timeout_sec: float,
) -> Tuple[str, Optional[str]]:
    """Official Google Antigravity CLI (`agy -p`) or Gemini CLI (`gemini -p`)."""
    bin_name = Path(bin_path).name.lower()
    is_agy = bin_name.startswith("agy")

    if is_agy:
        # agy ignores stdin when -p is provided; always put flags first and pass complete prompt via -p.
        cmd = [bin_path, "--output-format", "text", "--disable-slash-commands"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(["-p", prompt])
        rc, out, err = await _run_raw_subprocess(cmd, None, cwd, env, on_chunk, timeout_sec)
        low_err = (err or "").lower()
        if rc != 0 and not out.strip() and ("unknown" in low_err or "flag" in low_err or "unrecognized" in low_err):
            cmd_fb = [bin_path]
            if model:
                cmd_fb.extend(["--model", model])
            cmd_fb.extend(["-p", prompt])
            rc, out, err = await _run_raw_subprocess(cmd_fb, None, cwd, env, on_chunk, timeout_sec)
    else:
        if len(prompt) <= 6000:
            cmd = [bin_path, "-p", prompt]
            if model:
                cmd.extend(["--model", model])
            rc, out, err = await _run_raw_subprocess(cmd, None, cwd, env, on_chunk, timeout_sec)
        else:
            cmd = [bin_path, "-p", "请根据标准输入中的完整问题与要求作答："]
            if model:
                cmd.extend(["--model", model])
            rc, out, err = await _run_raw_subprocess(cmd, prompt, cwd, env, on_chunk, timeout_sec)

    cleaned = out.strip()
    if rc != 0 and not cleaned:
        cli_label = "Antigravity CLI (agy)" if is_agy else "Gemini CLI"
        return ("", f"{cli_label} 退出码 {rc}: {(err or out).strip()[:320]}")
    return (cleaned, None)
