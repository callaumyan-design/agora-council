"""Outbound Tool Runtime & MCP Client for Agora Council (v2.7.0).

Equips AI councilors with verifiable tools during deliberation:
1. Built-in zero-key safe tools:
   - `web_search`: Lightweight live web search (DuckDuckGo HTML / Instant Answer, or optional SearXNG)
   - `fetch_url`: Public web page reader with strict SSRF protection
   - `calculate`: Deterministic AST-safe math & financial calculator (zero `eval`)
   - `current_time`: Authoritative current date/time & weekday
   - `query_past_decisions`: Search local Agora Council decision archive
2. External MCP Servers (`stdio` & Streamable `http` JSON-RPC 2.0):
   - Auto-discovers tools via `initialize` -> `tools/list`
   - Forwards `tools/call` with `AGORA_COUNCIL_DEPTH` recursion guard
3. Custom HTTP Webhook Tools:
   - Declarative GET/POST tools with `{{param}}` interpolation & SSRF checks
"""

from __future__ import annotations

import ast
import asyncio
import html
import ipaddress
import json
import math
import operator
import os
import re
import shlex
import socket
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlencode, urlparse

import httpx

MAX_TOOL_OUTPUT_CHARS = 5500
DEFAULT_TOOL_TIMEOUT_SEC = 20.0

# Recursion guard environment variable shared across CLI & MCP subprocesses
DEPTH_ENV_VAR = "AGORA_COUNCIL_DEPTH"
DEPTH_HTTP_HEADER = "X-Agora-Call-Depth"


def current_call_depth() -> int:
    try:
        return max(0, int(os.environ.get(DEPTH_ENV_VAR, "0").strip() or "0"))
    except ValueError:
        return 0


def max_recursion_depth() -> int:
    try:
        return max(1, int(os.environ.get("AGORA_MAX_RECURSION_DEPTH", "1").strip() or "1"))
    except ValueError:
        return 1


# ---------------------------------------------------------------------------
# Built-in Tool Specifications
# ---------------------------------------------------------------------------

BUILTIN_TOOL_SPECS: Dict[str, Dict[str, Any]] = {
    "web_search": {
        "name": "web_search",
        "title": "联网搜索",
        "description": "检索互联网公开信息，返回相关网页标题、链接与摘要，用于核实最新数据、政策、市场行情与事实依据。关键词请保持精短（3–6 个核心词，勿堆砌长句或过严的 site: 限定）。",
        "category": "builtin",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词（支持中英文）"},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 8,
                    "default": 5,
                    "description": "最多返回结果条数（默认 5）",
                },
            },
            "required": ["query"],
        },
    },
    "fetch_url": {
        "name": "fetch_url",
        "title": "网页正文抓取",
        "description": "读取指定公开 http/https 网页的正文纯文本（自动剔除脚本与样式），用于精读文档、公告或报道。",
        "category": "builtin",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "公开网页 URL（必须以 http:// 或 https:// 开头）"},
                "max_chars": {
                    "type": "integer",
                    "minimum": 500,
                    "maximum": 12000,
                    "default": 4500,
                    "description": "最多返回字符数（默认 4500）",
                },
            },
            "required": ["url"],
        },
    },
    "calculate": {
        "name": "calculate",
        "title": "精确数学与财务计算",
        "description": (
            "执行精确的数学与金融表达式计算，杜绝心算误差。支持四则运算、乘方(^或**)、括号，"
            "以及 sqrt/pow/abs/round/min/max/log/log10/exp/compound(本金,年化率,期数)/pmt(期利率,期数,贷款本金)。"
        ),
        "category": "builtin",
        "parameters": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "数学或金融表达式，例如 'compound(300000, 0.035, 2)' 或 'pmt(0.035/12, 360, 2000000)'",
                },
            },
            "required": ["expression"],
        },
    },
    "current_time": {
        "name": "current_time",
        "title": "当前时间与日期",
        "description": "获取权威的当前日期、星期与时间戳，避免对时间节点或年份做出过时判断。",
        "category": "builtin",
        "parameters": {
            "type": "object",
            "properties": {
                "utc_offset_hours": {
                    "type": "number",
                    "default": 8,
                    "description": "相对 UTC 的时区小时偏移，中国标准时间为 8",
                },
            },
        },
    },
    "query_past_decisions": {
        "name": "query_past_decisions",
        "title": "检索历史廷议档案",
        "description": "按关键词检索本地枢机历史决策档案，复用先前已经讨论过的背景约束与核心结论。",
        "category": "builtin",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词（留空则返回最近 5 条决策摘要）"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
        },
    },
}


