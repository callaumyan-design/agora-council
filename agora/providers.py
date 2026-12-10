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
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        reasoning_tokens: int = 0,
        exact_usage: bool = False,
        routed_note: str = "",
        error: Optional[str] = None,
        tool_traces: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.content = content
        self.reasoning = reasoning
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms
        self.tokens = tokens
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_tokens = cache_read_tokens
        self.cache_write_tokens = cache_write_tokens
        self.reasoning_tokens = reasoning_tokens
        self.exact_usage = exact_usage
        self.routed_note = routed_note
        self.error = error
        self.tool_traces: List[Dict[str, Any]] = list(tool_traces or [])


def estimate_text_tokens(text: str) -> int:
    """CJK-aware token count estimation (~1.5 tokens/CJK char, ~0.28 tokens/ASCII char)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    total = 0.0
    for ch in cleaned:
        total += 1.5 if ord(ch) >= 0x2E80 else 0.28
    return max(1, int(total + 0.5))


def _pos_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    return 0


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
        enabled_list = (raw_settings.get("enabled_models") or {}).get(picked_pid) or []
        fetched_list = (raw_settings.get("fetched_models") or {}).get(picked_pid) or []
        rec = PROVIDER_CATALOG[picked_pid].get("recommended_models") or ["default"]
        if enabled_list:
            picked_model = enabled_list[seat_index % len(enabled_list)]
        elif fetched_list:
            picked_model = fetched_list[seat_index % len(fetched_list)]
        elif picked_pid == "custom" and raw_settings.get("custom_model_hint"):
            picked_model = raw_settings["custom_model_hint"]
        else:
            picked_model = rec[seat_index % len(rec)]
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
    max_tokens: int = 4096,
    on_chunk: Optional[Callable[[str], Any]] = None,
    timeout_sec: float = 150.0,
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
                    timeout_sec=max(timeout_sec, 180.0),
                )
            else:
                content, latency_ms, err = await run_subscription_cli(
                    sub_id=provider,
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    custom_binary_path=api_key,
                    on_chunk=on_chunk,
                    timeout_sec=max(timeout_sec, 180.0),
                )
            in_toks = estimate_text_tokens(f"{system_prompt}\n{user_prompt}")
            out_toks = estimate_text_tokens(content)
            if err and out_toks == 0:
                in_toks = 0
            return LLMCallResult(
                content=content,
                provider=provider,
                model=model,
                latency_ms=latency_ms,
                tokens=in_toks + out_toks,
                input_tokens=in_toks,
                output_tokens=out_toks,
                exact_usage=False,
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
    include_usage: bool = True,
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
    if include_usage:
        body["stream_options"] = {"include_usage": True}
    # Reasoning models (o1/o3/o4/deepseek-reasoner/qwq) sometimes reject custom temperature
    if not any(tag in model.lower() for tag in ("o1", "o3", "o4", "reasoner", "qwq")):
        body["temperature"] = temperature
        eff_max = max(max_tokens, 8192) if max_tokens > 0 else 8192
        body["max_tokens"] = eff_max

    chunks: List[str] = []
    reasoning_chunks: List[str] = []
    finish_reason = ""
    prompt_tokens = 0
    completion_tokens = 0
    cache_read = 0
    cache_write = 0
    reasoning_tokens = 0
    cache_miss = 0
    has_cache_miss = False
    got_usage = False

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=body) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                if include_usage and resp.status_code == 400 and "stream_options" in err_body.lower():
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
                        include_usage=False,
                    )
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
                if isinstance(usage, dict):
                    pt = _pos_int(usage.get("prompt_tokens")) or _pos_int(usage.get("input_tokens"))
                    ct = _pos_int(usage.get("completion_tokens")) or _pos_int(usage.get("output_tokens"))
                    if pt > 0 or ct > 0:
                        got_usage = True
                        prompt_tokens = pt
                        completion_tokens = ct
                        cr = _pos_int(usage.get("prompt_cache_hit_tokens")) or _pos_int(
                            usage.get("cache_read_input_tokens")
                        )
                        if cr > 0:
                            cache_read = cr
                        ptd = usage.get("prompt_tokens_details")
                        if isinstance(ptd, dict):
                            if _pos_int(ptd.get("cached_tokens")) > 0:
                                cache_read = _pos_int(ptd.get("cached_tokens"))
                            if _pos_int(ptd.get("cache_creation_tokens")) > 0:
                                cache_write = _pos_int(ptd.get("cache_creation_tokens"))
                        itd = usage.get("input_tokens_details")
                        if isinstance(itd, dict) and _pos_int(itd.get("cached_tokens")) > 0:
                            cache_read = _pos_int(itd.get("cached_tokens"))
                        if _pos_int(usage.get("cache_creation_input_tokens")) > 0:
                            cache_write = _pos_int(usage.get("cache_creation_input_tokens"))
                        if "prompt_cache_miss_tokens" in usage:
                            cache_miss = _pos_int(usage.get("prompt_cache_miss_tokens"))
                            has_cache_miss = True
                        ctd = usage.get("completion_tokens_details")
                        if isinstance(ctd, dict) and _pos_int(ctd.get("reasoning_tokens")) > 0:
                            reasoning_tokens = _pos_int(ctd.get("reasoning_tokens"))
                        otd = usage.get("output_tokens_details")
                        if isinstance(otd, dict) and _pos_int(otd.get("reasoning_tokens")) > 0:
                            reasoning_tokens = _pos_int(otd.get("reasoning_tokens"))

                choices = pkt.get("choices") or []
                if not choices:
                    continue
                if choices[0].get("finish_reason"):
                    finish_reason = str(choices[0]["finish_reason"])
                delta = choices[0].get("delta") or {}
                r_piece = delta.get("reasoning_content") or delta.get("reasoning") or ""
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

    if got_usage:
        in_toks = cache_miss if has_cache_miss else max(0, prompt_tokens - cache_read - cache_write)
        out_toks = completion_tokens
        if reasoning_tokens == 0 and reasoning_text and out_toks > 0:
            reasoning_tokens = min(out_toks, estimate_text_tokens(reasoning_text))
        total_tokens = in_toks + out_toks + cache_read + cache_write
    else:
        in_toks = estimate_text_tokens(f"{system_prompt}\n{user_prompt}")
        reasoning_tokens = estimate_text_tokens(reasoning_text)
        out_toks = estimate_text_tokens(full_text) + reasoning_tokens
        total_tokens = in_toks + out_toks

    if not full_text and reasoning_text:
        msg = "模型思考内容耗尽输出额度，未返回正文（请重试或更换模型）"
        if finish_reason:
            msg = f"{msg} [finish_reason={finish_reason}]"
        return LLMCallResult(
            content="",
            reasoning=reasoning_text,
            provider=provider,
            model=model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            tokens=total_tokens,
            input_tokens=in_toks,
            output_tokens=out_toks,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            reasoning_tokens=reasoning_tokens,
            exact_usage=got_usage,
            error=msg,
        )
    return LLMCallResult(
        content=full_text,
        reasoning=reasoning_text,
        provider=provider,
        model=model,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        tokens=max(1, total_tokens),
        input_tokens=in_toks,
        output_tokens=out_toks,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reasoning_tokens=reasoning_tokens,
        exact_usage=got_usage,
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
        "max_tokens": max(max_tokens, 4096),
        "temperature": min(1.0, temperature),
        "messages": [{"role": "user", "content": user_prompt}],
        "stream": True,
    }
    if system_prompt:
        body["system"] = system_prompt

    chunks: List[str] = []
    in_toks = 0
    out_toks = 0
    cache_read = 0
    cache_write = 0
    got_usage = False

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
                elif p_type == "message_start":
                    usage = (pkt.get("message") or {}).get("usage")
                    if isinstance(usage, dict):
                        got_usage = True
                        in_toks = _pos_int(usage.get("input_tokens"))
                        cache_read = _pos_int(usage.get("cache_read_input_tokens"))
                        cache_write = _pos_int(usage.get("cache_creation_input_tokens"))
                        out_toks = max(out_toks, _pos_int(usage.get("output_tokens")))
                elif p_type == "message_delta":
                    usage = pkt.get("usage")
                    if isinstance(usage, dict):
                        got_usage = True
                        out_toks = max(out_toks, _pos_int(usage.get("output_tokens")))
                        if in_toks == 0:
                            in_toks = _pos_int(usage.get("input_tokens"))
                        if cache_read == 0:
                            cache_read = _pos_int(usage.get("cache_read_input_tokens"))
                        if cache_write == 0:
                            cache_write = _pos_int(usage.get("cache_creation_input_tokens"))

    full_text = "".join(chunks).strip()
    total_tokens = in_toks + out_toks + cache_read + cache_write
    if not got_usage or total_tokens == 0:
        in_toks = estimate_text_tokens(f"{system_prompt}\n{user_prompt}")
        out_toks = estimate_text_tokens(full_text)
        cache_read = 0
        cache_write = 0
        total_tokens = in_toks + out_toks
        got_usage = False
    return LLMCallResult(
        content=full_text,
        provider=provider,
        model=model,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        tokens=max(1, total_tokens),
        input_tokens=in_toks,
        output_tokens=out_toks,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        exact_usage=got_usage,
    )


_NON_CHAT_PATTERNS = (
    "embedding",
    "text-embedding",
    "whisper",
    "tts-",
    "dall-e",
    "moderation",
    "rerank",
    "bge-",
    "audio-",
    "realtime",
    "transcribe",
    "image-",
    "flux",
    "sdxl",
    "stable-diffusion",
    "sora",
    "veo",
    "imagen",
    "speech",
    "omni-moderation",
)


def _is_chat_model(model_id: str) -> bool:
    low = (model_id or "").lower()
    return not any(pat in low for pat in _NON_CHAT_PATTERNS)


def _ollama_tags_url(base_url: str) -> str:
    clean = (base_url or "http://localhost:11434/v1").rstrip("/")
    if clean.endswith("/v1"):
        clean = clean[:-3]
    return f"{clean}/api/tags"


async def fetch_provider_models(
    provider: str,
    api_key: str = "",
    base_url: str = "",
    binary_path: str = "",
) -> Dict[str, Any]:
    """Fetch live model catalog from the provider's /models, Ollama /api/tags, or local subscription CLI."""
    meta = PROVIDER_CATALOG.get(provider, PROVIDER_CATALOG["custom"])
    protocol = meta.get("protocol", "openai")

    if protocol == "subscription_cli":
        from .local_cli import discover_subscription_models

        return await discover_subscription_models(provider, custom_binary_path=binary_path)

    if protocol == "manual_relay":
        models = [
            {"id": m, "name": m, "is_chat": True}
            for m in (meta.get("recommended_models") or ["ChatGPT 窗口", "Claude 窗口", "Antigravity 窗口"])
        ]
        return {"ok": True, "models": models, "message": "网页/桌面窗口接力选项", "source": "manual_relay"}

    eff_url = (base_url or meta.get("base_url") or "").rstrip("/")
    if not eff_url:
        return {"ok": False, "models": [], "message": "请先填写有效的 API Base URL"}
    if meta.get("requires_key") and not api_key:
        return {"ok": False, "models": [], "message": "请先填写对应的 API Key 后再获取模型列表"}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(18.0, connect=10.0)) as client:
            raw_items: List[Dict[str, Any]] = []

            if provider == "ollama":
                tags_url = _ollama_tags_url(eff_url)
                try:
                    r_tags = await client.get(tags_url)
                    if r_tags.status_code == 200:
                        for item in (r_tags.json().get("models") or []):
                            mid = str(item.get("name") or item.get("model") or "").strip()
                            if mid:
                                raw_items.append({"id": mid, "name": mid, "is_chat": _is_chat_model(mid), "created": 0})
                except Exception:
                    pass
                if not raw_items:
                    r_v1 = await client.get(f"{eff_url}/models")
                    if r_v1.status_code >= 400:
                        return {"ok": False, "models": [], "message": f"Ollama 获取失败 HTTP {r_v1.status_code}"}
                    for item in (r_v1.json().get("data") or []):
                        mid = str(item.get("id") or "").strip()
                        if mid:
                            raw_items.append({"id": mid, "name": mid, "is_chat": _is_chat_model(mid), "created": int(item.get("created") or 0)})

            elif protocol == "anthropic":
                headers = {
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                }
                resp = await client.get(f"{eff_url}/models?limit=100", headers=headers)
                if resp.status_code >= 400:
                    return {"ok": False, "models": [], "message": f"HTTP {resp.status_code}: {resp.text[:240]}"}
                for item in (resp.json().get("data") or []):
                    mid = str(item.get("id") or "").strip()
                    if mid:
                        disp = str(item.get("display_name") or mid).strip()
                        raw_items.append({"id": mid, "name": disp, "is_chat": _is_chat_model(mid), "created": 0})

            elif provider == "gemini" and "generativelanguage.googleapis.com" in eff_url:
                resp = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": api_key, "pageSize": 200},
                )
                if resp.status_code >= 400:
                    return {"ok": False, "models": [], "message": f"HTTP {resp.status_code}: {resp.text[:240]}"}
                for item in (resp.json().get("models") or []):
                    raw_name = str(item.get("name") or "").strip()
                    mid = raw_name[7:] if raw_name.startswith("models/") else raw_name
                    if not mid:
                        continue
                    methods = item.get("supportedGenerationMethods") or []
                    is_chat = ("generateContent" in methods) and _is_chat_model(mid)
                    disp = str(item.get("displayName") or mid).strip()
                    raw_items.append({"id": mid, "name": disp, "is_chat": is_chat, "created": 0})

            else:
                headers = {}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                if provider == "openrouter":
                    headers["HTTP-Referer"] = "https://agora-council.local"
                    headers["X-Title"] = "Agora Council"
                resp = await client.get(f"{eff_url}/models", headers=headers)
                if resp.status_code >= 400:
                    return {"ok": False, "models": [], "message": f"HTTP {resp.status_code}: {resp.text[:240]}"}
                body = resp.json()
                data_list = body.get("data") if isinstance(body, dict) else (body if isinstance(body, list) else [])
                for item in (data_list or []):
                    if not isinstance(item, dict):
                        continue
                    mid = str(item.get("id") or "").strip()
                    if mid.startswith("models/"):
                        mid = mid[7:]
                    if not mid:
                        continue
                    disp = str(item.get("name") or mid).strip()
                    created = int(item.get("created") or 0) if str(item.get("created") or "").isdigit() else 0
                    raw_items.append({"id": mid, "name": disp, "is_chat": _is_chat_model(mid), "created": created})

            seen: set[str] = set()
            deduped: List[Dict[str, Any]] = []
            for m in raw_items:
                if m["id"] not in seen:
                    seen.add(m["id"])
                    deduped.append(m)
            deduped.sort(key=lambda x: (0 if x["is_chat"] else 1, -x["created"], x["id"].lower()))
            clean_out = [{"id": m["id"], "name": m["name"], "is_chat": m["is_chat"]} for m in deduped]
            chat_cnt = sum(1 for m in clean_out if m["is_chat"])
            return {
                "ok": True,
                "models": clean_out,
                "message": f"已拉取 {len(clean_out)} 个模型（其中 {chat_cnt} 个对话模型）",
                "source": "live_api",
            }
    except Exception as exc:
        return {"ok": False, "models": [], "message": f"获取模型列表失败：{type(exc).__name__}: {exc}"}


