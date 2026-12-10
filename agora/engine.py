"""Multi-LLM Deliberation, Blind Cross-Examination, Rebuttal & Plain-Spoken Synthesis Engine.

Supports seamless hybrid execution across:
- Official local subscription CLIs (ChatGPT `codex`, Claude `claude`, Antigravity `agy` / `gemini`)
- Remote Local Subscription Bridge (`agora_local_bridge.py`)
- Interactive Desktop / Web Clipboard Relay (`manual_relay`)
- 12 Cloud & Local HTTP API Gateways + Built-in Sandbox Demo Simulator
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple

from .bridge_hub import LocalBridgeHub, ManualRelayBroker
from .demo_simulator import (
    generate_demo_final_vote,
    generate_demo_peer_review,
    generate_demo_proposal,
    generate_demo_rebuttal,
    generate_demo_synthesis,
)
from .models import (
    CriteriaScores,
    DeliberationMode,
    DeliberationRequest,
    SeatConfig,
)
from .presets import COGNITIVE_STANCES, PROVIDER_CATALOG, get_default_seats
from .providers import (
    LLMCallResult,
    complete_llm_with_tools,
    estimate_text_tokens,
    resolve_effective_endpoint,
    stream_llm_completion,
)
from .scoring import (
    assign_blind_aliases,
    compute_consensus_scoreboard,
    parse_final_vote_output,
    parse_peer_review_output,
    parse_rebuttal_output,
    strip_reasoning_blocks,
)
from .storage import AgoraStorage
from .tools import ToolRegistry
from .token_cost import (
    TokenCostService,
    classify_billing_mode,
    compute_session_cost_summary,
)


PLAIN_STYLE_RULE = (
    "表达原则：用自然、平实、像资深同行面对面聊天一样的中文直说重点，紧扣用户给出的具体背景、数字与限制条件，"
    "给出明确判断和具体做法。禁止堆砌空洞的商学院或互联网黑话（如“杠铃策略、单向门/双向门、生态位锁定、DRI、"
    "赋能、抓手、MVP、Runway、二阶博弈”等，除非用户提问本身就是企业经营或投资话题）。"
)

CORE_AUTO_STANCES = [
    "first_principles",
    "devils_advocate",
    "pragmatic_operator",
    "long_term_strategist",
    "quant_risk",
    "user_humanist",
]


def _domain_stance_order(question: str, context: str) -> Tuple[List[str], str]:
    blob = f"{question} {context}".lower()
    scores = {
        "tech": sum(
            1
            for kw in ("架构", "数据库", "微服务", "性能", "系统", "技术", "代码", "部署", "ai", "模型", "开源", "rust", "go", "postgres", "tidb", "api")
            if kw in blob
        ),
        "biz": sum(
            1
            for kw in ("战略", "商业", "saas", "客户", "增长", "市场", "定价", "融资", "营收", "plg", "私有化", "商业化", "竞争")
            if kw in blob
        ),
        "fin": sum(
            1
            for kw in ("预算", "投资", "现金流", "成本", "赔率", "风险", "回报", "估值", "资本", "算力", "存款", "国债", "基金", "定投", "买房", "首付", "理财")
            if kw in blob
        ),
        "people": sum(
            1
            for kw in ("产品", "用户", "offer", "职业", "团队", "组织", "体验", "创业", "家庭", "合伙", "硕士", "博士", "读博", "毕业", "工作", "留学", "转行", "考研", "结婚", "生活", "孩子", "教育", "学习", "跳槽", "定居")
            if kw in blob
        ),
    }
    best = "people"
    best_val = scores["people"]
    for k in ("tech", "fin", "biz"):
        if scores[k] > best_val:
            best = k
            best_val = scores[k]

    if best == "tech":
        return (
            ["first_principles", "pragmatic_operator", "devils_advocate", "quant_risk", "long_term_strategist", "user_humanist"],
            "技术与架构议题",
        )
    if best == "fin":
        return (
            ["quant_risk", "devils_advocate", "pragmatic_operator", "long_term_strategist", "first_principles", "user_humanist"],
            "资金与风险权衡议题",
        )
    if best == "biz":
        return (
            ["long_term_strategist", "devils_advocate", "pragmatic_operator", "quant_risk", "first_principles", "user_humanist"],
            "商业与业务抉择议题",
        )
    return (
        ["first_principles", "pragmatic_operator", "devils_advocate", "long_term_strategist", "user_humanist", "quant_risk"],
        "个人发展与现实抉择议题",
    )


def _model_preferred_stances(seat: Dict[str, Any]) -> List[str]:
    blob = f"{seat.get('model', '')} {seat.get('provider', '')} {seat.get('display_name', '')}".lower()
    if any(k in blob for k in ("deepseek-reasoner", "deepseek-r1", "o1", "o3")):
        return ["quant_risk", "first_principles"]
    if any(k in blob for k in ("claude", "anthropic")):
        return ["devils_advocate", "user_humanist"]
    if any(k in blob for k in ("gemini", "antigravity")):
        return ["pragmatic_operator", "long_term_strategist"]
    if any(k in blob for k in ("codex", "chatgpt", "openai", "gpt")):
        return ["first_principles", "pragmatic_operator"]
    if any(k in blob for k in ("qwen", "kimi", "glm", "ollama")):
        return ["long_term_strategist", "quant_risk"]
    return []


def _parse_role_assignment_json(raw: str) -> Dict[str, Dict[str, Any]]:
    cleaned, _ = strip_reasoning_blocks(raw)
    txt = cleaned or raw or ""
    start = txt.find("{")
    end = txt.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        parsed = json.loads(txt[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _apply_rule_based_seat_roles(
    *,
    seats: List[Dict[str, Any]],
    question: str,
    context: str,
    mode: DeliberationMode,
    force_all: bool,
) -> Tuple[List[Dict[str, Any]], bool]:
    if mode == DeliberationMode.RED_BLUE:
        rb_order = ["blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"]
        for idx, s in enumerate(seats):
            rk = rb_order[idx % len(rb_order)]
            st = COGNITIVE_STANCES[rk]
            s["stance_id"] = rk
            s["stance_name"] = st["name"]
            s["stance_prompt"] = st["prompt"]
            s["role_reason"] = f"正反对抗自动分派：{st['short']}"
        return seats, True

    need_assign = force_all or any(s.get("stance_id", "") in ("", "auto") for s in seats)
    if not need_assign:
        return seats, False

    domain_order, domain_label = _domain_stance_order(question, context)
    used: set[str] = set()
    if not force_all:
        for s in seats:
            sid = s.get("stance_id", "")
            if sid and sid != "auto":
                used.add(sid)

    def _pick_next(prefs: List[str]) -> str:
        for p in prefs:
            if p not in used:
                used.add(p)
                return p
        for d in domain_order:
            if d not in used:
                used.add(d)
                return d
        for c in CORE_AUTO_STANCES:
            if c not in used:
                used.add(c)
                return c
        return domain_order[0]

    for s in seats:
        if not force_all and s.get("stance_id", "") not in ("", "auto"):
            continue
        picked = _pick_next(_model_preferred_stances(s))
        st = COGNITIVE_STANCES[picked]
        s["stance_id"] = picked
        s["stance_name"] = st["name"]
        s["stance_prompt"] = st["prompt"]
        s["role_reason"] = f"针对{domain_label}自动匹配：{st['short']}"

    return seats, True


def _pick_coordinator_endpoint(seats: List[Dict[str, Any]], resolved_endpoints: Dict[str, tuple]) -> Optional[tuple]:
    # Prefer fast HTTP API provider over slower local subscription CLIs when available.
    for s in seats:
        ep = resolved_endpoints.get(s["seat_id"])
        if not ep or ep[0] in ("demo", "manual_relay"):
            continue
        if PROVIDER_CATALOG.get(ep[0], {}).get("protocol") != "subscription_cli":
            return ep
    for s in seats:
        ep = resolved_endpoints.get(s["seat_id"])
        if ep and ep[0] not in ("demo", "manual_relay"):
            return ep
    return None


async def _refine_seat_roles_with_coordinator(
    *,
    seats: List[Dict[str, Any]],
    question: str,
    context: str,
    resolved_endpoints: Dict[str, tuple],
    bridge_hub: Optional[LocalBridgeHub],
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    coord_ep = _pick_coordinator_endpoint(seats, resolved_endpoints)
    if coord_ep is None:
        return seats, None

    ep_prov, ep_model, ep_url, ep_key, _ = coord_ep
    seat_desc = "\n".join(f"- {s['seat_id']}: {s['display_name']} ({s['model']})" for s in seats)
    sys_p = (
        "你是多 AI 讨论的分工协调员。请严格围绕用户提出的具体问题和背景，为每位参会 AI 分配互不重叠、接地气的分析角度。"
        "不要使用空洞的商学院或互联网黑话，仅输出严格 JSON 对象，不要附加解释。"
    )
    usr_p = (
        f"【用户问题】{question}\n【补充背景】{context}\n【参会 AI】\n{seat_desc}\n\n"
        f"可选 stance_id 仅限：{', '.join(CORE_AUTO_STANCES)}\n"
        '请输出 JSON，格式如下：\n{"seat_1":{"stance_id":"first_principles","role_title":"4-10字平实具体的角度名","focus":"用一句大白话写清该 AI 专门负责分析哪一块问题"}}'
    )
    coord_usage: Optional[Dict[str, Any]] = None
    try:
        res = await asyncio.wait_for(
            stream_llm_completion(
                provider=ep_prov,
                model=ep_model,
                base_url=ep_url,
                api_key=ep_key,
                system_prompt=sys_p,
                user_prompt=usr_p,
                temperature=0.2,
                max_tokens=2048,
                on_chunk=None,
                bridge_hub=bridge_hub,
            ),
            timeout=18.0,
        )
        if res.tokens > 0 or res.input_tokens > 0 or res.output_tokens > 0:
            tot = res.input_tokens + res.output_tokens + res.cache_read_tokens + res.cache_write_tokens
            if tot == 0:
                tot = res.tokens
            coord_usage = {
                "ts_ms": int(time.time() * 1000),
                "phase": "assign_roles",
                "seat_id": "coordinator",
                "provider": ep_prov,
                "model": ep_model,
                "billing_mode": classify_billing_mode(ep_prov),
                "input": res.input_tokens,
                "output": res.output_tokens,
                "cache_read": res.cache_read_tokens,
                "cache_write": res.cache_write_tokens,
                "reasoning": res.reasoning_tokens,
                "total": tot,
                "exact": res.exact_usage,
            }
        if not res.error and res.content.strip():
            parsed = _parse_role_assignment_json(res.content)
            used_live: set[str] = set()
            for s in seats:
                entry = parsed.get(s["seat_id"])
                if not isinstance(entry, dict):
                    continue
                st_id = str(entry.get("stance_id", "")).strip()
                if st_id not in COGNITIVE_STANCES or st_id in used_live:
                    continue
                used_live.add(st_id)
                st_meta = COGNITIVE_STANCES[st_id]
                s["stance_id"] = st_id
                title = str(entry.get("role_title", "")).strip()
                s["stance_name"] = title if title and len(title) <= 18 else st_meta["name"]
                focus = str(entry.get("focus", "")).strip()
                if focus:
                    s["role_reason"] = focus
                    s["stance_prompt"] = f"【你的负责角度】{focus}"
                else:
                    s["stance_prompt"] = st_meta["prompt"]
    except Exception:
        pass

    return seats, coord_usage


async def _auto_assign_seat_roles(
    *,
    seats: List[Dict[str, Any]],
    question: str,
    context: str,
    mode: DeliberationMode,
    resolved_endpoints: Dict[str, tuple],
    bridge_hub: Optional[LocalBridgeHub],
    force_all: bool,
) -> Tuple[List[Dict[str, Any]], bool]:
    """Assign distinct, complementary, domain-aware roles to each participating AI."""
    seats, assigned = _apply_rule_based_seat_roles(
        seats=seats, question=question, context=context, mode=mode, force_all=force_all
    )
    if not assigned or mode == DeliberationMode.RED_BLUE:
        return seats, assigned
    seats, _ = await _refine_seat_roles_with_coordinator(
        seats=seats,
        question=question,
        context=context,
        resolved_endpoints=resolved_endpoints,
        bridge_hub=bridge_hub,
    )
    return seats, True


def _prepare_seats(req: DeliberationRequest, raw_settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    if req.seats and len(req.seats) >= 2:
        seats = [s.model_dump() if isinstance(s, SeatConfig) else dict(s) for s in req.seats]
    else:
        saved = raw_settings.get("default_seats") or get_default_seats()
        seats = [dict(s) for s in saved]

    for idx, s in enumerate(seats):
        s["seat_id"] = s.get("seat_id") or f"seat_{idx + 1}"
        st_id = s.get("stance_id", "first_principles")
        if st_id in COGNITIVE_STANCES:
            s["stance_name"] = s.get("stance_name") or COGNITIVE_STANCES[st_id]["name"]
            s["stance_prompt"] = s.get("stance_prompt") or COGNITIVE_STANCES[st_id]["prompt"]
        elif st_id != "auto":
            s["stance_name"] = s.get("stance_name") or COGNITIVE_STANCES["first_principles"]["name"]
            s["stance_prompt"] = s.get("stance_prompt") or COGNITIVE_STANCES["first_principles"]["prompt"]
        s["temperature"] = float(s.get("temperature", 0.6))

    if req.mode == DeliberationMode.RED_BLUE:
        rb_order = ["blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"]
        for idx, s in enumerate(seats):
            rk = rb_order[idx % len(rb_order)]
            s["stance_id"] = rk
            s["stance_name"] = COGNITIVE_STANCES[rk]["name"]
            s["stance_prompt"] = COGNITIVE_STANCES[rk]["prompt"]
    return seats


async def _simulate_streaming_chunks(
    text: str,
    emit_cb: Callable[[str], Any],
    chunk_size: int = 32,
    delay_sec: float = 0.012,
) -> None:
    for i in range(0, len(text), chunk_size):
        piece = text[i : i + chunk_size]
        res = emit_cb(piece)
        if asyncio.iscoroutine(res):
            await res
        await asyncio.sleep(delay_sec)


async def _execute_model_turn(
    *,
    ep: tuple,
    seat_id: str,
    seat_name: str,
    phase_label: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    demo_fn: Callable[[], str],
    event_queue: asyncio.Queue,
    on_chunk: Optional[Callable[[str], Any]] = None,
    stagger_idx: int = 0,
    bridge_hub: Optional[LocalBridgeHub] = None,
    relay_broker: Optional[ManualRelayBroker] = None,
    tool_registry: Optional[ToolRegistry] = None,
    max_tool_steps: int = 3,
    phase_key: str = "",
    question_hint: str = "",
) -> LLMCallResult:
    """Unified dispatcher for Demo, Manual Clipboard Relay, Local Subscription CLI, Bridge, and HTTP APIs (with optional tools)."""
    ep_prov, ep_model, ep_url, ep_key, _ = ep

    async def _forward_tool_ev(ev: Dict[str, Any]) -> None:
        kind = ev.get("kind", "tool_call")
        pkt = {
            "type": kind,
            "phase": phase_key or phase_label,
            "seat_id": seat_id,
            "seat_name": seat_name,
            "call_id": ev.get("call_id", ""),
            "tool_name": ev.get("tool_name", ""),
            "arguments": ev.get("arguments") or {},
        }
        if kind == "tool_result":
            pkt["ok"] = bool(ev.get("ok"))
            pkt["output"] = str(ev.get("output") or "")
            pkt["latency_ms"] = int(ev.get("latency_ms") or 0)
        await event_queue.put(pkt)

    # 1. Explicit offline Sandbox Demo (executes real zero-network local tools when tools are armed!)
    if ep_prov == "demo":
        t0 = time.perf_counter()
        demo_traces: List[Dict[str, Any]] = []
        evidence_note = ""
        if tool_registry is not None and phase_key == "propose" and stagger_idx < 2:
            avail = set(tool_registry.tools.keys())
            picked_tool: Optional[Tuple[str, Dict[str, Any]]] = None
            if stagger_idx == 0 and "calculate" in avail:
                import re as _re

                nums = _re.findall(r"\d+(?:\.\d+)?", question_hint or "")
                if len(nums) >= 2:
                    picked_tool = ("calculate", {"expression": f"{nums[0]} * {nums[1]}"})
                elif "current_time" in avail:
                    picked_tool = ("current_time", {"utc_offset_hours": 8})
                else:
                    picked_tool = ("calculate", {"expression": "compound(100, 0.08, 3)"})
            elif stagger_idx == 0 and "current_time" in avail:
                picked_tool = ("current_time", {"utc_offset_hours": 8})
            elif stagger_idx == 1 and "query_past_decisions" in avail:
                picked_tool = ("query_past_decisions", {"query": (question_hint or "")[:12], "limit": 3})

            if picked_tool:
                t_name, t_args = picked_tool
                call_id = f"demo_{seat_id}_0"
                await _forward_tool_ev({"kind": "tool_call", "call_id": call_id, "tool_name": t_name, "arguments": t_args})
                exec_res = await tool_registry.execute(t_name, t_args)
                rec = {
                    "call_id": call_id,
                    "phase": phase_key,
                    "seat_id": seat_id,
                    "seat_name": seat_name,
                    "tool_name": t_name,
                    "arguments": t_args,
                    "ok": bool(exec_res.get("ok")),
                    "output": str(exec_res.get("output") or ""),
                    "latency_ms": int(exec_res.get("latency_ms") or 0),
                }
                demo_traces.append(rec)
                await _forward_tool_ev({"kind": "tool_result", **rec})
                first_line = rec["output"].splitlines()[0] if rec["output"] else ""
                if first_line:
                    evidence_note = f"> **工具核验（`{t_name}`）**：{first_line}\n\n"

        demo_text = evidence_note + demo_fn()
        await asyncio.sleep(0.06 * stagger_idx)
        if on_chunk:
            await _simulate_streaming_chunks(demo_text, on_chunk)
        return LLMCallResult(
            content=demo_text,
            provider="demo",
            model=ep_model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            tokens=max(1, len(demo_text) // 2),
            tool_traces=demo_traces,
        )

    # 2. Interactive Desktop / Web Subscription Relay
    if ep_prov == "manual_relay":
        t0 = time.perf_counter()
        if relay_broker is None:
            demo_text = demo_fn()
            return LLMCallResult(content=demo_text, provider="demo", model=ep_model, tokens=len(demo_text) // 2)

        combined_prompt = f"【角色与要求】\n{system_prompt}\n\n{user_prompt}" if system_prompt else user_prompt
        meta = relay_broker.create_relay(
            phase_label=phase_label,
            seat_id=seat_id,
            seat_name=seat_name,
            target_app=ep_model or seat_name,
            combined_prompt=combined_prompt,
        )
        await event_queue.put({"type": "manual_relay_needed", "relay": meta})
        pasted_text, use_fallback = await relay_broker.wait_for_relay(meta["relay_id"])
        await event_queue.put({"type": "manual_relay_done", "relay_id": meta["relay_id"]})

        final_text = demo_fn() if (use_fallback or not pasted_text) else pasted_text
        if on_chunk:
            await _simulate_streaming_chunks(final_text, on_chunk, chunk_size=48, delay_sec=0.005)
        in_tok = estimate_text_tokens(combined_prompt)
        out_tok = estimate_text_tokens(final_text)
        return LLMCallResult(
            content=final_text,
            provider="manual_relay",
            model=ep_model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            tokens=max(1, in_tok + out_tok),
            input_tokens=in_tok,
            output_tokens=out_tok,
            exact_usage=False,
        )

    # 3. LIVE model execution — NEVER substitute fake demo simulator prose on failure!
    if tool_registry is not None and tool_registry.list_tools():
        res, raw_traces = await complete_llm_with_tools(
            provider=ep_prov,
            model=ep_model,
            base_url=ep_url,
            api_key=ep_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            tool_registry=tool_registry,
            max_tool_steps=max_tool_steps,
            on_chunk=on_chunk,
            on_tool_event=_forward_tool_ev,
            bridge_hub=bridge_hub,
        )
        enriched_traces = [
            {**tr, "phase": phase_key or phase_label, "seat_id": seat_id, "seat_name": seat_name}
            for tr in raw_traces
        ]
        res.tool_traces = enriched_traces
        if not res.error and not res.content.strip():
            res.error = "模型返回为空，未生成有效内容"
        return res

    res = await stream_llm_completion(
        provider=ep_prov,
        model=ep_model,
        base_url=ep_url,
        api_key=ep_key,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        on_chunk=on_chunk,
        bridge_hub=bridge_hub,
    )
    if (res.error or not res.content.strip()) and res.latency_ms < 60000:
        retry_res = await stream_llm_completion(
            provider=ep_prov,
            model=ep_model,
            base_url=ep_url,
            api_key=ep_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            on_chunk=on_chunk,
            bridge_hub=bridge_hub,
        )
        retry_res.latency_ms += res.latency_ms
        res = retry_res

    if not res.error and not res.content.strip():
        res.error = "模型返回为空，未生成有效内容"
    return res


async def run_deliberation_stream(
    req: DeliberationRequest,
    storage: AgoraStorage,
    prior_session: Optional[Dict[str, Any]] = None,
    bridge_hub: Optional[LocalBridgeHub] = None,
    relay_broker: Optional[ManualRelayBroker] = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Execute the multi-AI deliberation pipeline and yield real-time SSE event dicts."""
    t_start = time.perf_counter()
    raw_settings = storage.get_settings_raw()
    seats = _prepare_seats(req, raw_settings)

    resolved_endpoints: Dict[str, tuple] = {}
    any_live = False
    for idx, s in enumerate(seats):
        ep = resolve_effective_endpoint(
            s["provider"], s["model"], raw_settings, seat_index=idx, bridge_hub=bridge_hub
        )
        resolved_endpoints[s["seat_id"]] = ep
        s["effective_provider"] = ep[0]
        s["effective_model"] = ep[1]
        s["routed_note"] = ep[4]
        if ep[0] != "demo":
            any_live = True

    effective_context = req.context.strip()
    if prior_session:
        prev_syn = (prior_session.get("synthesis") or {}).get("content", "")
        lineage_header = (
            f"【前序讨论背景】原问题：{prior_session.get('question', '')}\n"
            f"前序结论摘要：\n{prev_syn[:1600]}\n\n"
            f"【本轮新增条件/追问】：{req.question}"
        )
        effective_context = f"{lineage_header}\n{effective_context}".strip()

    seats, roles_auto_assigned = _apply_rule_based_seat_roles(
        seats=seats,
        question=req.question,
        context=effective_context,
        mode=req.mode,
        force_all=bool(req.auto_assign_roles),
    )

    session = storage.create_session(
        question=req.question,
        context=effective_context,
        mode=req.mode.value,
        live_mode=any_live,
        seats=seats,
        parent_session_id=req.parent_session_id,
    )
    session_id = session["session_id"]

    seat_to_alias = assign_blind_aliases([s["seat_id"] for s in seats], session_id)
    alias_to_seat: Dict[str, Dict[str, Any]] = {}
    for s in seats:
        alias = seat_to_alias[s["seat_id"]]
        s["alias"] = alias
        alias_to_seat[alias] = s
    ordered_aliases = sorted(alias_to_seat.keys())
    session["aliases"] = seat_to_alias

    phases_plan = (
        ["propose", "critique", "synthesize"]
        if req.mode == DeliberationMode.FAST_COUNCIL
        else ["propose", "critique", "rebuttal", "vote", "synthesize"]
    )

    usage_calls: List[Dict[str, Any]] = []
    active_usd_cny = float(TokenCostService(storage.db_path.parent).get_cached_or_fallback_rate()["usdToCny"])

    def _build_metrics() -> Dict[str, Any]:
        m = compute_session_cost_summary(usage_calls, active_usd_cny)
        m["duration_sec"] = round(time.perf_counter() - t_start, 2)
        m["convergence_curve"] = session["metrics"].get("convergence_curve", [])
        return m

    def _sync_usage_into_session() -> Dict[str, Any]:
        session["usage_calls"] = list(usage_calls)
        m = _build_metrics()
        session["metrics"] = m
        return m

    def _make_usage_record(phase: str, seat_id: str, provider: str, model: str, res: LLMCallResult) -> Optional[Dict[str, Any]]:
        bm = classify_billing_mode(provider)
        if bm == "demo":
            return None
        in_t = res.input_tokens
        out_t = res.output_tokens
        cr_t = res.cache_read_tokens
        cw_t = res.cache_write_tokens
        r_t = res.reasoning_tokens
        tot = in_t + out_t + cr_t + cw_t
        if tot == 0 and res.tokens > 0:
            out_t = max(1, res.tokens // 2)
            in_t = max(0, res.tokens - out_t)
            tot = in_t + out_t
        if tot <= 0:
            return None
        return {
            "ts_ms": int(time.time() * 1000),
            "phase": phase,
            "seat_id": seat_id,
            "provider": provider,
            "model": model,
            "billing_mode": bm,
            "input": in_t,
            "output": out_t,
            "cache_read": cr_t,
            "cache_write": cw_t,
            "reasoning": r_t,
            "total": tot,
            "exact": bool(res.exact_usage),
        }

    tools_cfg = raw_settings.get("tools_config") or {}
    tools_enabled = bool(req.enable_tools) if req.enable_tools is not None else False
    max_tool_steps = int(req.max_tool_steps or tools_cfg.get("max_steps") or 3)
    tool_registry: Optional[ToolRegistry] = None
    available_tool_names: List[str] = []
    if tools_enabled and tools_cfg.get("enabled", True):
        reg = ToolRegistry(tools_cfg, storage=storage)
        await reg.load_mcp_tools()
        if req.allowed_tools:
            reg.filter_allowed(req.allowed_tools)
        if reg.list_tools():
            tool_registry = reg
            available_tool_names = [t["name"] for t in reg.list_tools()]

    session_tool_calls: List[Dict[str, Any]] = []

    def _verified_evidence_block() -> str:
        ok_calls = [tc for tc in session_tool_calls if tc.get("ok") and (tc.get("output") or "").strip()]
        if not ok_calls:
            return ""
        lines = []
        for idx, tc in enumerate(ok_calls[:12], 1):
            args_s = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
            out_s = str(tc.get("output") or "").strip().replace("\n", " ")[:320]
            lines.append(f"{idx}. [{tc.get('seat_name', '')}] `{tc.get('tool_name', '')}({args_s})` → {out_s}")
        return "\n".join(lines)

    yield {
        "type": "session_init",
        "session_id": session_id,
        "live_mode": any_live,
        "mode": req.mode.value,
        "rebuttal_rounds": req.rebuttal_rounds if req.mode != DeliberationMode.FAST_COUNCIL else 0,
        "phases": phases_plan,
        "seats": seats,
        "roles_auto_assigned": roles_auto_assigned,
        "tools_enabled": tool_registry is not None,
        "available_tools": available_tool_names,
    }

    if (
        roles_auto_assigned
        and req.mode != DeliberationMode.RED_BLUE
        and any_live
        and _pick_coordinator_endpoint(seats, resolved_endpoints) is not None
    ):
        yield {
            "type": "phase_start",
            "phase": "assign_roles",
            "title": "准备中 · 自动分配讨论视角",
            "subtitle": "正在根据你的具体问题，为每位参会 AI 分配互不重叠的分析角度…",
        }
        seats, coord_usage = await _refine_seat_roles_with_coordinator(
            seats=seats,
            question=req.question,
            context=effective_context,
            resolved_endpoints=resolved_endpoints,
            bridge_hub=bridge_hub,
        )
        if coord_usage and coord_usage.get("billing_mode") != "demo" and coord_usage.get("total", 0) > 0:
            usage_calls.append(coord_usage)
            yield {"type": "usage_update", "metrics": _build_metrics()}
        for s in seats:
            alias_to_seat[s["alias"]] = s
        session["seats"] = seats
        _sync_usage_into_session()
        storage.save_session_payload(session)

    if roles_auto_assigned:
        yield {"type": "roles_assigned", "seats": seats}

    total_tokens = 0
    total_calls = 0

    # =========================================================================
    # PHASE 1: INDEPENDENT PROPOSALS
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "propose",
        "title": "阶段一 · 独立发表观点",
        "subtitle": (
            f"各位 AI 互不可见、独立作答（已装备 {len(available_tool_names)} 项查证工具，可自主检索与验算）。"
            if tool_registry is not None
            else "各位 AI 互不可见、独立作答，避免互相跟风。"
        ),
    }

    q_phase1: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _run_proposal(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
        sid = seat["seat_id"]
        sys_prompt = (
            f"你是一位参与多 AI 讨论的顾问，本次你负责从【{seat['stance_name']}】的角度帮用户分析问题。\n"
            f"{seat['stance_prompt']}\n"
            f"{PLAIN_STYLE_RULE}\n"
            "请用中文 Markdown 输出 350–600 字的独立建议：先一句话亮明你的核心判断，再结合用户给出的具体条件讲清理由、关键风险和眼下能做的事。不要客套，不要照搬题目废话。"
        )
        usr_prompt = f"【用户的问题】\n{req.question}"
        if effective_context:
            usr_prompt += f"\n\n【用户的具体背景与限制条件】\n{effective_context}"

        async def _emit_delta(delta: str) -> None:
            await q_phase1.put({"type": "seat_stream", "phase": "propose", "seat_id": sid, "delta": delta})

        res = await _execute_model_turn(
            ep=resolved_endpoints[sid],
            seat_id=sid,
            seat_name=seat["display_name"],
            phase_label="阶段一 · 独立观点",
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            temperature=seat["temperature"],
            max_tokens=4096,
            demo_fn=lambda: generate_demo_proposal(req.question, effective_context, seat, idx),
            event_queue=q_phase1,
            on_chunk=_emit_delta,
            stagger_idx=idx,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
            tool_registry=tool_registry,
            max_tool_steps=max_tool_steps,
            phase_key="propose",
            question_hint=f"{req.question} {effective_context}",
        )
        failed = bool(res.error) or not res.content.strip()
        cleaned, extracted_think = strip_reasoning_blocks(res.content)
        rec = {
            "seat_id": sid,
            "display_name": seat["display_name"],
            "provider": seat["effective_provider"],
            "model": seat["effective_model"],
            "stance_name": seat["stance_name"],
            "alias": seat["alias"],
            "content": cleaned or res.content,
            "reasoning": res.reasoning or extracted_think,
            "latency_ms": res.latency_ms,
            "tokens": res.tokens,
            "routed_note": seat["routed_note"],
            "tool_calls": res.tool_traces,
            "failed": failed,
            "error": res.error or "",
        }
        u_rec = _make_usage_record("propose", sid, seat["effective_provider"], seat["effective_model"], res)
        if u_rec:
            usage_calls.append(u_rec)
            await q_phase1.put({"type": "usage_update", "metrics": _build_metrics()})
        await q_phase1.put({"type": "proposal_ready", "proposal": rec})
        return rec

    tasks_p1 = [asyncio.create_task(_run_proposal(i, s)) for i, s in enumerate(seats)]

    async def _close_q1() -> None:
        await asyncio.gather(*tasks_p1)
        await q_phase1.put(None)

    closer_p1 = asyncio.create_task(_close_q1())
    proposals_map: Dict[str, Dict[str, Any]] = {}
    while True:
        ev = await q_phase1.get()
        if ev is None:
            break
        if ev["type"] == "proposal_ready":
            prop = ev["proposal"]
            proposals_map[prop["seat_id"]] = prop
            if prop.get("tool_calls"):
                session_tool_calls.extend(prop["tool_calls"])
            total_tokens += prop.get("tokens", 0)
            total_calls += 1
        yield ev
    await closer_p1

    session["proposals"] = [proposals_map[s["seat_id"]] for s in seats if s["seat_id"] in proposals_map]
    session["tool_calls"] = list(session_tool_calls)
    _sync_usage_into_session()
    storage.save_session_payload(session)

    healthy_seats: List[Dict[str, Any]] = []
    healthy_aliases: List[str] = []
    failed_notes: List[str] = []
    for s in seats:
        p = proposals_map.get(s["seat_id"])
        if p and not p.get("failed") and (p.get("content") or "").strip():
            healthy_seats.append(s)
            healthy_aliases.append(s["alias"])
        else:
            err_msg = (p.get("error") if p else "") or "未返回内容"
            failed_notes.append(f"- **{s['display_name']}**（{s['effective_model']}）：`{err_msg}`")
    healthy_aliases.sort()

    if len(healthy_aliases) == 0:
        err_body = (
            "### 本次讨论未能完成\n\n"
            "所有参会模型在第一阶段均调用失败，系统已停止后续步骤（不会用模拟内容冒充真实回答）：\n\n"
            + "\n".join(failed_notes)
            + "\n\n请前往「模型与连接设置」点击对应模型旁的「测试」排查登录状态、路径或 API 配额后重试。"
        )
        syn_rec = {
            "arbiter_name": "系统诊断提示",
            "provider": "error",
            "model": "",
            "content": err_body,
            "latency_ms": 0,
            "tokens": 0,
            "failed": True,
        }
        session["synthesis"] = syn_rec
        session["status"] = "error"
        m = _sync_usage_into_session()
        if not any_live:
            m["total_tokens"] = total_tokens
            m["total_calls"] = total_calls
        storage.save_session_payload(session)
        yield {"type": "synthesis_ready", "synthesis": syn_rec}
        yield {"type": "session_complete", "session_id": session_id, "metrics": session["metrics"], "consensus_index": 0, "kendalls_w": 0}
        return

    if len(healthy_aliases) == 1:
        only_seat = healthy_seats[0]
        only_prop = proposals_map[only_seat["seat_id"]]["content"]
        note = (
            f"> **提示**：本次仅有 **{only_seat['display_name']}** 成功返回有效观点，其余席位调用失败，因此跳过了互相挑刺与投票阶段，直接呈现该模型的真实建议：\n>\n"
            + "\n".join(failed_notes)
            + f"\n\n---\n\n{only_prop}"
        )
        syn_rec = {
            "arbiter_name": f"单席真实结论（{only_seat['display_name']}）",
            "provider": only_seat["effective_provider"],
            "model": only_seat["effective_model"],
            "content": note,
            "latency_ms": 0,
            "tokens": 0,
        }
        session["synthesis"] = syn_rec
        session["status"] = "completed"
        m = _sync_usage_into_session()
        if not any_live:
            m["total_tokens"] = total_tokens
            m["total_calls"] = total_calls
        storage.save_session_payload(session)
        yield {"type": "synthesis_ready", "synthesis": syn_rec}
        yield {"type": "session_complete", "session_id": session_id, "metrics": session["metrics"], "consensus_index": 100, "kendalls_w": 1.0}
        return

    # =========================================================================
    # PHASE 2: BLIND PEER CRITIQUE
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "critique",
        "title": "阶段二 · 匿名互评与挑刺",
        "subtitle": "隐去模型名字（代号 Alpha/Beta/Gamma），互相找出盲点、不现实的前提并打分排序。",
        "seats": healthy_seats,
    }

    anonymized_bundle = "\n\n---\n\n".join(
        f"## 方案 {alias}\n\n{proposals_map[alias_to_seat[alias]['seat_id']]['content']}"
        for alias in healthy_aliases
    )

    q_phase2: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _run_peer_review(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
        sid = seat["seat_id"]
        sys_prompt = (
            f"你是一位实话实说的匿名评审，从【{seat['stance_name']}】角度审阅所有方案。\n"
            f"{PLAIN_STYLE_RULE}\n"
            "请用大白话直指每个方案最实在的优点和最要命的漏洞或盲区，并客观打分排序（不要因为某个方案像你刚才的写法就偏心排第一，如果其他方案整体更扎实或更切中要害，请大方排在前面），仅输出严格 JSON。"
        )
        ctx_part = f"\n【用户背景】\n{effective_context}\n\n" if effective_context else "\n"
        usr_prompt = (
            f"【用户问题】\n{req.question}\n{ctx_part}"
            f"【待评审的匿名方案】\n{anonymized_bundle}\n\n"
            f"请对全部方案（{', '.join(healthy_aliases)}）按 1-10 分打分（logic 逻辑、feasibility 可行性、risk_control 风险把控、insight 洞察）并从高到低排序，输出严格 JSON：\n"
            f'```json\n{{"evaluations":[{{"alias":"{healthy_aliases[0]}","scores":{{"logic":8.5,"feasibility":8.0,"risk_control":8.0,"insight":8.5}},"merit":"用一两句大白话说清最实在的优点","flaw":"用一两句大白话直指最关键的盲点或脱离实际之处"}}],"ranking":{json.dumps(healthy_aliases)}}}\n```'
        )

        res = await _execute_model_turn(
            ep=resolved_endpoints[sid],
            seat_id=sid,
            seat_name=seat["display_name"],
            phase_label="阶段二 · 匿名互评",
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            temperature=0.3,
            max_tokens=4096,
            demo_fn=lambda: generate_demo_peer_review(seat, seat["alias"], healthy_aliases, session_id),
            event_queue=q_phase2,
            stagger_idx=idx,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
        )
        failed = bool(res.error) or not res.content.strip()
        if failed:
            critiques_dump: List[Dict[str, Any]] = []
            ranking: List[str] = []
        else:
            critiques, ranking = parse_peer_review_output(res.content, healthy_aliases)
            critiques_dump = [c.model_dump() for c in critiques]
        rec = {
            "reviewer_seat_id": sid,
            "reviewer_name": seat["display_name"],
            "reviewer_model": seat["effective_model"],
            "reviewer_stance": seat["stance_name"],
            "critiques": critiques_dump,
            "ranking": ranking,
            "latency_ms": res.latency_ms,
            "tokens": res.tokens,
            "failed": failed,
            "error": res.error or "",
        }
        u_rec = _make_usage_record("critique", sid, seat["effective_provider"], seat["effective_model"], res)
        if u_rec:
            usage_calls.append(u_rec)
            await q_phase2.put({"type": "usage_update", "metrics": _build_metrics()})
        await q_phase2.put({"type": "review_ready", "review": rec})
        return rec

    tasks_p2 = [asyncio.create_task(_run_peer_review(i, s)) for i, s in enumerate(healthy_seats)]

    async def _close_q2() -> None:
        await asyncio.gather(*tasks_p2)
        await q_phase2.put(None)

    closer_p2 = asyncio.create_task(_close_q2())
    reviews_list: List[Dict[str, Any]] = []
    while True:
        ev = await q_phase2.get()
        if ev is None:
            break
        if ev["type"] == "review_ready":
            reviews_list.append(ev["review"])
            total_tokens += ev["review"].get("tokens", 0)
            total_calls += 1
        yield ev
    await closer_p2

    session["peer_reviews"] = reviews_list
    valid_reviews = [r for r in reviews_list if not r.get("failed") and r.get("ranking")]
    init_rankings = [r["ranking"] for r in valid_reviews]
    init_criteria_maps: List[Dict[str, CriteriaScores]] = [
        {c["target_alias"]: CriteriaScores(**c["scores"]) for c in r["critiques"]}
        for r in valid_reviews
    ]

    initial_scoreboard = compute_consensus_scoreboard(
        aliases=healthy_aliases,
        alias_to_seat=alias_to_seat,
        rankings=init_rankings,
        criteria_maps=init_criteria_maps,
    )
    session["initial_scoreboard"] = initial_scoreboard
    session["metrics"]["convergence_curve"].append(
        {
            "stage": "盲评初筛",
            "consensus_index": initial_scoreboard["consensus_index"],
            "kendalls_w": initial_scoreboard["kendalls_w"],
        }
    )
    storage.save_session_payload(session)
    yield {"type": "scoreboard_update", "stage": "initial", "scoreboard": initial_scoreboard}

    latest_proposals_by_alias: Dict[str, str] = {
        alias: proposals_map[alias_to_seat[alias]["seat_id"]]["content"]
        for alias in healthy_aliases
    }
    final_scoreboard = initial_scoreboard
    rebuttal_highlights: List[str] = []

    # =========================================================================
    # PHASE 3 & 4: REBUTTAL & FINAL VOTE
    # =========================================================================
    if req.mode != DeliberationMode.FAST_COUNCIL:
        yield {
            "type": "phase_start",
            "phase": "rebuttal",
            "title": f"阶段三 · 正面回应与观点修正（共 {req.rebuttal_rounds} 轮）",
            "subtitle": "各位 AI 直面其他人的批评：不同意的直接反驳，对方说中要害的坦诚吸收并完善自己的建议。",
            "seats": healthy_seats,
        }

        critiques_for_alias: Dict[str, List[str]] = {a: [] for a in healthy_aliases}
        for rev in valid_reviews:
            for c in rev["critiques"]:
                t_alias = c["target_alias"]
                if t_alias in critiques_for_alias and c.get("flaw"):
                    critiques_for_alias[t_alias].append(
                        f"- 批评：{c['flaw']}（认可优点：{c.get('merit', '无')}）"
                    )

        for r_num in range(1, req.rebuttal_rounds + 1):
            yield {"type": "rebuttal_round_start", "round_num": r_num, "seats": healthy_seats}
            q_reb: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

            current_arena_snapshot = "\n\n---\n\n".join(
                f"### 方案 {a} 当前观点\n{latest_proposals_by_alias[a]}" for a in healthy_aliases
            )

            async def _run_rebuttal(idx: int, seat: Dict[str, Any], round_idx: int) -> Dict[str, Any]:
                sid = seat["seat_id"]
                my_alias = seat["alias"]

                async def _emit_reb_delta(delta: str) -> None:
                    await q_reb.put(
                        {"type": "seat_stream", "phase": f"rebuttal_{round_idx}", "seat_id": sid, "delta": delta}
                    )

                incoming_flaws = "\n".join(critiques_for_alias.get(my_alias, [])) or "- 暂无特定质疑，请结合其他方案补充完善你的建议。"
                sys_prompt = (
                    f"你是方案 {my_alias} 的作者（负责角度：{seat['stance_name']}）。不要盲目附和别人！"
                    "对方没看懂或说得不对的地方请直接反驳（DEFEND）；如果别人确实指出了你的盲区或有更好的思路，"
                    "请坦诚吸收并修改你的建议（INTEGRATE 或 PIVOT）。\n"
                    f"{PLAIN_STYLE_RULE}\n请输出严格 JSON。"
                )
                ctx_part = f"\n【用户背景】\n{effective_context}\n\n" if effective_context else "\n"
                usr_prompt = (
                    f"【用户问题】\n{req.question}\n{ctx_part}"
                    f"【当前各方观点】\n{current_arena_snapshot}\n\n"
                    f"【其他人对你（方案 {my_alias}）的批评】\n{incoming_flaws}\n\n"
                    "请按严格 JSON 输出你的回应与修正版建议（stance_action 仅限 DEFEND / INTEGRATE / PIVOT，refined_proposal 用平实中文写 250–400 字）：\n"
                    '```json\n{"stance_action":"INTEGRATE","key_rebuttal":"你坚持的核心判断或对不合理质疑的反驳（60-120字）","concessions":"你认同并吸收的其他人观点（60-120字）","refined_proposal":"修正后的完整核心建议（Markdown）","confidence":85}\n```'
                )

                res = await _execute_model_turn(
                    ep=resolved_endpoints[sid],
                    seat_id=sid,
                    seat_name=seat["display_name"],
                    phase_label=f"阶段三 · 第 {round_idx} 轮交锋",
                    system_prompt=sys_prompt,
                    user_prompt=usr_prompt,
                    temperature=0.5,
                    max_tokens=4096,
                    demo_fn=lambda: generate_demo_rebuttal(req.question, effective_context, seat, my_alias, round_idx),
                    event_queue=q_reb,
                    on_chunk=_emit_reb_delta,
                    stagger_idx=idx,
                    bridge_hub=bridge_hub,
                    relay_broker=relay_broker,
                    tool_registry=tool_registry,
                    max_tool_steps=min(2, max_tool_steps),
                    phase_key=f"rebuttal_{round_idx}",
                    question_hint=req.question,
                )
                failed = bool(res.error) or not res.content.strip()
                if failed:
                    turn_rec = {
                        "round_num": round_idx,
                        "seat_id": sid,
                        "seat_name": seat["display_name"],
                        "model": seat["effective_model"],
                        "stance_name": seat["stance_name"],
                        "alias": my_alias,
                        "stance_action": "ERROR",
                        "key_rebuttal": "",
                        "concessions": "",
                        "refined_proposal": "",
                        "confidence": 0,
                        "latency_ms": res.latency_ms,
                        "tokens": res.tokens,
                        "tool_calls": res.tool_traces,
                        "failed": True,
                        "error": res.error or "",
                    }
                else:
                    parsed = parse_rebuttal_output(res.content)
                    turn_rec = {
                        "round_num": round_idx,
                        "seat_id": sid,
                        "seat_name": seat["display_name"],
                        "model": seat["effective_model"],
                        "stance_name": seat["stance_name"],
                        "alias": my_alias,
                        "stance_action": parsed["stance_action"],
                        "key_rebuttal": parsed["key_rebuttal"],
                        "concessions": parsed["concessions"],
                        "refined_proposal": parsed["refined_proposal"],
                        "confidence": parsed["confidence"],
                        "latency_ms": res.latency_ms,
                        "tokens": res.tokens,
                        "tool_calls": res.tool_traces,
                        "failed": False,
                        "error": "",
                    }
                u_rec = _make_usage_record("rebuttal", sid, seat["effective_provider"], seat["effective_model"], res)
                if u_rec:
                    usage_calls.append(u_rec)
                    await q_reb.put({"type": "usage_update", "metrics": _build_metrics()})
                await q_reb.put({"type": "rebuttal_ready", "round_num": round_idx, "turn": turn_rec})
                return turn_rec

            tasks_reb = [asyncio.create_task(_run_rebuttal(i, s, r_num)) for i, s in enumerate(healthy_seats)]

            async def _close_qreb() -> None:
                await asyncio.gather(*tasks_reb)
                await q_reb.put(None)

            closer_reb = asyncio.create_task(_close_qreb())
            round_turns: List[Dict[str, Any]] = []
            while True:
                ev = await q_reb.get()
                if ev is None:
                    break
                if ev["type"] == "rebuttal_ready":
                    t_rec = ev["turn"]
                    round_turns.append(t_rec)
                    if t_rec.get("tool_calls"):
                        session_tool_calls.extend(t_rec["tool_calls"])
                    if not t_rec.get("failed") and (t_rec.get("refined_proposal") or "").strip():
                        latest_proposals_by_alias[t_rec["alias"]] = t_rec["refined_proposal"]
                        if t_rec.get("key_rebuttal"):
                            rebuttal_highlights.append(
                                f"- {t_rec['seat_name']}（{t_rec['alias']}·{t_rec['stance_action']}）：反驳/坚持「{t_rec['key_rebuttal']}」；吸收「{t_rec.get('concessions', '')}」"
                            )
                        critiques_for_alias[t_rec["alias"]].append(f"- 第 {r_num} 轮吸收修正：{t_rec.get('concessions', '')}")
                    total_tokens += t_rec.get("tokens", 0)
                    total_calls += 1
                yield ev
            await closer_reb

            valid_turns = [t for t in round_turns if not t.get("failed")]
            avg_conf = int(round(sum(t["confidence"] for t in valid_turns) / max(1, len(valid_turns)))) if valid_turns else 0
            integrate_ratio = sum(1 for t in valid_turns if t["stance_action"] in ("INTEGRATE", "PIVOT")) / max(1, len(valid_turns))
            est_conv = min(96, int(round(initial_scoreboard["consensus_index"] * 0.5 + avg_conf * 0.3 + integrate_ratio * 25)))
            session["rebuttal_rounds"].append({"round_num": r_num, "turns": round_turns, "avg_confidence": avg_conf})
            session["tool_calls"] = list(session_tool_calls)
            session["metrics"]["convergence_curve"].append(
                {"stage": f"第 {r_num} 轮交锋", "consensus_index": est_conv, "kendalls_w": round(est_conv / 100.0, 2)}
            )
            storage.save_session_payload(session)

        # PHASE 4: FINAL VOTE
        yield {
            "type": "phase_start",
            "phase": "vote",
            "title": "阶段四 · 终局排序投票",
            "subtitle": "看完修正后的最终方案，各位 AI 投出最终排序票并注明最需注意的前提。",
            "seats": healthy_seats,
        }

        final_arena_bundle = "\n\n---\n\n".join(
            f"## 终版方案 {a}\n\n{latest_proposals_by_alias[a]}" for a in healthy_aliases
        )
        init_leader_order = [row["alias"] for row in initial_scoreboard["leaderboard"]] or healthy_aliases
        q_vote: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

        async def _run_final_vote(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
            sid = seat["seat_id"]
            sys_prompt = (
                f"你是参与最终投票的评委（角度：{seat['stance_name']}）。抛开偏见，从最能帮到用户的角度对终版方案打分排序（不要因为某个方案像自己的写法就偏心排第一，谁最全面落地就推谁），输出严格 JSON。\n"
                f"{PLAIN_STYLE_RULE}"
            )
            usr_prompt = (
                f"【用户问题】\n{req.question}\n\n"
                f"【终版匿名方案】\n{final_arena_bundle}\n\n"
                f'请输出严格 JSON：\n```json\n{{"ranking":{json.dumps(healthy_aliases)},"scores":{{"{healthy_aliases[0]}":{{"logic":8.8,"feasibility":8.8,"risk_control":8.5,"insight":8.5}}}},"endorsed_alias":"{healthy_aliases[0]}","rationale":"用一句大白话说清为什么首推它","caveat":"采用该方案最需要注意的一个前提或提醒"}}\n```'
            )

            res = await _execute_model_turn(
                ep=resolved_endpoints[sid],
                seat_id=sid,
                seat_name=seat["display_name"],
                phase_label="阶段四 · 终局投票",
                system_prompt=sys_prompt,
                user_prompt=usr_prompt,
                temperature=0.25,
                max_tokens=4096,
                demo_fn=lambda: generate_demo_final_vote(seat, healthy_aliases, init_leader_order, session_id),
                event_queue=q_vote,
                stagger_idx=idx,
                bridge_hub=bridge_hub,
                relay_broker=relay_broker,
            )
            failed = bool(res.error) or not res.content.strip()
            if failed:
                v_rec = {
                    "voter_seat_id": sid,
                    "voter_name": seat["display_name"],
                    "voter_model": seat["effective_model"],
                    "ranking": [],
                    "scores_by_alias": {},
                    "endorsed_alias": "",
                    "rationale": "",
                    "caveat": "",
                    "latency_ms": res.latency_ms,
                    "tokens": res.tokens,
                    "failed": True,
                    "error": res.error or "",
                }
            else:
                parsed_v = parse_final_vote_output(res.content, healthy_aliases)
                v_rec = {
                    "voter_seat_id": sid,
                    "voter_name": seat["display_name"],
                    "voter_model": seat["effective_model"],
                    "ranking": parsed_v["ranking"],
                    "scores_by_alias": {k: v.model_dump() for k, v in parsed_v["scores_by_alias"].items()},
                    "endorsed_alias": parsed_v["endorsed_alias"],
                    "rationale": parsed_v["rationale"],
                    "caveat": parsed_v["caveat"],
                    "latency_ms": res.latency_ms,
                    "tokens": res.tokens,
                    "failed": False,
                    "error": "",
                }
            u_rec = _make_usage_record("vote", sid, seat["effective_provider"], seat["effective_model"], res)
            if u_rec:
                usage_calls.append(u_rec)
                await q_vote.put({"type": "usage_update", "metrics": _build_metrics()})
            await q_vote.put({"type": "vote_ready", "vote": v_rec})
            return v_rec

        tasks_vote = [asyncio.create_task(_run_final_vote(i, s)) for i, s in enumerate(healthy_seats)]

        async def _close_qvote() -> None:
            await asyncio.gather(*tasks_vote)
            await q_vote.put(None)

        closer_vote = asyncio.create_task(_close_qvote())
        votes_list: List[Dict[str, Any]] = []
        while True:
            ev = await q_vote.get()
            if ev is None:
                break
            if ev["type"] == "vote_ready":
                votes_list.append(ev["vote"])
                total_tokens += ev["vote"].get("tokens", 0)
                total_calls += 1
            yield ev
        await closer_vote

        session["final_votes"] = votes_list
        valid_votes = [v for v in votes_list if not v.get("failed") and v.get("ranking")]
        if valid_votes:
            final_rankings = [v["ranking"] for v in valid_votes]
            final_cmaps: List[Dict[str, CriteriaScores]] = []
            for v in valid_votes:
                cmap = {alias: CriteriaScores(**sc) for alias, sc in v["scores_by_alias"].items()}
                if not cmap:
                    for alias_idx, alias in enumerate(v["ranking"]):
                        s_val = round(9.0 - alias_idx * 0.5, 1)
                        cmap[alias] = CriteriaScores(logic=s_val, feasibility=s_val, risk_control=s_val, insight=s_val)
                final_cmaps.append(cmap)

            final_scoreboard = compute_consensus_scoreboard(
                aliases=healthy_aliases,
                alias_to_seat=alias_to_seat,
                rankings=final_rankings,
                criteria_maps=final_cmaps,
            )
            session["final_scoreboard"] = final_scoreboard
            session["metrics"]["convergence_curve"].append(
                {
                    "stage": "终局表决",
                    "consensus_index": final_scoreboard["consensus_index"],
                    "kendalls_w": final_scoreboard["kendalls_w"],
                }
            )
            storage.save_session_payload(session)
            yield {"type": "scoreboard_update", "stage": "final", "scoreboard": final_scoreboard}

    # =========================================================================
    # PHASE 5: PLAIN-SPOKEN FINAL SYNTHESIS (WITH LIVE ARBITER FAILOVER)
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "synthesize",
        "title": "阶段五 · 综合结论与行动建议",
        "subtitle": "汇总各位 AI 的核心判断、真实分歧与关键风险，生成直白好读的最终建议。",
    }

    top_row = (final_scoreboard.get("leaderboard") or [{}])[0]
    winning_seat = next((s for s in healthy_seats if s["seat_id"] == top_row.get("seat_id")), healthy_seats[0])

    candidates: List[Tuple[tuple, str]] = []
    seen_cands: set[str] = set()

    def _add_cand(ep_tuple: tuple, disp_name: str) -> None:
        key = f"{ep_tuple[0]}|{ep_tuple[1]}|{ep_tuple[2]}"
        if key in seen_cands:
            return
        seen_cands.add(key)
        lbl = f"综合总结（{disp_name} · {ep_tuple[0]}）" if ep_tuple[0] != "demo" else f"综合总结（{disp_name}）"
        candidates.append((ep_tuple, lbl))

    arb_prov_req = req.arbiter_provider or raw_settings.get("arbiter_provider") or "auto"
    arb_model_req = req.arbiter_model or raw_settings.get("arbiter_model") or "auto"
    if arb_prov_req == "auto" or not arb_prov_req:
        _add_cand(resolved_endpoints[winning_seat["seat_id"]], winning_seat["display_name"])
    else:
        _add_cand(
            resolve_effective_endpoint(arb_prov_req, arb_model_req, raw_settings, seat_index=0, bridge_hub=bridge_hub),
            arb_model_req,
        )
    for s in healthy_seats:
        _add_cand(resolved_endpoints[s["seat_id"]], s["display_name"])

    evolved_txt = "\n\n---\n\n".join(
        f"### 方案 {a}（{alias_to_seat[a]['display_name']} · {alias_to_seat[a]['stance_name']}）\n{latest_proposals_by_alias[a]}"
        for a in healthy_aliases
    )
    critique_lines = [
        f"- 评方案 {c['target_alias']}：优点「{c.get('merit', '')}」；批评「{c['flaw']}」"
        for rev in valid_reviews
        for c in rev["critiques"]
        if c.get("flaw")
    ]
    vote_lines = [
        f"- {v['voter_name']} 首推方案 {v['endorsed_alias']}：{v['rationale']}（提醒：{v.get('caveat', '')}）"
        for v in (session.get("final_votes") or [])
        if not v.get("failed") and v.get("rationale")
    ]

    arb_sys_prompt = (
        "你是一位清醒、靠谱、说人话的决策顾问。多位 AI 刚才围绕用户的问题各自发表了观点并互相挑刺修正。"
        "请你汇总整场讨论的真实精华，给用户写一份直接好读、马上能派上用场的最终建议。\n"
        f"{PLAIN_STYLE_RULE}\n"
        "要求：\n"
        "- 必须完全基于前面几位 AI 的真实讨论和用户给出的具体条件来写，严禁编造前面没提过的数据或套用空洞模板。\n"
        "- 请严格用以下五个 Markdown 三级标题组织内容（全文控制在 700–1200 字，简洁有力）：\n"
        "### 一、直接结论（先用 2–3 句话直接说清建议怎么选、前提是什么，不要绕弯子）\n"
        "### 二、核心理由与权衡（紧扣用户的具体条件算清关键账，分点说明）\n"
        "### 三、几位 AI 的主要分歧与互相纠偏（如实还原谁和谁观点不同、谁指出了谁的盲区）\n"
        "### 四、最大风险与结论反转条件（说清最容易踩的坑，以及出现什么具体信号时应该反过来选）\n"
        "### 五、接下来可以立刻做的事（给出 3–5 条贴合用户时间节点的具体行动清单）"
    )
    usr_parts = [f"【用户的问题】\n{req.question}"]
    if effective_context:
        usr_parts.append(f"【用户的具体背景与限制条件】\n{effective_context}")
    usr_parts.append(
        f"【方案排序一致度】{final_scoreboard['consensus_index']}%（仅反映各席对哪份草稿最完整的排序分歧，请结合各方实际结论判断真实共识）"
    )
    usr_parts.append(f"【各位 AI 的终版观点】\n{evolved_txt}")
    if critique_lines:
        usr_parts.append("【匿名互评中的关键挑刺】\n" + "\n".join(critique_lines))
    if rebuttal_highlights:
        usr_parts.append("【交锋中各方的反驳与吸收】\n" + "\n".join(rebuttal_highlights))
    if vote_lines:
        usr_parts.append("【终局投票理由与提醒】\n" + "\n".join(vote_lines))
    evidence_txt = _verified_evidence_block()
    if evidence_txt:
        usr_parts.append("【讨论期间工具查证得到的客观证据（请在结论中优先采信并引用）】\n" + evidence_txt)
    if failed_notes:
        usr_parts.append("【注：以下模型本次调用失败未计入】\n" + "\n".join(failed_notes))
    usr_parts.append("请输出最终综合建议：")
    arb_usr_prompt = "\n\n".join(usr_parts)

    arb_res = LLMCallResult(content="", error="未执行")
    chosen_ep, chosen_label = candidates[0]

    for cand_ep, cand_label in candidates:
        chosen_ep, chosen_label = cand_ep, cand_label
        q_syn_ev: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

        async def _emit_syn_delta(delta: str) -> None:
            await q_syn_ev.put({"type": "synthesis_stream", "delta": delta})

        async def _run_arbiter(ep_val: tuple = cand_ep) -> LLMCallResult:
            res = await _execute_model_turn(
                ep=ep_val,
                seat_id="arbiter",
                seat_name=winning_seat["display_name"],
                phase_label="阶段五 · 综合最终建议",
                system_prompt=arb_sys_prompt,
                user_prompt=arb_usr_prompt,
                temperature=0.4,
                max_tokens=6144,
                demo_fn=lambda: generate_demo_synthesis(req.question, effective_context, final_scoreboard),
                event_queue=q_syn_ev,
                on_chunk=_emit_syn_delta,
                bridge_hub=bridge_hub,
                relay_broker=relay_broker,
            )
            await q_syn_ev.put(None)
            return res

        arb_task = asyncio.create_task(_run_arbiter())
        while True:
            ev = await q_syn_ev.get()
            if ev is None:
                break
            yield ev
        arb_res = await arb_task
        u_rec = _make_usage_record("synthesize", "arbiter", cand_ep[0], cand_ep[1], arb_res)
        if u_rec:
            usage_calls.append(u_rec)
            yield {"type": "usage_update", "metrics": _build_metrics()}
        if not arb_res.error and arb_res.content.strip():
            break

    cleaned_syn, syn_reasoning = strip_reasoning_blocks(arb_res.content)
    final_syn_text = (cleaned_syn or arb_res.content).strip()
    syn_failed = bool(arb_res.error) or not final_syn_text
    if syn_failed:
        final_syn_text = (
            f"### 最终汇总阶段调用失败\n\n汇总模型均返回异常（最后一次错误：`{arb_res.error or '未知错误'}`），"
            "系统未用模板内容冒充综合结论。你可以直接查看下方各位 AI 已生成的真实观点与互评记录，或稍后重试。"
        )
    total_tokens += arb_res.tokens
    total_calls += 1

    synthesis_record = {
        "arbiter_name": chosen_label,
        "provider": chosen_ep[0],
        "model": chosen_ep[1],
        "content": final_syn_text,
        "reasoning": arb_res.reasoning or syn_reasoning,
        "latency_ms": arb_res.latency_ms,
        "tokens": arb_res.tokens,
        "failed": syn_failed,
        "error": arb_res.error or "",
    }
    session["synthesis"] = synthesis_record
    session["status"] = "partial_error" if syn_failed else "completed"
    m = _sync_usage_into_session()
    if not any_live:
        m["total_tokens"] = total_tokens
        m["total_calls"] = total_calls
    storage.save_session_payload(session)

    yield {"type": "synthesis_ready", "synthesis": synthesis_record}
    yield {
        "type": "session_complete",
        "session_id": session_id,
        "metrics": session["metrics"],
        "consensus_index": final_scoreboard["consensus_index"],
        "kendalls_w": final_scoreboard["kendalls_w"],
    }