def default_tools_config() -> Dict[str, Any]:
    return {
        "enabled": True,
        "default_on_compose": True,
        "max_steps": 3,
        "builtin_enabled": {
            "web_search": True,
            "fetch_url": True,
            "calculate": True,
            "current_time": True,
            "query_past_decisions": True,
        },
        "searxng_url": "",
        "mcp_servers": [],
        "http_tools": [],
    }


def normalize_tools_config(raw: Any) -> Dict[str, Any]:
    cfg = default_tools_config()
    if not isinstance(raw, dict):
        return cfg
    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if "default_on_compose" in raw:
        cfg["default_on_compose"] = bool(raw["default_on_compose"])
    if "max_steps" in raw:
        try:
            cfg["max_steps"] = max(1, min(6, int(raw["max_steps"])))
        except (TypeError, ValueError):
            pass
    if isinstance(raw.get("builtin_enabled"), dict):
        for k in list(cfg["builtin_enabled"].keys()):
            if k in raw["builtin_enabled"]:
                cfg["builtin_enabled"][k] = bool(raw["builtin_enabled"][k])
    if isinstance(raw.get("searxng_url"), str):
        cfg["searxng_url"] = raw["searxng_url"].strip()
    if isinstance(raw.get("mcp_servers"), list):
        cleaned_mcp: List[Dict[str, Any]] = []
        for idx, srv in enumerate(raw["mcp_servers"]):
            if not isinstance(srv, dict):
                continue
            sid = _sanitize_tool_ident(str(srv.get("id") or srv.get("name") or f"mcp_{idx + 1}"))
            transport = str(srv.get("transport") or "stdio").strip().lower()
            if transport not in ("stdio", "http"):
                transport = "stdio"
            args_val = srv.get("args")
            if isinstance(args_val, str):
                args_list = shlex.split(args_val) if args_val.strip() else []
            elif isinstance(args_val, list):
                args_list = [str(a) for a in args_val if str(a).strip()]
            else:
                args_list = []
            cleaned_mcp.append(
                {
                    "id": sid,
                    "name": str(srv.get("name") or sid).strip(),
                    "enabled": bool(srv.get("enabled", True)),
                    "transport": transport,
                    "command": str(srv.get("command") or "").strip(),
                    "args": args_list,
                    "env": srv.get("env") if isinstance(srv.get("env"), dict) else {},
                    "url": str(srv.get("url") or "").strip(),
                    "headers": srv.get("headers") if isinstance(srv.get("headers"), dict) else {},
                    "timeout_sec": max(5, min(60, int(srv.get("timeout_sec") or 20))),
                    "cached_tools": srv.get("cached_tools") if isinstance(srv.get("cached_tools"), list) else [],
                }
            )
        cfg["mcp_servers"] = cleaned_mcp
    if isinstance(raw.get("http_tools"), list):
        cleaned_http: List[Dict[str, Any]] = []
        for idx, ht in enumerate(raw["http_tools"]):
            if not isinstance(ht, dict):
                continue
            name = _sanitize_tool_ident(str(ht.get("name") or ht.get("id") or f"http_tool_{idx + 1}"))
            method = str(ht.get("method") or "GET").strip().upper()
            if method not in ("GET", "POST"):
                method = "GET"
            params = ht.get("parameters")
            if not isinstance(params, dict):
                params = {"type": "object", "properties": {}}
            cleaned_http.append(
                {
                    "id": str(ht.get("id") or name).strip(),
                    "name": name,
                    "description": str(ht.get("description") or f"调用外部接口 {name}").strip(),
                    "enabled": bool(ht.get("enabled", True)),
                    "method": method,
                    "url": str(ht.get("url") or "").strip(),
                    "headers": ht.get("headers") if isinstance(ht.get("headers"), dict) else {},
                    "parameters": params,
                    "allow_private_network": bool(ht.get("allow_private_network", False)),
                }
            )
        cfg["http_tools"] = cleaned_http
    return cfg


def _sanitize_tool_ident(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw.strip().lower()).strip("_")
    return cleaned[:48] or "tool"


