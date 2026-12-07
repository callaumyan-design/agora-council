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


API_TO_SUBSCRIPTION_EQUIVALENT: Dict[str, str] = {
    "openai": "chatgpt_sub",
    "anthropic": "claude_sub",
    "gemini": "antigravity_sub",
}


def resolve_effective_endpoint(
    requested_provider: str,
    requested_model: str,
    raw_settings: Dict[str, Any],
    seat_index: int = 0,
    bridge_hub: Any = None,
) -> Tuple[str, str, str, str, str]:
    """
    Resolve (provider_id, model_id, base_url_or_transport, api_key_or_binpath, routed_note).
    Supports:
    - Official local subscription CLIs (`chatgpt_sub`, `claude_sub`, `antigravity_sub`) directly or via LocalBridgeHub
    - Interactive Desktop/Web clipboard relay (`manual_relay`)
    - 12 cloud/local HTTP API providers with smart single-key fallback
    """
    if raw_settings.get("force_demo_mode"):
        return ("demo", requested_model, "", "", "沙盒演示模式")

    if requested_provider == "manual_relay":
        return ("manual_relay", requested_model, "manual_relay", "", "桌面/网页手动接力")

    from .local_cli import SUBSCRIPTION_SPECS, find_cli_binary

    keys: Dict[str, str] = raw_settings.get("keys", {}) or {}
    cli_paths: Dict[str, str] = raw_settings.get("cli_paths", {}) or {}

    def _sub_transport(sub_id: str) -> Optional[Tuple[str, str]]:
        """Return ('local_cli', binary_path) or ('remote_bridge', '') if subscription is available."""
        spec = SUBSCRIPTION_SPECS.get(sub_id)
        if not spec:
            return None
        local_bin = find_cli_binary(spec["candidates"], cli_paths.get(sub_id, ""))
        if local_bin:
            return ("local_cli", local_bin)
        if bridge_hub and bridge_hub.has_capability(sub_id):
            return ("remote_bridge", "")
        return None

    def _is_ready(pid: str) -> bool:
        if pid == "manual_relay":
            return False  # Never auto-route non-manual seats into manual blocking prompts
        if pid in SUBSCRIPTION_SPECS:
            return _sub_transport(pid) is not None
        if pid == "ollama":
            return bool(raw_settings.get("ollama_enabled"))
        if pid == "custom":
            return bool(raw_settings.get("custom_base_url"))
        return bool(keys.get(pid))

    def _endpoint_for(pid: str, model_id: str) -> Tuple[str, str, str]:
        if pid in SUBSCRIPTION_SPECS:
            tr = _sub_transport(pid) or ("local_cli", "")
            return (model_id, tr[0], tr[1])
        if pid == "ollama":
            url = (raw_settings.get("ollama_base_url") or "http://localhost:11434/v1").rstrip("/")
            return (model_id, url, keys.get("ollama", "ollama"))
        if pid == "custom":
            url = (raw_settings.get("custom_base_url") or "").rstrip("/")
            return (model_id, url, keys.get("custom", ""))
        meta = PROVIDER_CATALOG.get(pid, PROVIDER_CATALOG["openai"])
        return (model_id, meta["base_url"].rstrip("/"), keys.get(pid, ""))

    # 1. Exact requested provider is configured (either API or local subscription CLI)
    if requested_provider in PROVIDER_CATALOG and _is_ready(requested_provider):
        m, url, key = _endpoint_for(requested_provider, requested_model)
        note = "通过本机桥接器订阅" if url == "remote_bridge" else ("本机订阅 CLI 直调" if url == "local_cli" else "")
        return (requested_provider, m, url, key, note)

    # 1b. Same-vendor automatic subscription upgrade (e.g. openai seat without API key -> local ChatGPT Codex subscription!)
    equiv_sub = API_TO_SUBSCRIPTION_EQUIVALENT.get(requested_provider)
    if equiv_sub and _is_ready(equiv_sub):
        m, url, key = _endpoint_for(equiv_sub, "default")
        return (equiv_sub, m, url, key, f"自动复用{PROVIDER_CATALOG[equiv_sub]['name']}")

    # 1c. Reverse fallback: subscription seat requested without CLI installed, but matching vendor API key IS set
    for api_pid, sub_pid in API_TO_SUBSCRIPTION_EQUIVALENT.items():
        if requested_provider == sub_pid and _is_ready(api_pid):
            def_m = PROVIDER_CATALOG[api_pid]["recommended_models"][0]
            m, url, key = _endpoint_for(api_pid, def_m)
            return (api_pid, m, url, key, f"回退至已配置的 {PROVIDER_CATALOG[api_pid]['name']} API")

    # 2. Smart fallback: OpenRouter configured -> map to heterogeneous model family
    if _is_ready("openrouter"):
        mapped_origin = {v: k for k, v in API_TO_SUBSCRIPTION_EQUIVALENT.items()}.get(
            requested_provider, requested_provider
        )
        mapped_model = (
            requested_model
            if "/" in requested_model
            else OPENROUTER_EQUIVALENTS.get(mapped_origin, "openai/gpt-4o")
        )
        m, url, key = _endpoint_for("openrouter", mapped_model)
        return ("openrouter", m, url, key, f"通过 OpenRouter 驱动 ({m})")

    # 3. Smart fallback: SiliconFlow configured -> map across diverse open models
    if _is_ready("siliconflow"):
        mapped_origin = {v: k for k, v in API_TO_SUBSCRIPTION_EQUIVALENT.items()}.get(
            requested_provider, requested_provider
        )
        mapped_model = (
            requested_model
            if "/" in requested_model
            else SILICONFLOW_EQUIVALENTS.get(mapped_origin, "deepseek-ai/DeepSeek-V3")
        )
        m, url, key = _endpoint_for("siliconflow", mapped_model)
        return ("siliconflow", m, url, key, f"通过硅基流动驱动 ({m})")

    # 4. Any other active subscription CLI or API provider -> rotate across available live sources
    ready_candidates = [pid for pid in PROVIDER_CATALOG if _is_ready(pid)]
    if ready_candidates:
        picked_pid = ready_candidates[seat_index % len(ready_candidates)]
        rec = PROVIDER_CATALOG[picked_pid].get("recommended_models") or ["default"]
        picked_model = (
            raw_settings.get("custom_model_hint", "gpt-4o")
            if picked_pid == "custom"
            else rec[seat_index % len(rec)]
        )
        m, url, key = _endpoint_for(picked_pid, picked_model)
        return (picked_pid, m, url, key, f"自动路由至 {PROVIDER_CATALOG[picked_pid]['name']}")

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
    bridge_hub: Any = None,
) -> LLMCallResult:
    """Execute async streaming LLM call (Local Subscription CLI, Remote Laptop Bridge, Anthropic API, or OpenAI SSE)."""
    t0 = time.perf_counter()
    protocol = PROVIDER_CATALOG.get(provider, {}).get("protocol", "openai")

    try:
        if protocol == "subscription_cli":
            from .local_cli import run_subscription_cli

            if base_url == "remote_bridge" and bridge_hub is not None:
                content, latency_ms, err = await bridge_hub.dispatch_to_bridge(
                    sub_id=provider,
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    on_chunk=on_chunk,
                    timeout_sec=max(timeout_sec, 150.0),
                )
            else:
                content, latency_ms, err = await run_subscription_cli(
                    sub_id=provider,
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    custom_binary_path=api_key,
                    on_chunk=on_chunk,
                    timeout_sec=max(timeout_sec, 150.0),
                )
            est_tokens = max(1, (len(content) + len(user_prompt)) // 3) if content else 0
            return LLMCallResult(
                content=content,
                provider=provider,
                model=model,
                latency_ms=latency_ms,
                tokens=est_tokens,
                error=err,
            )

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