async def test_provider_connection(
    provider: str,
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Quick live ping test for Settings UI."""
    meta = PROVIDER_CATALOG.get(provider, PROVIDER_CATALOG["openai"])
    eff_url = (base_url or meta.get("base_url") or "").rstrip("/")
    if not eff_url:
        return {"ok": False, "message": "未提供有效 API Base URL"}
    if meta.get("requires_key") and not api_key:
        return {"ok": False, "message": "请先输入对应的 API Key"}

    eff_model = (model or "").strip()
    if not eff_model:
        discovered = await fetch_provider_models(provider=provider, api_key=api_key, base_url=eff_url)
        if discovered.get("ok") and discovered.get("models"):
            chat_models = [m["id"] for m in discovered["models"] if m.get("is_chat")]
            eff_model = (chat_models or [discovered["models"][0]["id"]])[0]
        else:
            eff_model = (meta.get("recommended_models") or ["gpt-4o"])[0]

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


def _merge_usage(acc: LLMCallResult, step: LLMCallResult) -> None:
    acc.input_tokens += step.input_tokens
    acc.output_tokens += step.output_tokens
    acc.cache_read_tokens += step.cache_read_tokens
    acc.cache_write_tokens += step.cache_write_tokens
    acc.reasoning_tokens += step.reasoning_tokens
    acc.tokens += step.tokens
    acc.latency_ms += step.latency_ms
    acc.exact_usage = acc.exact_usage or step.exact_usage
    if step.reasoning:
        acc.reasoning = f"{acc.reasoning}\n{step.reasoning}".strip() if acc.reasoning else step.reasoning


async def _emit_tool_cb(cb: Optional[Callable[[Dict[str, Any]], Any]], payload: Dict[str, Any]) -> None:
    if not cb:
        return
    res = cb(payload)
    if asyncio.iscoroutine(res):
        await res


async def _universal_tool_loop(
    *,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    tool_registry: Any,
    max_tool_steps: int,
    on_chunk: Optional[Callable[[str], Any]],
    on_tool_event: Optional[Callable[[Dict[str, Any]], Any]],
    timeout_sec: float,
    bridge_hub: Any,
) -> Tuple[LLMCallResult, List[Dict[str, Any]]]:
    """Model-agnostic <tool_call> loop for local subscription CLIs & gateways without native tool_calls."""
    from .tools import parse_inline_tool_calls, strip_inline_tool_calls

    tool_guide = tool_registry.to_prompt_instructions()
    aug_sys = f"{system_prompt}\n\n{tool_guide}".strip() if tool_guide else system_prompt
    cur_user = user_prompt
    traces: List[Dict[str, Any]] = []
    acc = LLMCallResult(content="", provider=provider, model=model)

    for step in range(max_tool_steps + 1):
        is_final_forced = step == max_tool_steps
        step_sys = system_prompt if is_final_forced else aug_sys
        step_chunks: List[str] = []

        async def _capture_chunk(piece: str) -> None:
            step_chunks.append(piece)
            if is_final_forced and on_chunk:
                r = on_chunk(piece)
                if asyncio.iscoroutine(r):
                    await r

        step_res = await stream_llm_completion(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            system_prompt=step_sys,
            user_prompt=cur_user,
            temperature=temperature,
            max_tokens=max_tokens,
            on_chunk=_capture_chunk if is_final_forced else None,
            timeout_sec=timeout_sec,
            bridge_hub=bridge_hub,
        )
        _merge_usage(acc, step_res)
        if step_res.error:
            acc.error = step_res.error
            acc.content = strip_inline_tool_calls(step_res.content)
            return acc, traces

        calls = [] if is_final_forced else parse_inline_tool_calls(step_res.content)
        if not calls:
            final_text = strip_inline_tool_calls(step_res.content) or step_res.content
            acc.content = final_text
            if not is_final_forced and on_chunk and final_text:
                r = on_chunk(final_text)
                if asyncio.iscoroutine(r):
                    await r
            return acc, traces

        # Execute requested tool calls concurrently
        tool_blocks: List[str] = []
        for idx, c in enumerate(calls[:4]):
            call_id = f"tc_{step}_{idx}"
            t_name = c["name"]
            t_args = c["arguments"]
            await _emit_tool_cb(
                on_tool_event,
                {"kind": "tool_call", "call_id": call_id, "tool_name": t_name, "arguments": t_args},
            )
            exec_res = await tool_registry.execute(t_name, t_args)
            rec = {
                "call_id": call_id,
                "tool_name": t_name,
                "arguments": t_args,
                "ok": bool(exec_res.get("ok")),
                "output": str(exec_res.get("output") or ""),
                "latency_ms": int(exec_res.get("latency_ms") or 0),
            }
            traces.append(rec)
            await _emit_tool_cb(on_tool_event, {"kind": "tool_result", **rec})
            tool_blocks.append(f'<tool_result name="{t_name}" ok="{rec["ok"]}">\n{rec["output"]}\n</tool_result>')

        cur_user = (
            f"{cur_user}\n\n"
            f"【你刚才请求的工具查证结果】\n" + "\n\n".join(tool_blocks) + "\n\n"
            "请基于上述真实工具返回结果继续完成你的分析；如仍需查证可再发 <tool_call>，否则请直接输出最终中文正文（不要再包含 <tool_call> 标签）。"
        )

    return acc, traces


async def _openai_native_tool_loop(
    *,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    tool_registry: Any,
    max_tool_steps: int,
    on_chunk: Optional[Callable[[str], Any]],
    on_tool_event: Optional[Callable[[Dict[str, Any]], Any]],
    timeout_sec: float,
) -> Tuple[Optional[LLMCallResult], List[Dict[str, Any]], bool]:
    """Native OpenAI chat/completions tool-calling loop.

    Returns (result_or_None, traces, should_fallback_to_universal).
    """
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://agora-council.local"
        headers["X-Title"] = "Agora Council"

    messages: List[Dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    tools_schema = tool_registry.to_openai_tools()
    traces: List[Dict[str, Any]] = []
    acc = LLMCallResult(content="", provider=provider, model=model)
    is_reasoning_model = any(tag in model.lower() for tag in ("o1", "o3", "o4", "reasoner", "qwq"))

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=15.0)) as client:
        for step in range(max_tool_steps + 1):
            t0 = time.perf_counter()
            allow_tools = step < max_tool_steps and bool(tools_schema)
            body: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": False,
            }
            if not is_reasoning_model:
                body["temperature"] = temperature
                body["max_tokens"] = max(max_tokens, 8192) if max_tokens > 0 else 8192
            if allow_tools:
                body["tools"] = tools_schema
                body["tool_choice"] = "auto"

            resp = await client.post(url, headers=headers, json=body)
            elapsed = int((time.perf_counter() - t0) * 1000)
            if resp.status_code >= 400:
                err_txt = resp.text[:400]
                low = err_txt.lower()
                if step == 0 and resp.status_code in (400, 404, 422) and any(
                    kw in low for kw in ("tool", "function", "unsupported", "not support", "invalid")
                ):
                    return None, [], True
                acc.latency_ms += elapsed
                acc.error = f"HTTP {resp.status_code}: {err_txt}"
                return acc, traces, False

            data = resp.json()
            usage = data.get("usage") if isinstance(data, dict) else None
            step_res = LLMCallResult(content="", provider=provider, model=model, latency_ms=elapsed)
            if isinstance(usage, dict):
                pt = _pos_int(usage.get("prompt_tokens")) or _pos_int(usage.get("input_tokens"))
                ct = _pos_int(usage.get("completion_tokens")) or _pos_int(usage.get("output_tokens"))
                if pt > 0 or ct > 0:
                    step_res.exact_usage = True
                    cr = _pos_int(usage.get("prompt_cache_hit_tokens")) or _pos_int(
                        (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                        if isinstance(usage.get("prompt_tokens_details"), dict)
                        else 0
                    )
                    cw = _pos_int(usage.get("cache_creation_input_tokens"))
                    step_res.cache_read_tokens = cr
                    step_res.cache_write_tokens = cw
                    step_res.input_tokens = max(0, pt - cr - cw)
                    step_res.output_tokens = ct
                    step_res.tokens = step_res.input_tokens + ct + cr + cw

            choices = data.get("choices") or []
            if not choices:
                _merge_usage(acc, step_res)
                acc.error = "模型返回为空（无 choices）"
                return acc, traces, False

            msg = choices[0].get("message") or {}
            content_piece = str(msg.get("content") or "").strip()
            r_piece = str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
            step_res.reasoning = r_piece
            if not step_res.exact_usage:
                step_res.input_tokens = estimate_text_tokens(json.dumps(messages, ensure_ascii=False))
                step_res.output_tokens = estimate_text_tokens(content_piece) + estimate_text_tokens(r_piece)
                step_res.tokens = max(1, step_res.input_tokens + step_res.output_tokens)
            _merge_usage(acc, step_res)

            tool_calls = msg.get("tool_calls") or []
            if not tool_calls or not allow_tools:
                acc.content = content_piece
                if on_chunk and content_piece:
                    r = on_chunk(content_piece)
                    if asyncio.iscoroutine(r):
                        await r
                return acc, traces, False

            messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )
            for idx, tc in enumerate(tool_calls[:5]):
                call_id = str(tc.get("id") or f"call_{step}_{idx}")
                fn = tc.get("function") or {}
                t_name = str(fn.get("name") or "").strip()
                raw_args = fn.get("arguments") or "{}"
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                await _emit_tool_cb(
                    on_tool_event,
                    {"kind": "tool_call", "call_id": call_id, "tool_name": t_name, "arguments": parsed_args},
                )
                exec_res = await tool_registry.execute(t_name, parsed_args)
                rec = {
                    "call_id": call_id,
                    "tool_name": t_name,
                    "arguments": parsed_args,
                    "ok": bool(exec_res.get("ok")),
                    "output": str(exec_res.get("output") or ""),
                    "latency_ms": int(exec_res.get("latency_ms") or 0),
                }
                traces.append(rec)
                await _emit_tool_cb(on_tool_event, {"kind": "tool_result", **rec})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": t_name,
                        "content": rec["output"],
                    }
                )

    return acc, traces, False


async def _anthropic_native_tool_loop(
    *,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    tool_registry: Any,
    max_tool_steps: int,
    on_chunk: Optional[Callable[[str], Any]],
    on_tool_event: Optional[Callable[[Dict[str, Any]], Any]],
    timeout_sec: float,
) -> Tuple[Optional[LLMCallResult], List[Dict[str, Any]], bool]:
    url = f"{base_url.rstrip('/')}/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    messages: List[Dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    tools_schema = tool_registry.to_anthropic_tools()
    traces: List[Dict[str, Any]] = []
    acc = LLMCallResult(content="", provider=provider, model=model)

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=15.0)) as client:
        for step in range(max_tool_steps + 1):
            t0 = time.perf_counter()
            allow_tools = step < max_tool_steps and bool(tools_schema)
            body: Dict[str, Any] = {
                "model": model,
                "max_tokens": max(max_tokens, 4096),
                "temperature": min(1.0, temperature),
                "messages": messages,
            }
            if system_prompt:
                body["system"] = system_prompt
            if allow_tools:
                body["tools"] = tools_schema

            resp = await client.post(url, headers=headers, json=body)
            elapsed = int((time.perf_counter() - t0) * 1000)
            if resp.status_code >= 400:
                err_txt = resp.text[:400]
                if step == 0 and resp.status_code in (400, 422) and "tool" in err_txt.lower():
                    return None, [], True
                acc.latency_ms += elapsed
                acc.error = f"HTTP {resp.status_code}: {err_txt}"
                return acc, traces, False

            data = resp.json()
            usage = data.get("usage") if isinstance(data, dict) else None
            step_res = LLMCallResult(content="", provider=provider, model=model, latency_ms=elapsed)
            if isinstance(usage, dict):
                step_res.input_tokens = _pos_int(usage.get("input_tokens"))
                step_res.output_tokens = _pos_int(usage.get("output_tokens"))
                step_res.cache_read_tokens = _pos_int(usage.get("cache_read_input_tokens"))
                step_res.cache_write_tokens = _pos_int(usage.get("cache_creation_input_tokens"))
                step_res.tokens = (
                    step_res.input_tokens + step_res.output_tokens + step_res.cache_read_tokens + step_res.cache_write_tokens
                )
                step_res.exact_usage = step_res.tokens > 0
            _merge_usage(acc, step_res)

            blocks = data.get("content") or []
            text_parts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            tool_uses = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
            joined_text = "\n".join(p for p in text_parts if p).strip()

            if not tool_uses or not allow_tools:
                acc.content = joined_text
                if on_chunk and joined_text:
                    r = on_chunk(joined_text)
                    if asyncio.iscoroutine(r):
                        await r
                return acc, traces, False

            messages.append({"role": "assistant", "content": blocks})
            result_blocks: List[Dict[str, Any]] = []
            for idx, tu in enumerate(tool_uses[:5]):
                call_id = str(tu.get("id") or f"toolu_{step}_{idx}")
                t_name = str(tu.get("name") or "").strip()
                t_args = tu.get("input") if isinstance(tu.get("input"), dict) else {}
                await _emit_tool_cb(
                    on_tool_event,
                    {"kind": "tool_call", "call_id": call_id, "tool_name": t_name, "arguments": t_args},
                )
                exec_res = await tool_registry.execute(t_name, t_args)
                rec = {
                    "call_id": call_id,
                    "tool_name": t_name,
                    "arguments": t_args,
                    "ok": bool(exec_res.get("ok")),
                    "output": str(exec_res.get("output") or ""),
                    "latency_ms": int(exec_res.get("latency_ms") or 0),
                }
                traces.append(rec)
                await _emit_tool_cb(on_tool_event, {"kind": "tool_result", **rec})
                result_blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": rec["output"],
                        "is_error": not rec["ok"],
                    }
                )
            messages.append({"role": "user", "content": result_blocks})

    return acc, traces, False


async def complete_llm_with_tools(
    *,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.6,
    max_tokens: int = 4096,
    tool_registry: Any = None,
    max_tool_steps: int = 3,
    on_chunk: Optional[Callable[[str], Any]] = None,
    on_tool_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
    timeout_sec: float = 150.0,
    bridge_hub: Any = None,
) -> Tuple[LLMCallResult, List[Dict[str, Any]]]:
    """Execute an LLM turn equipped with tools (native OpenAI/Anthropic function calling + universal CLI fallback)."""
    if tool_registry is None or not tool_registry.list_tools():
        res = await stream_llm_completion(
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
            bridge_hub=bridge_hub,
        )
        return res, []

    protocol = PROVIDER_CATALOG.get(provider, {}).get("protocol", "openai")
    steps = max(1, min(6, int(max_tool_steps or 3)))

    try:
        if protocol == "subscription_cli":
            return await _universal_tool_loop(
                provider=provider,
                model=model,
                base_url=base_url,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                tool_registry=tool_registry,
                max_tool_steps=steps,
                on_chunk=on_chunk,
                on_tool_event=on_tool_event,
                timeout_sec=timeout_sec,
                bridge_hub=bridge_hub,
            )

        if protocol == "anthropic":
            res, traces, fb = await _anthropic_native_tool_loop(
                provider=provider,
                model=model,
                base_url=base_url,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                tool_registry=tool_registry,
                max_tool_steps=steps,
                on_chunk=on_chunk,
                on_tool_event=on_tool_event,
                timeout_sec=timeout_sec,
            )
            if not fb and res is not None:
                return res, traces
        else:
            res, traces, fb = await _openai_native_tool_loop(
                provider=provider,
                model=model,
                base_url=base_url,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                tool_registry=tool_registry,
                max_tool_steps=steps,
                on_chunk=on_chunk,
                on_tool_event=on_tool_event,
                timeout_sec=timeout_sec,
            )
            if not fb and res is not None:
                return res, traces

        # Transparent fallback to universal <tool_call> protocol when gateway rejects native `tools`
        return await _universal_tool_loop(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            tool_registry=tool_registry,
            max_tool_steps=steps,
            on_chunk=on_chunk,
            on_tool_event=on_tool_event,
            timeout_sec=timeout_sec,
            bridge_hub=bridge_hub,
        )
    except Exception as exc:
        return (
            LLMCallResult(
                content="",
                provider=provider,
                model=model,
                error=f"{type(exc).__name__}: {exc}",
            ),
            [],
        )