# ---------------------------------------------------------------------------
# SSRF Guard
# ---------------------------------------------------------------------------

def validate_outbound_url(url: str, allow_private: bool = False) -> Tuple[bool, str]:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, "仅允许 http:// 或 https:// 协议"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL 缺少有效主机名"
    if allow_private:
        return True, ""

    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, f"安全策略禁止访问本机地址: {host}"

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        # Let HTTP client report DNS error if unresolved; still guard direct literal IPs below
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, f"安全策略禁止访问内网或保留 IP: {host}"
        except ValueError:
            pass
        return True, ""

    for info in infos:
        addr_str = info[4][0]
        try:
            ip = ipaddress.ip_address(addr_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, f"安全策略禁止访问内网或环回地址 ({host} -> {addr_str})"
        except ValueError:
            continue
    return True, ""


# ---------------------------------------------------------------------------
# Built-in Tool Implementations
# ---------------------------------------------------------------------------

_SAFE_BINOPS: Dict[type, Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_SAFE_UNARYOPS: Dict[type, Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _fin_compound(principal: float, rate: float, periods: float) -> float:
    return float(principal) * ((1.0 + float(rate)) ** float(periods))


def _fin_pmt(rate: float, nper: float, pv: float) -> float:
    r = float(rate)
    n = float(nper)
    p = float(pv)
    if n <= 0:
        raise ValueError("期数 nper 必须大于 0")
    if abs(r) < 1e-12:
        return p / n
    factor = (1.0 + r) ** n
    return p * (r * factor) / (factor - 1.0)


_SAFE_FUNCS: Dict[str, Callable[..., float]] = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "pow": pow,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
    "compound": _fin_compound,
    "pmt": _fin_pmt,
}

_SAFE_CONSTS: Dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}


def safe_calculate(expression: str) -> str:
    expr = (expression or "").strip()
    if not expr or len(expr) > 400:
        raise ValueError("表达式为空或过长")
    # Allow user-friendly caret `^` for exponentiation and commas inside numbers? Only replace `^` -> `**`
    normalized = expr.replace("^", "**")
    tree = ast.parse(normalized, mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            key = node.id.lower()
            if key in _SAFE_CONSTS:
                return _SAFE_CONSTS[key]
            raise ValueError(f"不支持的标识符: {node.id}")
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
            return _SAFE_UNARYOPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("指数过大，已拒绝计算")
            return _SAFE_BINOPS[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fname = node.func.id.lower()
            if fname not in _SAFE_FUNCS:
                raise ValueError(f"不支持的函数: {node.func.id}")
            if node.keywords:
                raise ValueError("请使用位置参数调用数学函数")
            args = [_eval(a) for a in node.args]
            return float(_SAFE_FUNCS[fname](*args))
        raise ValueError(f"表达式包含不允许的语法节点: {type(node).__name__}")

    val = _eval(tree)
    if math.isnan(val) or math.isinf(val):
        raise ValueError("计算结果非有限实数")
    formatted = f"{val:,.6f}".rstrip("0").rstrip(".") if abs(val) >= 1 else f"{val:.8f}".rstrip("0").rstrip(".")
    return f"{expr} = {formatted} (精确值: {val:.10g})"


def _html_to_text(raw_html: str) -> Tuple[str, str]:
    title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
    title = html.unescape(re.sub(r"\s+", " ", title_match.group(1))).strip() if title_match else ""
    cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return title, text


def _simplify_search_query(raw: str) -> str:
    cleaned = re.sub(r"\bsite:\S+", " ", raw or "", flags=re.IGNORECASE)
    cleaned = re.sub(r'["\'“”()（）\[\]【】]', " ", cleaned)
    parts = [p for p in cleaned.split() if p]
    if len(parts) <= 6:
        return " ".join(parts)
    return " ".join(parts[:6])


async def _run_web_search_once(client: httpx.AsyncClient, q: str, limit: int, searxng_url: str) -> Tuple[List[Dict[str, str]], str]:
    # 1. Optional user-configured SearXNG instance
    if searxng_url:
        ok, _ = validate_outbound_url(searxng_url, allow_private=True)
        if ok:
            try:
                resp = await client.get(
                    f"{searxng_url.rstrip('/')}/search",
                    params={"q": q, "format": "json"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    rows = (data.get("results") or [])[:limit]
                    if rows:
                        lines = [f"搜索结果（SearXNG · {q}）："]
                        for i, r in enumerate(rows, 1):
                            lines.append(
                                f"{i}. **{r.get('title', '')}**\n   URL: {r.get('url', '')}\n   摘要: {str(r.get('content', ''))[:260]}"
                            )
                        return rows, "\n".join(lines)
            except Exception:
                pass

    # 2. DuckDuckGo HTML endpoint (zero-key)
    results: List[Dict[str, str]] = []
    try:
        resp = await client.get("https://html.duckduckgo.com/html/", params={"q": q})
        if resp.status_code == 200 and resp.text:
            link_matches = re.findall(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                resp.text,
                flags=re.IGNORECASE | re.DOTALL,
            )
            snip_matches = re.findall(
                r'class="result__snippet"[^>]*>(.*?)</(?:a|div|span)>',
                resp.text,
                flags=re.IGNORECASE | re.DOTALL,
            )
            for idx, (href, raw_title) in enumerate(link_matches[:limit]):
                title = html.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
                snip = (
                    html.unescape(re.sub(r"<[^>]+>", "", snip_matches[idx])).strip()
                    if idx < len(snip_matches)
                    else ""
                )
                if title:
                    results.append({"title": title, "url": html.unescape(href), "snippet": snip[:280]})
    except Exception:
        pass

    # 3. Fallback: DuckDuckGo Instant Answer API
    if not results:
        try:
            resp = await client.get(
                "https://api.duckduckgo.com/",
                params={"q": q, "format": "json", "no_html": "1", "skip_disambig": "1"},
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("AbstractText"):
                    results.append(
                        {
                            "title": data.get("Heading") or q,
                            "url": data.get("AbstractURL") or "",
                            "snippet": str(data.get("AbstractText"))[:400],
                        }
                    )
                for topic in (data.get("RelatedTopics") or [])[:limit]:
                    if isinstance(topic, dict) and topic.get("Text"):
                        results.append(
                            {
                                "title": str(topic.get("Text"))[:80],
                                "url": str(topic.get("FirstURL") or ""),
                                "snippet": str(topic.get("Text"))[:260],
                            }
                        )
                    if len(results) >= limit:
                        break
        except Exception:
            pass

    if not results:
        return [], ""
    lines = [f"联网搜索结果（关键词：{q}）："]
    for i, item in enumerate(results[:limit], 1):
        lines.append(f"{i}. **{item['title']}**\n   URL: {item['url']}\n   摘要: {item['snippet']}")
    return results, "\n".join(lines)[:MAX_TOOL_OUTPUT_CHARS]


async def _run_web_search(query: str, max_results: int = 5, searxng_url: str = "") -> str:
    q = (query or "").strip()
    if not q:
        raise ValueError("搜索关键词不能为空")
    limit = max(1, min(8, int(max_results or 5)))

    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; AgoraCouncil/2.7; +https://github.com/callaumyan-design/agora-council)",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
        rows, text = await _run_web_search_once(client, q, limit, searxng_url)
        if rows:
            return text
        simplified = _simplify_search_query(q)
        if simplified and simplified.lower() != q.lower():
            rows2, text2 = await _run_web_search_once(client, simplified, limit, searxng_url)
            if rows2:
                return f"（原词“{q}”无命中，已自动精简为“{simplified}”重试）\n{text2}"[:MAX_TOOL_OUTPUT_CHARS]

    return f"未检索到与「{q}」直接匹配的公开网页结果（可能受当前网络环境限制或关键词过于冷门）。"


async def _run_fetch_url(url: str, max_chars: int = 4500) -> str:
    ok, reason = validate_outbound_url(url, allow_private=False)
    if not ok:
        raise ValueError(reason)
    cap = max(500, min(12000, int(max_chars or 4500)))
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; AgoraCouncil/2.7)",
        "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.5",
    }
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
        resp = await client.get(url)
        # Re-validate final redirected URL against SSRF
        final_ok, final_reason = validate_outbound_url(str(resp.url), allow_private=False)
        if not final_ok:
            raise ValueError(f"重定向目标被拦截: {final_reason}")
        if resp.status_code >= 400:
            raise ValueError(f"HTTP {resp.status_code}: 无法读取目标页面")
        ctype = (resp.headers.get("content-type") or "").lower()
        body = resp.text[:150000]
        if "html" in ctype:
            title, text = _html_to_text(body)
            header = f"网页标题：{title}\n来源：{resp.url}\n\n" if title else f"来源：{resp.url}\n\n"
            return (header + text)[:cap]
        return f"来源：{resp.url}\n\n{body}"[:cap]


def _run_current_time(utc_offset_hours: float = 8.0) -> str:
    offset = max(-12.0, min(14.0, float(utc_offset_hours if utc_offset_hours is not None else 8.0)))
    tz = timezone(timedelta(hours=offset))
    now = datetime.now(tz)
    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    sign = "+" if offset >= 0 else ""
    return (
        f"当前时间：{now.strftime('%Y-%m-%d %H:%M:%S')}（{weekdays[now.weekday()]}，UTC{sign}{offset:g}）\n"
        f"ISO 8601：{now.isoformat()}"
    )


def _run_query_past_decisions(storage: Any, query: str = "", limit: int = 5) -> str:
    if storage is None:
        return "当前未连接历史档案存储。"
    q = (query or "").strip().lower()
    cap = max(1, min(10, int(limit or 5)))
    rows = storage.list_sessions(limit=50)
    matched = []
    for r in rows:
        hay = f"{r.get('title', '')} {r.get('question', '')}".lower()
        if not q or all(tok in hay for tok in q.split()):
            matched.append(r)
        if len(matched) >= cap:
            break
    if not matched:
        return f"历史档案中未找到与「{query}」相关的决策记录。"
    lines = [f"检索到 {len(matched)} 条相关历史决策档案："]
    for idx, r in enumerate(matched, 1):
        sess = storage.get_session(r["session_id"]) or {}
        syn = ((sess.get("synthesis") or {}).get("content") or "")[:320].replace("\n", " ")
        lines.append(
            f"{idx}. [{r['session_id']}] {r.get('question', '')[:80]}（{r.get('created_at', '')[:10]} · 共识度 {r.get('consensus_index', 0)}%）\n"
            f"   结论摘录：{syn or '暂无摘要'}"
        )
    return "\n".join(lines)[:MAX_TOOL_OUTPUT_CHARS]


# ---------------------------------------------------------------------------
# Custom HTTP Webhook Tool Runner
# ---------------------------------------------------------------------------

async def _run_http_tool(spec: Dict[str, Any], args: Dict[str, Any]) -> str:
    raw_url = str(spec.get("url") or "").strip()
    if not raw_url:
        raise ValueError("HTTP 工具缺少目标 URL")

    # Interpolate {{param}} placeholders safely
    def _sub(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        val = args.get(key, "")
        return quote_plus(str(val))

    final_url = re.sub(r"\{\{([^}]+)\}\}", _sub, raw_url)
    ok, reason = validate_outbound_url(final_url, allow_private=bool(spec.get("allow_private_network", False)))
    if not ok:
        raise ValueError(reason)

    method = str(spec.get("method") or "GET").upper()
    headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
    headers.setdefault("User-Agent", "AgoraCouncil/2.7")

    async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
        if method == "GET":
            # Append unused params as query string if URL had no template placeholders
            if "{{" not in raw_url and args:
                sep = "&" if "?" in final_url else "?"
                final_url = f"{final_url}{sep}{urlencode({k: str(v) for k, v in args.items()})}"
            resp = await client.get(final_url, headers=headers)
        else:
            headers.setdefault("Content-Type", "application/json")
            resp = await client.post(final_url, headers=headers, json=args or {})

    if resp.status_code >= 400:
        raise ValueError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.text[:MAX_TOOL_OUTPUT_CHARS]


# ---------------------------------------------------------------------------
# External MCP Client (stdio & Streamable HTTP JSON-RPC 2.0)
# ---------------------------------------------------------------------------

def _extract_mcp_content_text(result: Any) -> str:
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text" and item.get("text"):
                        parts.append(str(item["text"]))
                    elif item.get("text"):
                        parts.append(str(item["text"]))
                    else:
                        parts.append(json.dumps(item, ensure_ascii=False))
                else:
                    parts.append(str(item))
            text = "\n".join(parts).strip()
            if result.get("isError"):
                raise ValueError(text or "外部 MCP 工具返回错误")
            return text
        if "structuredContent" in result:
            return json.dumps(result["structuredContent"], ensure_ascii=False, indent=2)
    return json.dumps(result, ensure_ascii=False)


async def _mcp_stdio_rpc_session(
    server_cfg: Dict[str, Any],
    rpc_method: str,
    rpc_params: Dict[str, Any],
) -> Any:
    cmd = str(server_cfg.get("command") or "").strip()
    if not cmd:
        raise ValueError("stdio MCP 服务器缺少 command 配置")
    args = [str(a) for a in (server_cfg.get("args") or [])]
    timeout_sec = float(server_cfg.get("timeout_sec") or DEFAULT_TOOL_TIMEOUT_SEC)

    env = dict(os.environ)
    for k, v in (server_cfg.get("env") or {}).items():
        env[str(k)] = str(v)
    env[DEPTH_ENV_VAR] = str(current_call_depth() + 1)

    proc = await asyncio.create_subprocess_exec(
        cmd,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )

    async def _send(obj: Dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        await proc.stdin.drain()

    async def _recv_for_id(expected_id: int) -> Dict[str, Any]:
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                stderr_data = b""
                if proc.stderr is not None:
                    try:
                        stderr_data = await asyncio.wait_for(proc.stderr.read(), timeout=1.0)
                    except Exception:
                        pass
                err_txt = stderr_data.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"MCP 子进程提前退出{': ' + err_txt[:300] if err_txt else ''}")
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("id") == expected_id:
                return msg

    try:
        async def _exchange() -> Any:
            await _send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "agora-council-client", "version": "2.7.0"},
                    },
                }
            )
            init_resp = await _recv_for_id(1)
            if "error" in init_resp:
                raise RuntimeError(str(init_resp["error"].get("message", init_resp["error"])))
            await _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            await _send({"jsonrpc": "2.0", "id": 2, "method": rpc_method, "params": rpc_params})
            call_resp = await _recv_for_id(2)
            if "error" in call_resp:
                err_obj = call_resp["error"]
                raise RuntimeError(str(err_obj.get("message", err_obj) if isinstance(err_obj, dict) else err_obj))
            return call_resp.get("result")

        return await asyncio.wait_for(_exchange(), timeout=timeout_sec)
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                proc.kill()


async def _mcp_http_rpc_call(
    server_cfg: Dict[str, Any],
    rpc_method: str,
    rpc_params: Dict[str, Any],
) -> Any:
    url = str(server_cfg.get("url") or "").strip()
    if not url:
        raise ValueError("HTTP MCP 服务器缺少 url 配置")
    ok, reason = validate_outbound_url(url, allow_private=True)
    if not ok:
        raise ValueError(reason)

    timeout_sec = float(server_cfg.get("timeout_sec") or DEFAULT_TOOL_TIMEOUT_SEC)
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        DEPTH_HTTP_HEADER: str(current_call_depth() + 1),
    }
    for k, v in (server_cfg.get("headers") or {}).items():
        headers[str(k)] = str(v)

    def _parse_rpc_response(resp: httpx.Response) -> Dict[str, Any]:
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype:
            for raw_line in resp.text.splitlines():
                if raw_line.startswith("data:"):
                    piece = raw_line[5:].strip()
                    if not piece or piece == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(piece)
                        if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                            return parsed
                    except json.JSONDecodeError:
                        continue
            raise RuntimeError("HTTP MCP SSE 响应中未找到有效 JSON-RPC 结果")
        return resp.json()

    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True) as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agora-council-client", "version": "2.7.0"},
            },
        }
        r_init = await client.post(url, headers=headers, json=init_payload)
        if r_init.status_code >= 400:
            raise RuntimeError(f"HTTP MCP initialize 失败 ({r_init.status_code}): {r_init.text[:240]}")
        sid = r_init.headers.get("Mcp-Session-Id") or r_init.headers.get("mcp-session-id")
        if sid:
            headers["Mcp-Session-Id"] = sid

        call_payload = {"jsonrpc": "2.0", "id": 2, "method": rpc_method, "params": rpc_params}
        r_call = await client.post(url, headers=headers, json=call_payload)
        if r_call.status_code >= 400:
            raise RuntimeError(f"HTTP MCP {rpc_method} 失败 ({r_call.status_code}): {r_call.text[:240]}")
        data = _parse_rpc_response(r_call)
        if "error" in data:
            err_obj = data["error"]
            raise RuntimeError(str(err_obj.get("message", err_obj) if isinstance(err_obj, dict) else err_obj))
        return data.get("result")


