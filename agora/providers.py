"""Universal async multi-LLM gateway (OpenAI, Anthropic, Gemini, DeepSeek, OpenRouter, Qwen, Kimi, GLM, Ollama, Custom)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple

import httpx

from .presets import PROVIDER_CATALOG


class LLMCallResult:
    """Normalized LLM response across all providers."""

    def __init__(
        self,
        content: str,
        reasoning: str = "",
        provider: str = "",
        model: str = "",
        latency_ms: int = 0,
        tokens: int = 0,
        routed_note: str = "",
        error: Optional[str] = None,
    ) -> None:
        self.content = content
        self.reasoning = reasoning
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms
        self.tokens = tokens
        self.routed_note = routed_note
        self.error = error


# OpenRouter / SiliconFlow automatic model mapping when routing another vendor's seat
OPENROUTER_EQUIVALENTS: Dict[str, str] = {
    "openai": "openai/gpt-4o",
    "anthropic": "anthropic/claude-sonnet-4",
    "gemini": "google/gemini-2.5-pro",
    "deepseek": "deepseek/deepseek-r1",
    "qwen": "qwen/qwen-2.5-72b-instruct",
    "xai": "x-ai/grok-3",
}

SILICONFLOW_EQUIVALENTS: Dict[str, str] = {
    "openai": "deepseek-ai/DeepSeek-V3",
    "anthropic": "Qwen/Qwen2.5-72B-Instruct",
    "gemini": "THUDM/glm-4-9b-chat",
    "deepseek": "deepseek-ai/DeepSeek-R1",
}


def resolve_effective_endpoint(
    requested_provider: str,
    requested_model: str,
    raw_settings: Dict[str, Any],
    seat_index: int = 0,
) -> Tuple[str, str, str, str, str]:
    """
    Resolve (provider_id, model_id, base_url, api_key, routed_note).
    If requested_provider lacks credentials, intelligently fall back to any configured live provider
    so single-key users never hit preflight crashes.
    """
    if raw_settings.get("force_demo_mode"):
        return ("demo", requested_model, "", "", "沙盒演示模式")

    keys: Dict[str, str] = raw_settings.get("keys", {}) or {}

    def _is_ready(pid: str) -> bool:
        if pid == "ollama":
            return bool(raw_settings.get("ollama_enabled"))
        if pid == "custom":
            return bool(raw_settings.get("custom_base_url"))
        return bool(keys.get(pid))

    def _endpoint_for(pid: str, model_id: str) -> Tuple[str, str, str]:
        if pid == "ollama":
            url = (raw_settings.get("ollama_base_url") or "http://localhost:11434/v1").rstrip("/")
            return (model_id, url, keys.get("ollama", "ollama"))
        if pid == "custom":
            url = (raw_settings.get("custom_base_url") or "").rstrip("/")
            return (model_id, url, keys.get("custom", ""))
        meta = PROVIDER_CATALOG.get(pid, PROVIDER_CATALOG["openai"])
        return (model_id, meta["base_url"].rstrip("/"), keys.get(pid, ""))

    # 1. Exact requested provider is configured
    if requested_provider in PROVIDER_CATALOG and _is_ready(requested_provider):
        m, url, key = _endpoint_for(requested_provider, requested_model)
        return (requested_provider, m, url, key, "")

    # 2. Smart fallback: OpenRouter configured -> map to heterogeneous model family
    if _is_ready("openrouter"):
        mapped_model = (
            requested_model
            if "/" in requested_model
            else OPENROUTER_EQUIVALENTS.get(requested_provider, "openai/gpt-4o")
        )
        m, url, key = _endpoint_for("openrouter", mapped_model)
        return ("openrouter", m, url, key, f"通过 OpenRouter 驱动 ({m})")

    # 3. Smart fallback: SiliconFlow configured -> map across diverse open models
    if _is_ready("siliconflow"):
        mapped_model = (
            requested_model
            if "/" in requested_model
            else SILICONFLOW_EQUIVALENTS.get(requested_provider, "deepseek-ai/DeepSeek-V3")
        )
        m, url, key = _endpoint_for("siliconflow", mapped_model)
        return ("siliconflow", m, url, key, f"通过硅基流动驱动 ({m})")

    # 4. Any other single live provider configured -> rotate across its recommended models
    for candidate_pid in PROVIDER_CATALOG:
        if _is_ready(candidate_pid):
            rec = PROVIDER_CATALOG[candidate_pid].get("recommended_models") or ["gpt-4o"]
            picked = (
                raw_settings.get("custom_model_hint", "gpt-4o")
                if candidate_pid == "custom"
                else rec[seat_index % len(rec)]
            )
            m, url, key = _endpoint_for(candidate_pid, picked)
            return (candidate_pid, m, url, key, f"自动路由至 {PROVIDER_CATALOG[candidate_pid]['name']}")

    # 5. Zero live providers configured -> sandbox demo mode
    return ("demo", requested_model, "", "", "沙盒推演")


async def stream_llm_completion(
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.6,
    max_tokens: int = 2400,
    on_chunk: Optional[Callable[[str], Any]] = None,
    timeout_sec: float = 110.0,
) -> LLMCallResult:
    """Execute async streaming LLM call (Anthropic Messages API or OpenAI-Compatible SSE)."""
    t0 = time.perf_counter()
    protocol = PROVIDER_CATALOG.get(provider, {}).get("protocol", "openai")

    try:
        if protocol == "anthropic":
            return await _stream_anthropic(
                provider=provider,
                model=model,
                base_url=base_url,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                on_chunk=on_chunk,
                timeout_sec=timeout_sec,
                t0=t0,
            )
        return await _stream_openai_compatible(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            on_chunk=on_chunk,
            timeout_sec=timeout_sec,
            t0=t0,
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return LLMCallResult(
            content="",
            provider=provider,
            model=model,
            latency_ms=elapsed,
            error=f"{type(exc).__name__}: {exc}",
        )


async def _stream_openai_compatible(
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    on_chunk: Optional[Callable[[str], Any]],
    timeout_sec: float,
    t0: float,
) -> LLMCallResult:
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://agora-council.local"
        headers["X-Title"] = "Agora Council"

    messages: List[Dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    body: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
    }
    # Reasoning models (o1/o3/deepseek-reasoner) sometimes reject custom temperature
    if not any(tag in model.lower() for tag in ("o1", "o3", "reasoner")):
        body["temperature"] = temperature
        body["max_tokens"] = max_tokens

    chunks: List[str] = []
    reasoning_chunks: List[str] = []
    total_tokens = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=body) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                return LLMCallResult(
                    content="",
                    provider=provider,
                    model=model,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error=f"HTTP {resp.status_code}: {err_body}",
                )

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    pkt = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                usage = pkt.get("usage")
                if isinstance(usage, dict) and usage.get("total_tokens"):
                    total_tokens = int(usage["total_tokens"])

                choices = pkt.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                r_piece = delta.get("reasoning_content") or ""
                if r_piece:
                    reasoning_chunks.append(r_piece)
                piece = delta.get("content") or ""
                if piece:
                    chunks.append(piece)
                    if on_chunk:
                        res = on_chunk(piece)
                        if asyncio.iscoroutine(res):
                            await res

    full_text = "".join(chunks).strip()
    reasoning_text = "".join(reasoning_chunks).strip()
    if not total_tokens:
        total_tokens = max(1, (len(full_text) + len(reasoning_text) + len(user_prompt)) // 3)
    return LLMCallResult(
        content=full_text,
        reasoning=reasoning_text,
        provider=provider,
        model=model,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        tokens=total_tokens,
    )


async def _stream_anthropic(
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    on_chunk: Optional[Callable[[str], Any]],
    timeout_sec: float,
    t0: float,
) -> LLMCallResult:
    url = f"{base_url.rstrip('/')}/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    body: Dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": min(1.0, temperature),
        "messages": [{"role": "user", "content": user_prompt}],
        "stream": True,
    }
    if system_prompt:
        body["system"] = system_prompt

    chunks: List[str] = []
    total_tokens = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=body) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                return LLMCallResult(
                    content="",
                    provider=provider,
                    model=model,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error=f"HTTP {resp.status_code}: {err_body}",
                )

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    pkt = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                p_type = pkt.get("type")
                if p_type == "content_block_delta":
                    delta = pkt.get("delta") or {}
                    piece = delta.get("text") or ""
                    if piece:
                        chunks.append(piece)
                        if on_chunk:
                            res = on_chunk(piece)
                            if asyncio.iscoroutine(res):
                                await res
                elif p_type in ("message_start", "message_delta"):
                    usage = pkt.get("usage") or (pkt.get("message") or {}).get("usage") or {}
                    total_tokens += int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))

    full_text = "".join(chunks).strip()
    if not total_tokens:
        total_tokens = max(1, (len(full_text) + len(user_prompt)) // 3)
    return LLMCallResult(
        content=full_text,
        provider=provider,
        model=model,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        tokens=total_tokens,
    )


async def test_provider_connection(
    provider: str,
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Quick live ping test for Settings UI."""
    meta = PROVIDER_CATALOG.get(provider, PROVIDER_CATALOG["openai"])
    eff_url = (base_url or meta.get("base_url") or "").rstrip("/")
    eff_model = model or (meta.get("recommended_models") or ["gpt-4o"])[0]
    if not eff_url:
        return {"ok": False, "message": "未提供有效 API Base URL"}
    if meta.get("requires_key") and not api_key:
        return {"ok": False, "message": "请先输入对应的 API Key"}

    res = await stream_llm_completion(
        provider=provider,
        model=eff_model,
        base_url=eff_url,
        api_key=api_key,
        system_prompt="Reply briefly.",
        user_prompt="Reply with OK.",
        temperature=0.1,
        max_tokens=16,
        timeout_sec=20.0,
    )
    if res.error:
        return {"ok": False, "message": res.error, "latency_ms": res.latency_ms}
    return {
        "ok": True,
        "message": f"连接成功 ({eff_model} · {res.latency_ms}ms)",
        "sample": res.content[:60],
        "latency_ms": res.latency_ms,
    }
