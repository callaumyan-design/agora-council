"""Token usage accounting, multi-vendor price book, live USD/CNY FX cache, and account balance queries.

Modeled after `dshx-token-cost` with AgoraCouncil multi-provider API & local subscription support.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .local_cli import SUBSCRIPTION_SPECS, find_cli_binary
from .presets import PROVIDER_CATALOG
from .providers import estimate_text_tokens

PRICES_AS_OF = "2026-12-08"
DEFAULT_COST_DAYS = 30
MAX_COST_DAYS = 365
FALLBACK_USD_CNY = 7.1
RATE_CACHE_TTL_MS = 24 * 60 * 60 * 1000
BALANCE_CACHE_TTL_SEC = 120.0


def classify_billing_mode(provider: str) -> str:
    p = (provider or "").strip().lower()
    if p in ("demo", "error", ""):
        return "demo"
    if p == "ollama":
        return "local_free"
    if p in ("chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay"):
        return "subscription"
    return "api"


@dataclass(frozen=True)
class PriceRuleDef:
    match: str
    label: str
    native_currency: str  # "USD" or "CNY"
    input: float
    output: float
    cache_read: float = 0.0
    cache_write: float = 0.0


@dataclass(frozen=True)
class ResolvedPrice:
    label: str
    priced: bool
    native_currency: str
    input_per_m: float = 0.0
    output_per_m: float = 0.0
    cache_read_per_m: float = 0.0
    cache_write_per_m: float = 0.0


def _usd(match: str, label: str, inp: float, out: float, cr: float = 0.0, cw: float = 0.0) -> PriceRuleDef:
    return PriceRuleDef(match, label, "USD", inp, out, cr, cw)


def _cny(match: str, label: str, inp: float, out: float, cr: float = 0.0, cw: float = 0.0) -> PriceRuleDef:
    return PriceRuleDef(match, label, "CNY", inp, out, cr, cw)


PRICE_RULES: List[PriceRuleDef] = [
    # OpenAI / Codex 2025-2026
    _usd("gpt-6.2-astra", "gpt-6.2-astra", 10, 50, 1.0, 0),
    _usd("gpt-6.1-astra", "gpt-6.1-astra", 10, 50, 1.0, 0),
    _usd("gpt-6-astra", "gpt-6-astra", 10, 50, 1.0, 0),
    _usd("gpt-6.2-sol", "gpt-6.2-sol", 2.0, 10.0, 0.20, 0),
    _usd("gpt-6.1-sol", "gpt-6.1-sol", 2.0, 10.0, 0.20, 0),
    _usd("gpt-6-sol", "gpt-6-sol", 2.0, 10.0, 0.20, 0),
    _usd("gpt-6.1-terra", "gpt-6.1-terra", 2.5, 12.0, 0.25, 0),
    _usd("gpt-6-terra", "gpt-6-terra", 2.5, 12.0, 0.25, 0),
    _usd("gpt-5.6-terra", "gpt-5.6-terra", 2.5, 12.0, 0.25, 0),
    _usd("gpt-6-luna", "gpt-6-luna", 0.15, 0.60, 0.015, 0),
    _usd("gpt-5-luna", "gpt-5-luna", 0.15, 0.60, 0.015, 0),
    _usd("gpt-5.4-pro", "gpt-5.4-pro", 30, 180, 3.0, 0),
    _usd("gpt-5.4-mini", "gpt-5.4-mini", 0.75, 4.50, 0.075, 0),
    _usd("gpt-5.4-nano", "gpt-5.4-nano", 0.20, 1.25, 0.02, 0),
    _usd("gpt-5.4", "gpt-5.4", 2.50, 15.0, 0.25, 0),
    _usd("gpt-5.3-codex", "gpt-5.3-codex", 1.75, 14.0, 0.175, 0),
    _usd("gpt-5.2-codex", "gpt-5.2-codex", 1.75, 14.0, 0.175, 0),
    _usd("gpt-5.2-pro", "gpt-5.2-pro", 21, 168, 2.1, 0),
    _usd("gpt-5.2", "gpt-5.2", 1.75, 14.0, 0.175, 0),
    _usd("gpt-5.1", "gpt-5.1", 1.75, 14.0, 0.175, 0),
    _usd("gpt-5-pro", "gpt-5-pro", 15, 120, 1.5, 0),
    _usd("gpt-5-mini", "gpt-5-mini", 0.25, 2.0, 0.025, 0),
    _usd("gpt-5-nano", "gpt-5-nano", 0.05, 0.40, 0.005, 0),
    _usd("gpt-5", "gpt-5", 1.25, 10.0, 0.125, 0),
    _usd("gpt-4.1-mini", "gpt-4.1-mini", 0.40, 1.60, 0.10, 0),
    _usd("gpt-4.1-nano", "gpt-4.1-nano", 0.10, 0.40, 0.025, 0),
    _usd("gpt-4.1", "gpt-4.1", 2.0, 8.0, 0.50, 0),
    _usd("gpt-4o-mini", "gpt-4o-mini", 0.15, 0.60, 0.075, 0),
    _usd("gpt-4o", "gpt-4o", 2.50, 10.0, 1.25, 0),
    _usd("o3-pro", "o3-pro", 20, 80, 0, 0),
    _usd("o3-mini", "o3-mini", 1.10, 4.40, 0.55, 0),
    _usd("o3", "o3", 2.0, 8.0, 0.50, 0),
    _usd("o4-mini", "o4-mini", 1.10, 4.40, 0.275, 0),
    _usd("o1", "o1", 15, 60, 7.50, 0),
    # Anthropic Claude
    _usd("claude-opus-5", "claude-opus-5.5", 5, 25, 0.50, 6.25),
    _usd("claude-5-5-opus", "claude-opus-5.5", 5, 25, 0.50, 6.25),
    _usd("claude-opus-4-6", "claude-opus-4.6", 5, 25, 0.50, 6.25),
    _usd("claude-opus-4.6", "claude-opus-4.6", 5, 25, 0.50, 6.25),
    _usd("claude-opus-4-5", "claude-opus-4.5", 5, 25, 0.50, 6.25),
    _usd("claude-opus-4", "claude-opus-4", 15, 75, 1.50, 18.75),
    _usd("claude-sonnet-5", "claude-sonnet-5.5", 3, 15, 0.30, 3.75),
    _usd("claude-5-5-sonnet", "claude-sonnet-5.5", 3, 15, 0.30, 3.75),
    _usd("claude-sonnet-4", "claude-sonnet-4", 3, 15, 0.30, 3.75),
    _usd("claude-3-7-sonnet", "claude-3.7-sonnet", 3, 15, 0.30, 3.75),
    _usd("claude-3-5-sonnet", "claude-3.5-sonnet", 3, 15, 0.30, 3.75),
    _usd("claude-haiku-5", "claude-haiku-5.5", 1.0, 5.0, 0.10, 1.25),
    _usd("claude-5-5-haiku", "claude-haiku-5.5", 1.0, 5.0, 0.10, 1.25),
    _usd("claude-haiku-4", "claude-haiku-4.5", 1.0, 5.0, 0.10, 1.25),
    _usd("claude-3-5-haiku", "claude-3.5-haiku", 0.80, 4.0, 0.08, 1.0),
    _usd("claude-opus", "claude-opus", 5, 25, 0.50, 6.25),
    _usd("claude-sonnet", "claude-sonnet", 3, 15, 0.30, 3.75),
    _usd("claude-haiku", "claude-haiku", 1.0, 5.0, 0.10, 1.25),
    # Google Gemini / Antigravity
    _usd("gemini-4-neon", "gemini-4-neon", 2.50, 15.0, 0.25, 0),
    _usd("gemini-4-carbon", "gemini-4-carbon", 1.25, 10.0, 0.125, 0),
    _usd("gemini-4-hydrogen", "gemini-4-hydrogen", 0.30, 2.50, 0.03, 0),
    _usd("gemini-pro-orchestrator", "gemini-pro-orchestrator", 2.0, 12.0, 0.20, 0),
    _usd("gemini-3.1-pro", "gemini-3.1-pro", 2.0, 12.0, 0.20, 0),
    _usd("gemini-3-pro", "gemini-3-pro", 2.0, 12.0, 0.20, 0),
    _usd("gemini-3.1-flash-lite", "gemini-3.1-flash-lite", 0.25, 1.50, 0.025, 0),
    _usd("gemini-3-flash", "gemini-3-flash", 0.50, 3.0, 0.05, 0),
    _usd("gemini-2.5-pro", "gemini-2.5-pro", 1.25, 10.0, 0.125, 0),
    _usd("gemini-2.5-flash-lite", "gemini-2.5-flash-lite", 0.10, 0.40, 0.01, 0),
    _usd("gemini-2.5-flash", "gemini-2.5-flash", 0.30, 2.50, 0.03, 0),
    _usd("gemini-2.0-flash", "gemini-2.0-flash", 0.10, 0.40, 0.025, 0),
    # Qwen / DashScope (CNY-native)
    _cny("qwen4-max", "qwen4-max", 2.4, 9.6, 0.24, 0),
    _cny("qwen3-max", "qwen3-max", 2.4, 9.6, 0.24, 0),
    _cny("qwen-max", "qwen-max", 2.4, 9.6, 0.24, 0),
    _cny("qwen4-plus", "qwen4-plus", 0.8, 2.0, 0.08, 0),
    _cny("qwen3.5-plus", "qwen3.5-plus", 0.8, 2.0, 0.08, 0),
    _cny("qwen3-plus", "qwen3-plus", 0.8, 2.0, 0.08, 0),
    _cny("qwen-plus", "qwen-plus", 0.8, 2.0, 0.08, 0),
    _cny("qwen-flash", "qwen-flash", 0.3, 0.6, 0.03, 0),
    _cny("qwen3-flash", "qwen3-flash", 0.3, 0.6, 0.03, 0),
    _cny("qwen-turbo", "qwen-turbo", 0.3, 0.6, 0.03, 0),
    _cny("qwq", "qwq", 2.0, 6.0, 0.20, 0),
    _cny("qwen3-235b", "qwen3-235b", 2.0, 6.0, 0.20, 0),
    _cny("qwen3-coder", "qwen3-coder", 2.0, 6.0, 0.20, 0),
    _cny("qwen2.5-72b", "qwen2.5-72b", 2.0, 6.0, 0.20, 0),
    _cny("qwen", "qwen", 0.8, 2.0, 0.08, 0),
    # DeepSeek (CNY-native)
    _cny("deepseek-v4", "deepseek-v4", 2.0, 3.0, 0.20, 0),
    _cny("deepseek-reasoner", "deepseek-reasoner", 2.0, 3.0, 0.20, 0),
    _cny("deepseek-r1", "deepseek-r1", 2.0, 3.0, 0.20, 0),
    _cny("deepseek-v3", "deepseek-v3", 2.0, 3.0, 0.20, 0),
    _cny("deepseek-chat", "deepseek-chat", 2.0, 3.0, 0.20, 0),
    _cny("deepseek", "deepseek", 2.0, 3.0, 0.20, 0),
    # Moonshot Kimi (CNY-native)
    _cny("kimi-k3", "kimi-k3", 4.0, 16.0, 1.0, 0),
    _cny("kimi-k2", "kimi-k2", 4.0, 16.0, 1.0, 0),
    _cny("moonshot-v1-128k", "moonshot-v1-128k", 60, 60, 0, 0),
    _cny("moonshot-v1-32k", "moonshot-v1-32k", 24, 24, 0, 0),
    _cny("moonshot", "moonshot", 12, 12, 0, 0),
    _cny("kimi", "kimi", 12, 12, 0, 0),
    # Zhipu GLM (CNY-native)
    _cny("glm-5", "glm-5", 4.0, 16.0, 0.8, 0),
    _cny("glm-4.7", "glm-4.7", 4.0, 16.0, 0.8, 0),
    _cny("glm-4.5-air", "glm-4.5-air", 0.8, 2.0, 0.16, 0),
    _cny("glm-4-air", "glm-4-air", 0.8, 2.0, 0.16, 0),
    _cny("glm-4-flash", "glm-4-flash", 0.1, 0.1, 0, 0),
    _cny("glm", "glm", 5.0, 15.0, 1.0, 0),
    # xAI Grok (USD)
    _usd("grok-4.1-fast", "grok-4.1-fast", 0.20, 0.50, 0.05, 0),
    _usd("grok-4-fast", "grok-4-fast", 0.20, 0.50, 0.05, 0),
    _usd("grok-4", "grok-4", 3.0, 15.0, 0.75, 0),
    _usd("grok-3-mini", "grok-3-mini", 0.30, 0.50, 0.075, 0),
    _usd("grok-3", "grok-3", 3.0, 15.0, 0.75, 0),
]

_KNOWN_VENDOR_PREFIXES = (
    "openai/",
    "anthropic/",
    "google/",
    "deepseek/",
    "deepseek-ai/",
    "qwen/",
    "meta-llama/",
    "x-ai/",
    "moonshotai/",
    "z-ai/",
    "thudm/",
    "zhipuai/",
)


def _is_valid_rate(rate: Any) -> bool:
    return isinstance(rate, (int, float)) and not isinstance(rate, bool) and math.isfinite(rate) and 2.0 <= rate <= 20.0


def _normalize_model_id(model: str) -> str:
    s = (model or "").strip().lower()
    for p in _KNOWN_VENDOR_PREFIXES:
        if s.startswith(p):
            s = s[len(p) :]
            break
    return s.strip()


def resolve_model_price(provider: str, model: str, usd_to_cny: float = FALLBACK_USD_CNY) -> ResolvedPrice:
    if not _is_valid_rate(usd_to_cny):
        usd_to_cny = FALLBACK_USD_CNY
    prov = (provider or "").strip().lower()
    raw_model = (model or "").strip()
    norm = _normalize_model_id(raw_model)

    if prov == "ollama" or norm.endswith(":free"):
        return ResolvedPrice(label=raw_model or "ollama", priced=True, native_currency="USD")

    if norm in ("", "default", "auto"):
        if prov == "chatgpt_sub":
            return ResolvedPrice("gpt-5.2 (Codex 默认)", True, "USD", 1.75, 14.0, 0.175, 0.0)
        if prov == "claude_sub":
            return ResolvedPrice("claude-sonnet-4 (Claude 默认)", True, "USD", 3.0, 15.0, 0.30, 3.75)
        if prov == "antigravity_sub":
            return ResolvedPrice("gemini-2.5-pro (Antigravity 默认)", True, "USD", 1.25, 10.0, 0.125, 0.0)
        if prov == "manual_relay":
            return ResolvedPrice(raw_model or "手动接力窗口", True, "USD")

    if prov in ("claude_sub", "anthropic"):
        if norm == "opus":
            norm = "claude-opus-4-6"
        elif norm == "sonnet":
            norm = "claude-sonnet-4"
        elif norm == "haiku":
            norm = "claude-haiku-4"

    for rule in PRICE_RULES:
        if rule.match in norm:
            if rule.native_currency == "CNY":
                return ResolvedPrice(
                    label=rule.label,
                    priced=True,
                    native_currency="CNY",
                    input_per_m=rule.input / usd_to_cny,
                    output_per_m=rule.output / usd_to_cny,
                    cache_read_per_m=rule.cache_read / usd_to_cny,
                    cache_write_per_m=rule.cache_write / usd_to_cny,
                )
            return ResolvedPrice(
                label=rule.label,
                priced=True,
                native_currency="USD",
                input_per_m=rule.input,
                output_per_m=rule.output,
                cache_read_per_m=rule.cache_read,
                cache_write_per_m=rule.cache_write,
            )

    return ResolvedPrice(label=norm or raw_model or prov, priced=False, native_currency="USD")


def compute_call_cost_usd(call: Dict[str, Any], price: ResolvedPrice) -> float:
    if not price.priced:
        return 0.0
    return (
        int(call.get("input", 0) or 0) * price.input_per_m
        + int(call.get("output", 0) or 0) * price.output_per_m
        + int(call.get("cache_read", 0) or 0) * price.cache_read_per_m
        + int(call.get("cache_write", 0) or 0) * price.cache_write_per_m
    ) / 1_000_000.0


def compute_session_cost_summary(calls: List[Dict[str, Any]], usd_to_cny: float = FALLBACK_USD_CNY) -> Dict[str, Any]:
    if not _is_valid_rate(usd_to_cny):
        usd_to_cny = FALLBACK_USD_CNY
    in_sum = out_sum = cr_sum = cw_sum = r_sum = tot_sum = call_cnt = 0
    total_usd = api_usd = sub_usd = 0.0
    for c in calls:
        bm = c.get("billing_mode") or classify_billing_mode(str(c.get("provider", "")))
        if bm == "demo":
            continue
        i = int(c.get("input", 0) or 0)
        o = int(c.get("output", 0) or 0)
        cr = int(c.get("cache_read", 0) or 0)
        cw = int(c.get("cache_write", 0) or 0)
        r = int(c.get("reasoning", 0) or 0)
        t = int(c.get("total", 0) or 0) or (i + o + cr + cw)
        in_sum += i
        out_sum += o
        cr_sum += cr
        cw_sum += cw
        r_sum += r
        tot_sum += t
        call_cnt += 1
        price = resolve_model_price(str(c.get("provider", "")), str(c.get("model", "")), usd_to_cny)
        cost = compute_call_cost_usd(c, price)
        total_usd += cost
        if bm == "api":
            api_usd += cost
        elif bm == "subscription":
            sub_usd += cost
    return {
        "total_tokens": tot_sum,
        "input_tokens": in_sum,
        "output_tokens": out_sum,
        "cache_read_tokens": cr_sum,
        "cache_write_tokens": cw_sum,
        "reasoning_tokens": r_sum,
        "total_calls": call_cnt,
        "estimated_cost_usd": round(total_usd, 6),
        "estimated_cost_cny": round(total_usd * usd_to_cny, 6),
        "api_cost_usd": round(api_usd, 6),
        "sub_cost_usd": round(sub_usd, 6),
    }


def _parse_session_ts_ms(sess: Dict[str, Any]) -> int:
    for key in ("created_at", "updated_at"):
        raw = str(sess.get(key) or "").strip()
        if not raw:
            continue
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    return int(time.time() * 1000)


def extract_session_usage_calls(sess: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not isinstance(sess, dict):
        return []
    raw_calls = sess.get("usage_calls")
    if isinstance(raw_calls, list) and raw_calls:
        out: List[Dict[str, Any]] = []
        fallback_ts = _parse_session_ts_ms(sess)
        for item in raw_calls:
            if not isinstance(item, dict):
                continue
            prov = str(item.get("provider") or "")
            bm = str(item.get("billing_mode") or "") or classify_billing_mode(prov)
            if bm == "demo":
                continue
            i = max(0, int(item.get("input", 0) or 0))
            o = max(0, int(item.get("output", 0) or 0))
            cr = max(0, int(item.get("cache_read", 0) or 0))
            cw = max(0, int(item.get("cache_write", 0) or 0))
            r = max(0, int(item.get("reasoning", 0) or 0))
            tot = max(0, int(item.get("total", 0) or 0)) or (i + o + cr + cw)
            if tot <= 0:
                continue
            ts = int(item.get("ts_ms", 0) or 0) or fallback_ts
            out.append(
                {
                    "ts_ms": ts,
                    "phase": str(item.get("phase") or ""),
                    "seat_id": str(item.get("seat_id") or ""),
                    "provider": prov,
                    "model": str(item.get("model") or ""),
                    "billing_mode": bm,
                    "input": i,
                    "output": o,
                    "cache_read": cr,
                    "cache_write": cw,
                    "reasoning": r,
                    "total": tot,
                    "exact": bool(item.get("exact")),
                }
            )
        return out

    if not sess.get("live_mode"):
        return []

    base_ts = _parse_session_ts_ms(sess)
    base_prompt_est = max(120, estimate_text_tokens(f"{sess.get('question', '')}\n{sess.get('context', '')}"))
    seat_provider: Dict[str, str] = {}
    seat_model: Dict[str, str] = {}
    for s in sess.get("seats") or []:
        if isinstance(s, dict) and s.get("seat_id"):
            sid = str(s["seat_id"])
            seat_provider[sid] = str(s.get("effective_provider") or s.get("provider") or "")
            seat_model[sid] = str(s.get("effective_model") or s.get("model") or "")

    out = []

    def _add_legacy(
        phase: str,
        seat_id: str,
        prov: str,
        model: str,
        rec_tokens: int,
        out_text: str,
        reason_text: str,
        prompt_scale: float,
    ) -> None:
        bm = classify_billing_mode(prov)
        if bm == "demo":
            return
        if rec_tokens <= 0 and not (out_text or "").strip():
            return
        r_est = estimate_text_tokens(reason_text)
        out_est = estimate_text_tokens(out_text) + r_est
        if out_est == 0 and rec_tokens > 0:
            out_est = max(1, rec_tokens // 2)
        in_est = int(base_prompt_est * prompt_scale)
        if rec_tokens > out_est:
            in_est = rec_tokens - out_est
        in_est = max(1, in_est)
        out.append(
            {
                "ts_ms": base_ts,
                "phase": phase,
                "seat_id": seat_id,
                "provider": prov,
                "model": model,
                "billing_mode": bm,
                "input": in_est,
                "output": out_est,
                "cache_read": 0,
                "cache_write": 0,
                "reasoning": min(r_est, out_est),
                "total": in_est + out_est,
                "exact": False,
            }
        )

    for p in sess.get("proposals") or []:
        if isinstance(p, dict):
            sid = str(p.get("seat_id") or "")
            _add_legacy(
                "propose",
                sid,
                str(p.get("provider") or seat_provider.get(sid, "")),
                str(p.get("model") or seat_model.get(sid, "")),
                int(p.get("tokens", 0) or 0),
                str(p.get("content") or ""),
                str(p.get("reasoning") or ""),
                1.2,
            )
    for rev in sess.get("peer_reviews") or []:
        if isinstance(rev, dict):
            sid = str(rev.get("reviewer_seat_id") or "")
            _add_legacy(
                "critique",
                sid,
                str(rev.get("provider") or seat_provider.get(sid, "")),
                str(rev.get("reviewer_model") or seat_model.get(sid, "")),
                int(rev.get("tokens", 0) or 0),
                json.dumps(rev.get("critiques") or [], ensure_ascii=False),
                "",
                2.5,
            )
    for rnd in sess.get("rebuttal_rounds") or []:
        if isinstance(rnd, dict):
            for t in rnd.get("turns") or []:
                if isinstance(t, dict):
                    sid = str(t.get("seat_id") or "")
                    txt = f"{t.get('key_rebuttal', '')}\n{t.get('concessions', '')}\n{t.get('refined_proposal', '')}"
                    _add_legacy(
                        "rebuttal",
                        sid,
                        str(t.get("provider") or seat_provider.get(sid, "")),
                        str(t.get("model") or seat_model.get(sid, "")),
                        int(t.get("tokens", 0) or 0),
                        txt,
                        "",
                        3.0,
                    )
    for v in sess.get("final_votes") or []:
        if isinstance(v, dict):
            sid = str(v.get("voter_seat_id") or "")
            txt = f"{v.get('rationale', '')}\n{v.get('caveat', '')}"
            _add_legacy(
                "vote",
                sid,
                str(v.get("provider") or seat_provider.get(sid, "")),
                str(v.get("voter_model") or seat_model.get(sid, "")),
                int(v.get("tokens", 0) or 0),
                txt,
                "",
                2.5,
            )
    syn = sess.get("synthesis")
    if isinstance(syn, dict):
        _add_legacy(
            "synthesize",
            "arbiter",
            str(syn.get("provider") or ""),
            str(syn.get("model") or ""),
            int(syn.get("tokens", 0) or 0),
            str(syn.get("content") or ""),
            str(syn.get("reasoning") or ""),
            3.5,
        )
    return out


def _parse_day_key(val: Optional[str]) -> Optional[date]:
    s = (val or "").strip()
    if len(s) != 10:
        return None
    try:
        d = date.fromisoformat(s)
        return d if d.isoformat() == s else None
    except ValueError:
        return None


def resolve_cost_window(
    days_param: Optional[str],
    from_param: Optional[str],
    to_param: Optional[str],
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ref_today = (now or datetime.now()).date()
    f_date = _parse_day_key(from_param)
    t_date = _parse_day_key(to_param)
    if f_date and t_date:
        if f_date > t_date:
            f_date, t_date = t_date, f_date
        span = (t_date - f_date).days + 1
        truncated = False
        if span > MAX_COST_DAYS:
            f_date = t_date - timedelta(days=MAX_COST_DAYS - 1)
            span = MAX_COST_DAYS
            truncated = True
        return {
            "mode": "custom",
            "fromDay": f_date.isoformat(),
            "toDay": t_date.isoformat(),
            "windowDays": span,
            "truncated": truncated,
        }

    days = DEFAULT_COST_DAYS
    if days_param:
        try:
            n = int(days_param.strip())
            if n > 0:
                days = n
        except ValueError:
            pass
    truncated = False
    if days > MAX_COST_DAYS:
        days = MAX_COST_DAYS
        truncated = True
    days = max(1, days)
    start_date = ref_today - timedelta(days=days - 1)
    return {
        "mode": "trailing",
        "fromDay": start_date.isoformat(),
        "toDay": ref_today.isoformat(),
        "windowDays": days,
        "truncated": truncated,
    }


def _add_model_agg(store: Dict[str, Dict[str, Any]], price: ResolvedPrice, call: Dict[str, Any], cost: float) -> None:
    row = store.get(price.label)
    if row is None:
        row = {
            "label": price.label,
            "priced": price.priced,
            "nativeCurrency": price.native_currency,
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0,
            "reasoning": 0,
            "total": 0,
            "calls": 0,
            "cost": 0.0,
            "apiCost": 0.0,
            "subCost": 0.0,
            "_routes": set(),
            "_bms": set(),
        }
        store[price.label] = row
    row["_routes"].add(f"{call.get('provider', '')}/{call.get('model', '')}")
    bm = call.get("billing_mode") or "api"
    row["_bms"].add(bm)
    row["input"] += int(call.get("input", 0) or 0)
    row["output"] += int(call.get("output", 0) or 0)
    row["cacheRead"] += int(call.get("cache_read", 0) or 0)
    row["cacheWrite"] += int(call.get("cache_write", 0) or 0)
    row["reasoning"] += int(call.get("reasoning", 0) or 0)
    row["total"] += int(call.get("total", 0) or 0)
    row["calls"] += 1
    row["cost"] += cost
    if bm == "api":
        row["apiCost"] += cost
    elif bm == "subscription":
        row["subCost"] += cost


def _finalize_model_aggs(store: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for r in store.values():
        out = {k: v for k, v in r.items() if not k.startswith("_")}
        out["routes"] = sorted(r["_routes"])
        out["billingModes"] = sorted(r["_bms"])
        rows.append(out)
    rows.sort(key=lambda x: (-x["cost"], -x["total"], x["label"]))
    return rows


def build_token_cost_usage_report(
    sessions: List[Dict[str, Any]],
    window: Dict[str, Any],
    fx: Dict[str, Any],
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    usd_to_cny = fx.get("usdToCny", FALLBACK_USD_CNY)
    if not _is_valid_rate(usd_to_cny):
        usd_to_cny = FALLBACK_USD_CNY

    from_day = window["fromDay"]
    to_day = window["toDay"]

    day_map: Dict[str, Dict[str, Any]] = {}
    hour_map: Dict[str, Dict[str, Any]] = {}
    win_models: Dict[str, Dict[str, Any]] = {}
    all_routes: set[str] = set()
    unpriced: set[str] = set()
    win_sessions: set[str] = set()

    tot_in = tot_out = tot_cr = tot_cw = tot_reas = tot_tok = tot_calls = api_calls = sub_calls = 0
    tot_cost = api_cost = sub_cost = 0.0

    for sess in sessions:
        sid = str(sess.get("session_id") or "")
        for call in extract_session_usage_calls(sess):
            bm = call.get("billing_mode") or classify_billing_mode(str(call.get("provider", "")))
            if bm == "demo":
                continue
            call["billing_mode"] = bm
            local_dt = datetime.fromtimestamp(call["ts_ms"] / 1000.0)
            d_key = local_dt.date().isoformat()
            if d_key < from_day or d_key > to_day:
                continue
            hour = local_dt.hour
            price = resolve_model_price(str(call.get("provider", "")), str(call.get("model", "")), usd_to_cny)
            if not price.priced:
                unpriced.add(price.label)
            cost = compute_call_cost_usd(call, price)
            all_routes.add(f"{call.get('provider', '')}/{call.get('model', '')}")
            if sid:
                win_sessions.add(sid)

            tot_in += call["input"]
            tot_out += call["output"]
            tot_cr += call["cache_read"]
            tot_cw += call["cache_write"]
            tot_reas += call["reasoning"]
            tot_tok += call["total"]
            tot_calls += 1
            tot_cost += cost
            if bm == "api":
                api_cost += cost
                api_calls += 1
            elif bm == "subscription":
                sub_cost += cost
                sub_calls += 1

            _add_model_agg(win_models, price, call, cost)

            dr = day_map.get(d_key)
            if dr is None:
                dr = {
                    "date": d_key,
                    "input": 0,
                    "output": 0,
                    "cacheRead": 0,
                    "cacheWrite": 0,
                    "reasoning": 0,
                    "total": 0,
                    "calls": 0,
                    "cost": 0.0,
                    "apiCost": 0.0,
                    "subCost": 0.0,
                    "_models": {},
                    "_sessions": set(),
                }
                day_map[d_key] = dr
            dr["input"] += call["input"]
            dr["output"] += call["output"]
            dr["cacheRead"] += call["cache_read"]
            dr["cacheWrite"] += call["cache_write"]
            dr["reasoning"] += call["reasoning"]
            dr["total"] += call["total"]
            dr["calls"] += 1
            dr["cost"] += cost
            if bm == "api":
                dr["apiCost"] += cost
            elif bm == "subscription":
                dr["subCost"] += cost
            if sid:
                dr["_sessions"].add(sid)
            _add_model_agg(dr["_models"], price, call, cost)

            h_key = f"{d_key} {hour:02d}"
            hr = hour_map.get(h_key)
            if hr is None:
                hr = {
                    "date": d_key,
                    "hour": hour,
                    "input": 0,
                    "output": 0,
                    "cacheRead": 0,
                    "cacheWrite": 0,
                    "total": 0,
                    "calls": 0,
                    "cost": 0.0,
                    "_models": {},
                }
                hour_map[h_key] = hr
            hr["input"] += call["input"]
            hr["output"] += call["output"]
            hr["cacheRead"] += call["cache_read"]
            hr["cacheWrite"] += call["cache_write"]
            hr["total"] += call["total"]
            hr["calls"] += 1
            hr["cost"] += cost
            hm = hr["_models"].get(price.label)
            if hm is None:
                hm = {"label": price.label, "total": 0, "calls": 0, "cost": 0.0}
                hr["_models"][price.label] = hm
            hm["total"] += call["total"]
            hm["calls"] += 1
            hm["cost"] += cost

    days = []
    for d_key in sorted(day_map.keys(), reverse=True):
        dr = day_map[d_key]
        out_dr = {k: v for k, v in dr.items() if not k.startswith("_")}
        out_dr["sessions"] = len(dr["_sessions"])
        out_dr["models"] = _finalize_model_aggs(dr["_models"])
        days.append(out_dr)

    hours = []
    for h_key in sorted(hour_map.keys()):
        hr = hour_map[h_key]
        out_hr = {k: v for k, v in hr.items() if not k.startswith("_")}
        out_hr["models"] = sorted(hr["_models"].values(), key=lambda m: (-m["cost"], -m["total"]))
        hours.append(out_hr)

    return {
        "available": True,
        "mode": window["mode"],
        "windowDays": window["windowDays"],
        "truncated": window["truncated"],
        "fromDay": from_day,
        "toDay": to_day,
        "dayCount": len(days),
        "hoursAvailable": True,
        "hours": hours,
        "days": days,
        "models": _finalize_model_aggs(win_models),
        "total": {
            "input": tot_in,
            "output": tot_out,
            "cacheRead": tot_cr,
            "cacheWrite": tot_cw,
            "reasoning": tot_reas,
            "total": tot_tok,
            "calls": tot_calls,
            "sessions": len(win_sessions),
            "cost": tot_cost,
            "apiCost": api_cost,
            "subCost": sub_cost,
            "apiCalls": api_calls,
            "subCalls": sub_calls,
        },
        "meta": {
            "pricesAsOf": PRICES_AS_OF,
            "maxDays": MAX_COST_DAYS,
            "usdToCny": usd_to_cny,
            "rateFetchedAt": fx.get("fetchedAt", 0),
            "rateSource": fx.get("source", "fallback"),
            "rateIsFallback": bool(fx.get("isFallback")),
            "rateFallback": FALLBACK_USD_CNY,
            "sessionsOnDisk": len(sessions),
            "sessionsIndexed": len(sessions),
            "routeCount": len(all_routes),
            "unpricedModels": sorted(unpriced),
            "scanMs": int((time.perf_counter() - t0) * 1000),
        },
    }


def _to_float(val: Any) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


class TokenCostService:
    """Caches USD->CNY rate (24h disk) and API wallet balances (2m memory)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._rate_cache: Optional[Dict[str, Any]] = None
        self._bal_cache: Optional[List[Dict[str, Any]]] = None
        self._bal_ts: float = 0.0
        self._bal_sig: str = ""

    @property
    def rate_file(self) -> Path:
        return self.data_dir / "rate.json"

    def _read_disk_rate(self) -> Optional[Dict[str, Any]]:
        if not self.rate_file.exists():
            return None
        try:
            doc = json.loads(self.rate_file.read_text(encoding="utf-8"))
            if _is_valid_rate(doc.get("usdToCny")):
                return {
                    "usdToCny": float(doc["usdToCny"]),
                    "fetchedAt": int(doc.get("fetchedAt", 0) or 0),
                    "source": str(doc.get("source") or "cache"),
                    "isFallback": False,
                }
        except Exception:
            pass
        return None

    def _write_disk_rate(self, info: Dict[str, Any]) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.rate_file.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "usdToCny": info["usdToCny"],
                        "fetchedAt": info["fetchedAt"],
                        "source": info["source"],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            tmp.replace(self.rate_file)
        except OSError:
            pass

    def get_cached_or_fallback_rate(self) -> Dict[str, Any]:
        if self._rate_cache and _is_valid_rate(self._rate_cache.get("usdToCny")):
            return dict(self._rate_cache)
        disk = self._read_disk_rate()
        if disk:
            self._rate_cache = disk
            return dict(disk)
        return {"usdToCny": FALLBACK_USD_CNY, "fetchedAt": 0, "source": "fallback", "isFallback": True}

    async def ensure_rate(self, force: bool = False) -> Dict[str, Any]:
        now_ms = int(time.time() * 1000)
        cached = self._rate_cache or self._read_disk_rate()
        if cached and not force and not cached.get("isFallback"):
            if cached.get("fetchedAt", 0) > 0 and (now_ms - cached["fetchedAt"]) < RATE_CACHE_TTL_MS:
                self._rate_cache = cached
                return dict(cached)

        if os.environ.get("AGORA_DISABLE_EXTERNAL_FX") == "1":
            return dict(cached) if cached else {"usdToCny": FALLBACK_USD_CNY, "fetchedAt": 0, "source": "fallback", "isFallback": True}

        sources = [
            ("open.er-api.com", "https://open.er-api.com/v6/latest/USD"),
            ("frankfurter.app", "https://api.frankfurter.app/latest?from=USD&to=CNY"),
        ]
        async with httpx.AsyncClient(timeout=4.0) as client:
            for src_name, url in sources:
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                    cny = (data.get("rates") or {}).get("CNY")
                    if _is_valid_rate(cny):
                        fresh = {
                            "usdToCny": float(cny),
                            "fetchedAt": int(time.time() * 1000),
                            "source": src_name,
                            "isFallback": False,
                        }
                        self._rate_cache = fresh
                        self._write_disk_rate(fresh)
                        return dict(fresh)
                except Exception:
                    continue

        if cached:
            return dict(cached)
        return {"usdToCny": FALLBACK_USD_CNY, "fetchedAt": 0, "source": "fallback", "isFallback": True}

    async def fetch_balances(self, raw_settings: Dict[str, Any], force: bool = False) -> List[Dict[str, Any]]:
        keys: Dict[str, str] = raw_settings.get("keys") or {}
        sig = "|".join(f"{pid}:{len(keys.get(pid, ''))}:{keys.get(pid, '')[-4:]}" for pid in ("deepseek", "openrouter", "siliconflow"))
        if not force and self._bal_cache is not None and self._bal_sig == sig and (time.time() - self._bal_ts) < BALANCE_CACHE_TTL_SEC:
            return list(self._bal_cache)

        if os.environ.get("AGORA_DISABLE_EXTERNAL_FX") == "1":
            return []

        active = [(pid, keys[pid].strip()) for pid in ("deepseek", "openrouter", "siliconflow") if (keys.get(pid) or "").strip()]
        if not active:
            self._bal_sig = sig
            self._bal_ts = time.time()
            self._bal_cache = []
            return []

        async with httpx.AsyncClient(timeout=5.0) as client:
            async def _fetch_one(pid: str, key: str) -> Dict[str, Any]:
                if pid == "deepseek":
                    entry: Dict[str, Any] = {"provider": "deepseek", "title": "DeepSeek", "available": False, "isAvailable": False, "currencies": []}
                    try:
                        r = await client.get("https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"})
                        if r.status_code >= 400:
                            entry["reason"] = f"HTTP {r.status_code}"
                            return entry
                        doc = r.json()
                        entry["available"] = True
                        entry["isAvailable"] = bool(doc.get("is_available"))
                        for info in doc.get("balance_infos") or []:
                            entry["currencies"].append(
                                {
                                    "currency": str(info.get("currency") or "").upper(),
                                    "total": _to_float(info.get("total_balance")),
                                    "granted": _to_float(info.get("granted_balance")),
                                    "toppedUp": _to_float(info.get("topped_up_balance")),
                                }
                            )
                        return entry
                    except Exception as exc:
                        entry["reason"] = str(exc)
                        return entry
                if pid == "openrouter":
                    entry = {"provider": "openrouter", "title": "OpenRouter", "available": False, "isAvailable": False, "currencies": []}
                    try:
                        r = await client.get("https://openrouter.ai/api/v1/credits", headers={"Authorization": f"Bearer {key}"})
                        if r.status_code >= 400:
                            entry["reason"] = f"HTTP {r.status_code}"
                            return entry
                        data = (r.json().get("data") or {})
                        credits = _to_float(data.get("total_credits"))
                        usage = _to_float(data.get("total_usage"))
                        rem = max(0.0, credits - usage)
                        entry["available"] = True
                        entry["isAvailable"] = rem > 0
                        entry["currencies"] = [{"currency": "USD", "total": rem, "granted": 0.0, "toppedUp": credits}]
                        return entry
                    except Exception as exc:
                        entry["reason"] = str(exc)
                        return entry
                entry = {"provider": "siliconflow", "title": "硅基流动", "available": False, "isAvailable": False, "currencies": []}
                try:
                    r = await client.get("https://api.siliconflow.cn/v1/user/info", headers={"Authorization": f"Bearer {key}"})
                    if r.status_code >= 400:
                        entry["reason"] = f"HTTP {r.status_code}"
                        return entry
                    data = (r.json().get("data") or {})
                    total_bal = _to_float(data.get("totalBalance"))
                    charge_bal = _to_float(data.get("chargeBalance"))
                    granted_bal = _to_float(data.get("balance"))
                    if total_bal == 0 and (charge_bal > 0 or granted_bal > 0):
                        total_bal = charge_bal + granted_bal
                    entry["available"] = True
                    entry["isAvailable"] = total_bal > 0
                    entry["currencies"] = [{"currency": "CNY", "total": total_bal, "granted": granted_bal, "toppedUp": charge_bal}]
                    return entry
                except Exception as exc:
                    entry["reason"] = str(exc)
                    return entry

            results = list(await asyncio.gather(*[_fetch_one(pid, key) for pid, key in active]))

        self._bal_sig = sig
        self._bal_ts = time.time()
        self._bal_cache = results
        return results


def summarize_connected_channels(raw_settings: Dict[str, Any], bridge_hub: Any = None) -> List[str]:
    out: List[str] = []
    keys = raw_settings.get("keys") or {}
    cli_paths = raw_settings.get("cli_paths") or {}
    for pid, meta in PROVIDER_CATALOG.items():
        if pid in SUBSCRIPTION_SPECS:
            spec = SUBSCRIPTION_SPECS[pid]
            if find_cli_binary(spec["candidates"], cli_paths.get(pid, "")) or (bridge_hub and bridge_hub.has_capability(pid)):
                out.append(f"{meta['name']}（本机订阅）")
        elif pid in ("manual_relay", "deepseek", "openrouter", "siliconflow"):
            continue
        elif pid == "ollama":
            if raw_settings.get("ollama_enabled"):
                out.append("本地 Ollama（免费推理）")
        elif pid == "custom":
            if (raw_settings.get("custom_base_url") or "").strip():
                out.append("自定义兼容网关")
        elif (keys.get(pid) or "").strip():
            out.append(f"{meta['name']} API")
    return out