async def discover_mcp_server_tools(server_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Connect to an external stdio/HTTP MCP server and discover its exported tool schemas."""
    t0 = time.perf_counter()
    transport = str(server_cfg.get("transport") or "stdio").lower()
    try:
        if transport == "http":
            res = await _mcp_http_rpc_call(server_cfg, "tools/list", {})
        else:
            res = await _mcp_stdio_rpc_session(server_cfg, "tools/list", {})
        raw_tools = (res or {}).get("tools") if isinstance(res, dict) else []
        tools: List[Dict[str, Any]] = []
        for t in raw_tools or []:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            tools.append(
                {
                    "name": str(t["name"]),
                    "description": str(t.get("description") or ""),
                    "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
                }
            )
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "tools": tools,
            "message": f"成功发现 {len(tools)} 个外部 MCP 工具",
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "tools": [],
            "message": f"{type(exc).__name__}: {exc}",
        }


# ---------------------------------------------------------------------------
# Unified ToolRegistry (used during Deliberation & Settings Testing)
# ---------------------------------------------------------------------------

class ToolRegistry:
    """Aggregates built-in, custom HTTP, and external MCP tools into one executable catalog."""

    def __init__(self, tools_config: Dict[str, Any], storage: Any = None) -> None:
        self.cfg = normalize_tools_config(tools_config)
        self.storage = storage
        self.tools: Dict[str, Dict[str, Any]] = {}
        self._mcp_routes: Dict[str, Tuple[Dict[str, Any], str]] = {}
        self._http_routes: Dict[str, Dict[str, Any]] = {}
        self._loaded_mcp = False
        self._load_static_tools()

    def _load_static_tools(self) -> None:
        builtin_flags = self.cfg.get("builtin_enabled") or {}
        for name, spec in BUILTIN_TOOL_SPECS.items():
            if builtin_flags.get(name, True):
                self.tools[name] = {
                    "name": name,
                    "title": spec["title"],
                    "description": spec["description"],
                    "category": "builtin",
                    "parameters": spec["parameters"],
                }
        for ht in self.cfg.get("http_tools") or []:
            if not ht.get("enabled", True) or not ht.get("url"):
                continue
            tname = _sanitize_tool_ident(ht["name"])
            if tname in self.tools:
                tname = f"http_{tname}"
            self._http_routes[tname] = ht
            self.tools[tname] = {
                "name": tname,
                "title": ht.get("name") or tname,
                "description": ht.get("description") or f"外部 HTTP 工具 {tname}",
                "category": "http",
                "parameters": ht.get("parameters") or {"type": "object", "properties": {}},
            }

    async def load_mcp_tools(self, force_refresh: bool = False) -> None:
        """Register enabled external MCP servers' tools (using cached schema or live discovery)."""
        if self._loaded_mcp and not force_refresh:
            return
        self._loaded_mcp = True

        servers = [s for s in (self.cfg.get("mcp_servers") or []) if s.get("enabled", True)]
        if not servers:
            return

        async def _load_one(srv: Dict[str, Any]) -> None:
            cached = srv.get("cached_tools") or []
            discovered = cached
            if force_refresh or not discovered:
                res = await discover_mcp_server_tools(srv)
                if res.get("ok"):
                    discovered = res.get("tools") or []
            sid = _sanitize_tool_ident(srv.get("id") or srv.get("name") or "mcp")
            for t in discovered:
                orig_name = str(t.get("name") or "").strip()
                if not orig_name:
                    continue
                full_name = f"mcp__{sid}__{_sanitize_tool_ident(orig_name)}"
                self._mcp_routes[full_name] = (srv, orig_name)
                self.tools[full_name] = {
                    "name": full_name,
                    "title": f"[{srv.get('name', sid)}] {orig_name}",
                    "description": str(t.get("description") or f"外部 MCP 工具 {orig_name}"),
                    "category": "mcp",
                    "server_id": sid,
                    "original_name": orig_name,
                    "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                }

        await asyncio.gather(*[_load_one(s) for s in servers], return_exceptions=True)

    def filter_allowed(self, allowed_names: Optional[List[str]]) -> None:
        if not allowed_names:
            return
        allow_set = {a.strip() for a in allowed_names if a and a.strip()}
        if not allow_set:
            return
        self.tools = {k: v for k, v in self.tools.items() if k in allow_set}

    def list_tools(self) -> List[Dict[str, Any]]:
        return list(self.tools.values())

    def to_openai_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in self.tools.values()
        ]

    def to_anthropic_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in self.tools.values()
        ]

    def to_prompt_instructions(self) -> str:
        """Concise universal tool protocol for local subscription CLIs & non-native models."""
        if not self.tools:
            return ""
        lines = [
            "【可自主调用的核验工具】当你需要核实最新事实、查阅网页、计算精确数字或检索外部服务时，可输出一个或多个如下格式的标签：",
            '<tool_call>{"name": "工具名", "arguments": {参数JSON}}</tool_call>',
            "若输出了 <tool_call>，系统会自动执行并将结果回传给你再完成最终回答；若无需查证，请直接输出最终正文，不要输出该标签。",
            "当前可用工具清单：",
        ]
        for t in self.tools.values():
            props = (t.get("parameters") or {}).get("properties") or {}
            req = set((t.get("parameters") or {}).get("required") or [])
            p_desc = ", ".join(
                f"{k}{'*' if k in req else ''}" for k in props.keys()
            )
            lines.append(f"- `{t['name']}({p_desc})`：{t['description']}")
        return "\n".join(lines)

    async def execute(self, name: str, arguments: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        if isinstance(arguments, str):
            try:
                args = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                args = {}
        elif isinstance(arguments, dict):
            args = arguments
        else:
            args = {}

        if name not in self.tools:
            return {
                "ok": False,
                "tool_name": name,
                "output": f"未知或未启用的工具: {name}",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

        try:
            if name == "web_search":
                out = await _run_web_search(
                    query=str(args.get("query", "")),
                    max_results=int(args.get("max_results", 5) or 5),
                    searxng_url=str(self.cfg.get("searxng_url") or ""),
                )
            elif name == "fetch_url":
                out = await _run_fetch_url(
                    url=str(args.get("url", "")),
                    max_chars=int(args.get("max_chars", 4500) or 4500),
                )
            elif name == "calculate":
                out = safe_calculate(str(args.get("expression", "")))
            elif name == "current_time":
                out = _run_current_time(float(args.get("utc_offset_hours", 8.0) or 8.0))
            elif name == "query_past_decisions":
                out = _run_query_past_decisions(
                    self.storage,
                    query=str(args.get("query", "")),
                    limit=int(args.get("limit", 5) or 5),
                )
            elif name in self._http_routes:
                out = await _run_http_tool(self._http_routes[name], args)
            elif name in self._mcp_routes:
                srv_cfg, orig_name = self._mcp_routes[name]
                if str(srv_cfg.get("transport") or "stdio").lower() == "http":
                    res = await _mcp_http_rpc_call(srv_cfg, "tools/call", {"name": orig_name, "arguments": args})
                else:
                    res = await _mcp_stdio_rpc_session(srv_cfg, "tools/call", {"name": orig_name, "arguments": args})
                out = _extract_mcp_content_text(res)[:MAX_TOOL_OUTPUT_CHARS]
            else:
                raise ValueError(f"工具路由缺失: {name}")

            return {
                "ok": True,
                "tool_name": name,
                "output": out[:MAX_TOOL_OUTPUT_CHARS],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "ok": False,
                "tool_name": name,
                "output": f"工具执行失败: {exc}",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }


# ---------------------------------------------------------------------------
# Universal `<tool_call>` Tag Parser & Stripper
# ---------------------------------------------------------------------------

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL | re.IGNORECASE)


def parse_inline_tool_calls(text: str) -> List[Dict[str, Any]]:
    """Extract structured tool call requests from `<tool_call>{...}</tool_call>` blocks."""
    calls: List[Dict[str, Any]] = []
    for match in _TOOL_CALL_RE.finditer(text or ""):
        raw_json = match.group(1).strip()
        try:
            obj = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("name"):
            calls.append(
                {
                    "name": str(obj["name"]).strip(),
                    "arguments": obj.get("arguments") if isinstance(obj.get("arguments"), dict) else {},
                }
            )
    return calls


def strip_inline_tool_calls(text: str) -> str:
    return _TOOL_CALL_RE.sub("", text or "").strip()
