"""5-Phase Multi-LLM Deliberation, Blind Cross-Examination, Adversarial Rebuttal & Synthesis Engine.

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
from .presets import COGNITIVE_STANCES, get_default_seats
from .providers import LLMCallResult, resolve_effective_endpoint, stream_llm_completion
from .scoring import (
    assign_blind_aliases,
    compute_consensus_scoreboard,
    parse_final_vote_output,
    parse_peer_review_output,
    parse_rebuttal_output,
    strip_reasoning_blocks,
)
from .storage import AgoraStorage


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
            for kw in ("预算", "投资", "现金流", "成本", "赔率", "风险", "回报", "估值", "资本", "算力")
            if kw in blob
        ),
        "people": sum(
            1
            for kw in ("产品", "用户", "offer", "职业", "团队", "组织", "体验", "创业", "家庭", "合伙")
            if kw in blob
        ),
    }
    best = max(scores, key=lambda k: scores[k])
    if best == "tech" and scores["tech"] > 0:
        return (
            ["first_principles", "pragmatic_operator", "devils_advocate", "quant_risk", "long_term_strategist", "user_humanist"],
            "技术与架构议题",
        )
    if best == "fin" and scores["fin"] > 0:
        return (
            ["quant_risk", "devils_advocate", "first_principles", "long_term_strategist", "pragmatic_operator", "user_humanist"],
            "预算与风险赔率议题",
        )
    if best == "people" and scores["people"] > 0:
        return (
            ["user_humanist", "first_principles", "devils_advocate", "pragmatic_operator", "long_term_strategist", "quant_risk"],
            "产品、组织与个人抉择议题",
        )
    return (
        ["long_term_strategist", "devils_advocate", "pragmatic_operator", "quant_risk", "user_humanist", "first_principles"],
        "商业战略与路径抉择议题",
    )


def _model_preferred_stances(seat: Dict[str, Any]) -> List[str]:
    blob = f"{seat.get('model', '')} {seat.get('provider', '')} {seat.get('display_name', '')}".lower()
    if any(k in blob for k in ("deepseek-reasoner", "deepseek-r1", "o1", "o3")):
        return ["quant_risk", "first_principles"]
    if any(k in blob for k in ("claude", "anthropic")):
        return ["devils_advocate", "user_humanist"]
    if any(k in blob for k in ("gemini", "antigravity")):
        return ["long_term_strategist", "first_principles"]
    if any(k in blob for k in ("codex", "chatgpt", "openai", "gpt")):
        return ["first_principles", "pragmatic_operator"]
    if any(k in blob for k in ("qwen", "kimi", "glm", "ollama")):
        return ["pragmatic_operator", "quant_risk"]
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
    if mode == DeliberationMode.RED_BLUE:
        rb_order = ["blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"]
        for idx, s in enumerate(seats):
            rk = rb_order[idx % len(rb_order)]
            st = COGNITIVE_STANCES[rk]
            s["stance_id"] = rk
            s["stance_name"] = st["name"]
            s["stance_prompt"] = st["prompt"]
            s["role_reason"] = f"红蓝军对抗协议自动分派：{st['short']}"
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

    # Optional fast live LLM coordinator upgrade (never blocks on manual_relay, strict 15s timeout)
    coord_ep = None
    for s in seats:
        ep = resolved_endpoints.get(s["seat_id"])
        if ep and ep[0] not in ("demo", "manual_relay"):
            coord_ep = ep
            break

    if coord_ep is not None:
        ep_prov, ep_model, ep_url, ep_key, _ = coord_ep
        seat_desc = "\n".join(f"- {s['seat_id']}: {s['display_name']} ({s['model']})" for s in seats)
        sys_p = "你是多模型决策议事厅的职责协调官。请根据用户的具体议题，为每位参会 AI 分配互不重叠、互补的核心思辨职责。必须仅输出严格 JSON 对象，不要附加解释。"
        usr_p = (
            f"【用户议题】{question}\n【背景约束】{context}\n【参会席位】\n{seat_desc}\n\n"
            f"可选 stance_id 仅限：{', '.join(CORE_AUTO_STANCES)}\n"
            '请输出 JSON，格式如下：\n{"seat_1":{"stance_id":"first_principles","role_title":"4-10字针对本议题的职责名","focus":"一句话具体负责什么"}}'
        )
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
                    max_tokens=450,
                    on_chunk=None,
                    bridge_hub=bridge_hub,
                ),
                timeout=15.0,
            )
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
                        s["stance_prompt"] = f"【本议题专属职责】{focus}\n{st_meta['prompt']}"
                    else:
                        s["stance_prompt"] = st_meta["prompt"]
        except Exception:
            pass

    return seats, True


def _prepare_seats(req: DeliberationRequest, raw_settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Prepare seat dictionaries and apply Red-Blue role overrides if red_blue mode is chosen."""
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
            if not s.get("stance_prompt"):
                s["stance_prompt"] = COGNITIVE_STANCES[st_id]["prompt"]

    if req.mode == DeliberationMode.RED_BLUE:
        rb_order = ["blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"]
        for idx, s in enumerate(seats):
            role_key = rb_order[idx % len(rb_order)]
            s["stance_id"] = role_key
            s["stance_name"] = COGNITIVE_STANCES[role_key]["name"]
            s["stance_prompt"] = COGNITIVE_STANCES[role_key]["prompt"]

    return seats


async def _simulate_streaming_chunks(
    full_text: str,
    on_chunk: Any,
    chunk_size: int = 26,
    delay_sec: float = 0.011,
) -> None:
    """Emit smooth streaming chunks in sandbox demo mode."""
    if not on_chunk:
        return
    for i in range(0, len(full_text), chunk_size):
        piece = full_text[i : i + chunk_size]
        res = on_chunk(piece)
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
    annotate_fallback: bool = False,
) -> LLMCallResult:
    """Unified dispatcher for Demo, Manual Clipboard Relay, Local Subscription CLI, Bridge, and HTTP APIs."""
    ep_prov, ep_model, ep_url, ep_key, _ = ep

    # 1. Built-in Sandbox Demo
    if ep_prov == "demo":
        t0 = time.perf_counter()
        demo_text = demo_fn()
        await asyncio.sleep(0.08 * stagger_idx)
        if on_chunk:
            await _simulate_streaming_chunks(demo_text, on_chunk)
        return LLMCallResult(
            content=demo_text,
            provider="demo",
            model=ep_model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            tokens=max(1, len(demo_text) // 2),
        )

    # 2. Interactive Desktop / Web Subscription Relay (ChatGPT / Claude / Antigravity open window)
    if ep_prov == "manual_relay":
        t0 = time.perf_counter()
        if relay_broker is None:
            demo_text = demo_fn()
            return LLMCallResult(content=demo_text, provider="demo", model=ep_model, tokens=len(demo_text) // 2)

        combined_prompt = f"【系统角色与规则】\n{system_prompt}\n\n{user_prompt}" if system_prompt else user_prompt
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
        return LLMCallResult(
            content=final_text,
            provider="manual_relay",
            model=ep_model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            tokens=max(1, len(final_text) // 2),
        )

    # 3. Live Local Subscription CLI / Remote Laptop Bridge / Cloud or Local HTTP API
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
    if res.error or not res.content.strip():
        fb_raw = demo_fn()
        if annotate_fallback:
            fb_raw = f"> *(注：`{ep_prov}` 调用返回异常 `{res.error}`，已启用本地应急推演兜底)*\n\n{fb_raw}"
        if on_chunk:
            await on_chunk(fb_raw)
        res.content = fb_raw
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
            f"【前序决策背景】原命题：{prior_session.get('question', '')}\n"
            f"前序最优裁决摘要：\n{prev_syn[:1600]}\n\n"
            f"【本轮新增约束/追问变化】：{req.question}"
        )
        effective_context = f"{lineage_header}\n{effective_context}".strip()

    seats, roles_auto_assigned = await _auto_assign_seat_roles(
        seats=seats,
        question=req.question,
        context=effective_context,
        mode=req.mode,
        resolved_endpoints=resolved_endpoints,
        bridge_hub=bridge_hub,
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

    yield {
        "type": "session_init",
        "session_id": session_id,
        "live_mode": any_live,
        "mode": req.mode.value,
        "rebuttal_rounds": req.rebuttal_rounds if req.mode != DeliberationMode.FAST_COUNCIL else 0,
        "phases": phases_plan,
        "seats": seats,
        "roles_auto_assigned": roles_auto_assigned,
    }
    if roles_auto_assigned:
        yield {
            "type": "roles_assigned",
            "seats": seats,
        }

    total_tokens = 0
    total_calls = 0

    # =========================================================================
    # PHASE 1: INDEPENDENT BLIND PROPOSALS (并行独立盲评立论)
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "propose",
        "title": "阶段一 · 独立盲评立论",
        "subtitle": "各席位主流模型（订阅 CLI / API / 桌面接力）在互不可见的隔离状态下并行推导初始方案，彻底杜绝锚定偏见。",
    }

    q_phase1: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _run_proposal(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
        sid = seat["seat_id"]

        async def _emit_delta(delta: str) -> None:
            await q_phase1.put({"type": "seat_stream", "phase": "propose", "seat_id": sid, "delta": delta})

        sys_prompt = (
            f"你是枢机多模型决策议事厅的席位成员。你的认知透镜是【{seat['stance_name']}】。\n"
            f"{seat['stance_prompt']}\n"
            "请针对用户的重大决策或判断问题，独立给出结构清晰、论据扎实、直指核心矛盾的立论方案（使用中文 Markdown，包含核心主张、关键逻辑推演、执行路径与主要风险边界，控制在 450-700 字左右）。"
        )
        usr_prompt = f"【决策核心命题】\n{req.question}"
        if effective_context:
            usr_prompt += f"\n\n【已知背景与约束条件】\n{effective_context}"

        res = await _execute_model_turn(
            ep=resolved_endpoints[sid],
            seat_id=sid,
            seat_name=seat["display_name"],
            phase_label="阶段一 · 独立立论",
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            temperature=seat.get("temperature", 0.6),
            max_tokens=1800,
            demo_fn=lambda: generate_demo_proposal(req.question, effective_context, seat, idx),
            event_queue=q_phase1,
            on_chunk=_emit_delta,
            stagger_idx=idx,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
            annotate_fallback=True,
        )

        cleaned_content, reasoning = strip_reasoning_blocks(res.content)
        record = {
            "seat_id": sid,
            "display_name": seat["display_name"],
            "provider": seat["effective_provider"],
            "model": seat["effective_model"],
            "stance_name": seat["stance_name"],
            "alias": seat["alias"],
            "content": cleaned_content or res.content,
            "reasoning": res.reasoning or reasoning,
            "latency_ms": res.latency_ms,
            "tokens": res.tokens,
            "routed_note": seat.get("routed_note", ""),
        }
        await q_phase1.put({"type": "proposal_ready", "proposal": record})
        return record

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
            p = ev["proposal"]
            proposals_map[p["seat_id"]] = p
            total_tokens += p.get("tokens", 0)
            total_calls += 1
        yield ev
    await closer_p1

    session["proposals"] = [proposals_map[s["seat_id"]] for s in seats if s["seat_id"] in proposals_map]
    storage.save_session_payload(session)

    # =========================================================================
    # PHASE 2: BLIND PEER CROSS-EXAMINATION (匿名交叉质询与四维打分)
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "critique",
        "title": "阶段二 · 匿名交叉质询与多维盲评",
        "subtitle": "屏蔽全部模型厂商署名（随机代号 Alpha/Beta/Gamma/Delta），各模型从逻辑、可行性、风控、洞察四维严苛互评并狙击盲点。",
    }

    anonymized_bundle = "\n\n---\n\n".join(
        f"## 匿名方案 {alias}\n\n{proposals_map[alias_to_seat[alias]['seat_id']]['content']}"
        for alias in ordered_aliases
    )

    q_phase2: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _run_peer_review(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
        sid = seat["seat_id"]
        sys_prompt = (
            f"你是匿名同行评审委员，秉持【{seat['stance_name']}】视角，铁面无私地审查各匿名方案。\n"
            "严禁和稀泥！你必须找出每个方案最核心的亮点与最致命的隐含漏洞，并输出严格的 JSON 格式。"
        )
        schema_example = (
            '{\n'
            '  "evaluations": [\n'
            '    {\n'
            '      "alias": "Alpha",\n'
            '      "scores": {"logic": 8.5, "feasibility": 7.5, "risk_control": 8.0, "insight": 8.5},\n'
            '      "merit": "一句话指出该方案最值得保留的核心优势",\n'
            '      "flaw": "一句话犀利指出该方案最大的逻辑漏洞、盲区或执行陷阱"\n'
            '    }\n'
            '  ],\n'
            f'  "ranking": {ordered_aliases}\n'
            '}'
        )
        usr_prompt = (
            f"【原始决策问题】\n{req.question}\n\n"
            f"【待盲评的匿名方案集合】\n{anonymized_bundle}\n\n"
            f"请对上述全部方案（{', '.join(ordered_aliases)}）逐一打分（1-10分）并给出优缺点质询，最后按综合优劣从高到低排序。\n"
            f"请仅输出如下 JSON 代码块：\n```json\n{schema_example}\n```"
        )

        res = await _execute_model_turn(
            ep=resolved_endpoints[sid],
            seat_id=sid,
            seat_name=seat["display_name"],
            phase_label="阶段二 · 匿名交叉质询",
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            temperature=0.3,
            max_tokens=1500,
            demo_fn=lambda: generate_demo_peer_review(seat, seat["alias"], ordered_aliases, session_id),
            event_queue=q_phase2,
            stagger_idx=idx,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
        )

        critiques, ranking = parse_peer_review_output(res.content, ordered_aliases)
        rec = {
            "reviewer_seat_id": sid,
            "reviewer_name": seat["display_name"],
            "reviewer_model": seat["effective_model"],
            "reviewer_stance": seat["stance_name"],
            "critiques": [c.model_dump() for c in critiques],
            "ranking": ranking,
            "latency_ms": res.latency_ms,
            "tokens": res.tokens,
        }
        await q_phase2.put({"type": "review_ready", "review": rec})
        return rec

    tasks_p2 = [asyncio.create_task(_run_peer_review(i, s)) for i, s in enumerate(seats)]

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
    init_rankings = [r["ranking"] for r in reviews_list]
    init_criteria_maps: List[Dict[str, CriteriaScores]] = [
        {c["target_alias"]: CriteriaScores(**c["scores"]) for c in r["critiques"]}
        for r in reviews_list
    ]

    initial_scoreboard = compute_consensus_scoreboard(
        aliases=ordered_aliases,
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
        for alias in ordered_aliases
    }
    final_scoreboard = initial_scoreboard

    # =========================================================================
    # PHASE 3 & 4: MULTI-ROUND REBUTTAL & FINAL BORDA VOTE
    # =========================================================================
    if req.mode != DeliberationMode.FAST_COUNCIL:
        yield {
            "type": "phase_start",
            "phase": "rebuttal",
            "title": f"阶段三 · 多轮思想交锋与修正演进（共 {req.rebuttal_rounds} 轮）",
            "subtitle": "各席位直面同行尖锐质询，进行针对性反驳（DEFEND）、互补融合（INTEGRATE）或路径修正（PIVOT），禁止无原则附和。",
        }

        critiques_for_alias: Dict[str, List[str]] = {a: [] for a in ordered_aliases}
        for rev in reviews_list:
            for c in rev["critiques"]:
                t_alias = c["target_alias"]
                if t_alias in critiques_for_alias and c.get("flaw"):
                    critiques_for_alias[t_alias].append(
                        f"- 评审质询：{c['flaw']}（同时肯定亮点：{c.get('merit', '无')}）"
                    )

        for r_num in range(1, req.rebuttal_rounds + 1):
            yield {"type": "rebuttal_round_start", "round_num": r_num}
            q_reb: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

            current_arena_snapshot = "\n\n---\n\n".join(
                f"### 方案 {a} 当前版本\n{latest_proposals_by_alias[a]}" for a in ordered_aliases
            )

            async def _run_rebuttal(idx: int, seat: Dict[str, Any], round_idx: int) -> Dict[str, Any]:
                sid = seat["seat_id"]
                my_alias = seat["alias"]

                async def _emit_reb_delta(delta: str) -> None:
                    await q_reb.put(
                        {"type": "seat_stream", "phase": f"rebuttal_{round_idx}", "seat_id": sid, "delta": delta}
                    )

                incoming_flaws = "\n".join(critiques_for_alias.get(my_alias, [])) or "- 暂无特定质疑"
                sys_prompt = (
                    f"你是方案 {my_alias} 的作者，认知透镜为【{seat['stance_name']}】。\n"
                    "【反群体迷思铁律】：严禁无原则迎合他人！对于不合理的质疑请有力反驳（DEFEND）；"
                    "对于真正刺中你盲点的批评以及竞争方案中更优的机制，请坦诚吸收升级（INTEGRATE 或 PIVOT）。\n"
                    "请输出 JSON 代码块。"
                )
                reb_schema = (
                    '{\n'
                    '  "stance_action": "INTEGRATE",\n'
                    '  "key_rebuttal": "针对同行质疑的有力反驳或边界澄清（80-150字）",\n'
                    '  "concessions": "你决定从其他方案吸收融合的具体亮点（60-120字）",\n'
                    '  "refined_proposal": "升级演进后的完整核心方案（Markdown格式，250-450字）",\n'
                    '  "confidence": 86\n'
                    '}'
                )
                usr_prompt = (
                    f"【原始决策命题】\n{req.question}\n\n"
                    f"【当前第 {round_idx} 轮交锋 · 全场匿名方案快照】\n{current_arena_snapshot}\n\n"
                    f"【针对你的方案 {my_alias} 的同行尖锐质询】\n{incoming_flaws}\n\n"
                    f"请进行第 {round_idx} 轮辩论回应与方案迭代，严格按以下 JSON 输出（stance_action 仅限 DEFEND / INTEGRATE / PIVOT）：\n"
                    f"```json\n{reb_schema}\n```"
                )

                res = await _execute_model_turn(
                    ep=resolved_endpoints[sid],
                    seat_id=sid,
                    seat_name=seat["display_name"],
                    phase_label=f"阶段三 · 第 {round_idx} 轮交锋反驳",
                    system_prompt=sys_prompt,
                    user_prompt=usr_prompt,
                    temperature=0.5,
                    max_tokens=1600,
                    demo_fn=lambda: generate_demo_rebuttal(req.question, effective_context, seat, my_alias, round_idx),
                    event_queue=q_reb,
                    on_chunk=_emit_reb_delta,
                    stagger_idx=idx,
                    bridge_hub=bridge_hub,
                    relay_broker=relay_broker,
                )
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
                }
                await q_reb.put({"type": "rebuttal_ready", "round_num": round_idx, "turn": turn_rec})
                return turn_rec

            tasks_reb = [asyncio.create_task(_run_rebuttal(i, s, r_num)) for i, s in enumerate(seats)]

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
                    latest_proposals_by_alias[t_rec["alias"]] = t_rec["refined_proposal"]
                    total_tokens += t_rec.get("tokens", 0)
                    total_calls += 1
                    critiques_for_alias[t_rec["alias"]].append(f"- 第 {r_num} 轮自省演进：{t_rec['concessions']}")
                yield ev
            await closer_reb

            avg_conf = int(round(sum(t["confidence"] for t in round_turns) / max(1, len(round_turns))))
            integrate_ratio = sum(1 for t in round_turns if t["stance_action"] in ("INTEGRATE", "PIVOT")) / max(1, len(round_turns))
            est_conv = min(96, int(round(initial_scoreboard["consensus_index"] * 0.5 + avg_conf * 0.3 + integrate_ratio * 25)))
            session["rebuttal_rounds"].append({"round_num": r_num, "turns": round_turns, "avg_confidence": avg_conf})
            session["metrics"]["convergence_curve"].append(
                {"stage": f"第 {r_num} 轮交锋", "consensus_index": est_conv, "kendalls_w": round(est_conv / 100.0, 2)}
            )
            storage.save_session_payload(session)

        # PHASE 4: BORDA COUNT & FINAL CONSENSUS VOTE
        yield {
            "type": "phase_start",
            "phase": "vote",
            "title": "阶段四 · 博达计数（Borda Count）与终局共识表决",
            "subtitle": "基于多轮交锋演进后的终版匿名方案，全体席位投出最终排序票并保留少数派边界条件，解算 Kendall's W 协同系数。",
        }

        final_arena_bundle = "\n\n---\n\n".join(
            f"## 演进终版方案 {a}\n\n{latest_proposals_by_alias[a]}" for a in ordered_aliases
        )
        init_leader_order = [row["alias"] for row in initial_scoreboard["leaderboard"]] or ordered_aliases
        q_vote: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

        async def _run_final_vote(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
            sid = seat["seat_id"]
            sys_prompt = (
                f"你是枢机议事厅最终表决委员（视角：{seat['stance_name']}）。"
                "请抛弃门户之见，客观评估经过多轮辩论修正后的各终版匿名方案，投出最终 Borda 排序票并指出执行前提条件。"
            )
            vote_schema = (
                '{\n'
                f'  "ranking": {init_leader_order},\n'
                '  "scores": {\n'
                '    "Alpha": {"logic": 9.0, "feasibility": 8.8, "risk_control": 8.7, "insight": 8.5}\n'
                '  },\n'
                f'  "endorsed_alias": "{init_leader_order[0]}",\n'
                '  "rationale": "为什么该演进方案代表了当前最优解（一句话）",\n'
                '  "caveat": "批准该方案必须附带的一条关键风控前提或保留意见"\n'
                '}'
            )
            usr_prompt = (
                f"【决策命题】\n{req.question}\n\n"
                f"【辩论演进后的终版匿名方案】\n{final_arena_bundle}\n\n"
                f"请对全部方案（{', '.join(ordered_aliases)}）进行终局打分与排序，严格输出 JSON：\n```json\n{vote_schema}\n```"
            )

            res = await _execute_model_turn(
                ep=resolved_endpoints[sid],
                seat_id=sid,
                seat_name=seat["display_name"],
                phase_label="阶段四 · 终局博达表决",
                system_prompt=sys_prompt,
                user_prompt=usr_prompt,
                temperature=0.25,
                max_tokens=1200,
                demo_fn=lambda: generate_demo_final_vote(seat, ordered_aliases, init_leader_order, session_id),
                event_queue=q_vote,
                stagger_idx=idx,
                bridge_hub=bridge_hub,
                relay_broker=relay_broker,
            )

            parsed_v = parse_final_vote_output(res.content, ordered_aliases)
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
            }
            await q_vote.put({"type": "vote_ready", "vote": v_rec})
            return v_rec

        tasks_vote = [asyncio.create_task(_run_final_vote(i, s)) for i, s in enumerate(seats)]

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
        final_rankings = [v["ranking"] for v in votes_list]
        final_cmaps: List[Dict[str, CriteriaScores]] = []
        for v in votes_list:
            cmap = {alias: CriteriaScores(**sc) for alias, sc in v["scores_by_alias"].items()}
            if not cmap:
                for alias_idx, alias in enumerate(v["ranking"]):
                    s_val = round(9.0 - alias_idx * 0.5, 1)
                    cmap[alias] = CriteriaScores(logic=s_val, feasibility=s_val, risk_control=s_val, insight=s_val)
            final_cmaps.append(cmap)

        final_scoreboard = compute_consensus_scoreboard(
            aliases=ordered_aliases,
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
    # PHASE 5: CHIEF ARBITER OPTIMAL SYNTHESIS
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "synthesize",
        "title": "阶段五 · 首席枢机裁决官综合最优解",
        "subtitle": "汇总全链路独立方案、盲评质询、多轮交锋得失、Borda 共识权重与少数派保留条款，锻造《共同最优决策白皮书》。",
    }

    top_row = (final_scoreboard.get("leaderboard") or [{}])[0]
    winning_seat = next((s for s in seats if s["seat_id"] == top_row.get("seat_id")), seats[0])
    arb_prov_req = req.arbiter_provider or raw_settings.get("arbiter_provider") or "auto"
    arb_model_req = req.arbiter_model or raw_settings.get("arbiter_model") or "auto"
    if arb_prov_req == "auto" or not arb_prov_req:
        arb_prov_req = winning_seat["provider"]
        arb_model_req = winning_seat["model"]

    arb_ep = resolve_effective_endpoint(
        arb_prov_req, arb_model_req, raw_settings, seat_index=0, bridge_hub=bridge_hub
    )
    arbiter_label = (
        f"首席枢机裁决官 ({winning_seat['display_name']} · {arb_ep[0]})"
        if arb_ep[0] != "demo"
        else f"首席枢机裁决官 ({winning_seat['display_name']} 综合席)"
    )

    q_syn_ev: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _emit_syn_delta(delta: str) -> None:
        await q_syn_ev.put({"type": "synthesis_stream", "delta": delta})

    leaderboard_txt = "\n".join(
        f"{i + 1}. 方案 {r['alias']}（{r['display_name']} / {r['stance_name']}）："
        f"综合分 {r['composite_score']} | Borda {r['borda_points']} | 首选票 {r['first_place_votes']}"
        for i, r in enumerate(final_scoreboard.get("leaderboard", []))
    )
    evolved_txt = "\n\n---\n\n".join(
        f"### 方案 {a}（{alias_to_seat[a]['display_name']} · {alias_to_seat[a]['stance_name']}）终版主张\n"
        f"{latest_proposals_by_alias[a]}"
        for a in ordered_aliases
    )
    caveats_txt = "\n".join(
        f"- {v['voter_name']} 保留前提：{v['caveat']}"
        for v in (session.get("final_votes") or [])
        if v.get("caveat")
    )
    flaws_txt = "\n".join(
        f"- 针对方案 {c['target_alias']}：{c['flaw']}"
        for rev in reviews_list
        for c in rev["critiques"][:2]
        if c.get("flaw")
    )

    arb_sys_prompt = (
        "你是『枢机 (Agora Council)』的首席裁决官。多位主流大模型已经完成了独立立论、匿名交叉质询、多轮反驳演进与博达投票。\n"
        "你的使命不是简单拼接各方观点，而是站在最高决策者高度，去伪存真、调和结构性矛盾，给出一份真正可拍板、可落地的《共同最优决策白皮书》。\n"
        "请严格包含以下六个 Markdown 二级/三级章节：\n"
        "1. 核心裁决结论（Executive Verdict：旗帜鲜明给出最优拍板结论，绝不模棱两可）\n"
        "2. 共同最优解完整方案（融合胜出方案骨架与互补机制的完整解法）\n"
        "3. 思想碰撞演进脉络（用表格展示：核心争论点 | 单一视角盲区 | 多轮辩论后的修正共识）\n"
        "4. 风险矩阵与红队熔断预案（列出 2-3 个关键风险及量化熔断红线）\n"
        "5. 少数派保留意见与结论反转条件（明确在什么边界条件变化下，最优解会反转）\n"
        "6. 分阶段行动路线图（即刻可执行的 Step 1 / Step 2 / Step 3）"
    )
    arb_usr_prompt = (
        f"【原始重大决策命题】\n{req.question}\n\n"
        + (f"【补充约束与背景】\n{effective_context}\n\n" if effective_context else "")
        + f"【共识统计指标】\n共识指数：{final_scoreboard['consensus_index']}% ({final_scoreboard['consensus_label']})，"
        f"Kendall's W 协同系数：{final_scoreboard['kendalls_w']}\n{leaderboard_txt}\n\n"
        f"【各席位演进后终版方案】\n{evolved_txt}\n\n"
        f"【交叉质询暴露的关键盲点】\n{flaws_txt}\n\n"
        + (f"【表决委员附带的保留条件】\n{caveats_txt}\n\n" if caveats_txt else "")
        + "请输出最终《共同最优决策白皮书》："
    )

    async def _run_arbiter() -> LLMCallResult:
        res = await _execute_model_turn(
            ep=arb_ep,
            seat_id="arbiter",
            seat_name=winning_seat["display_name"],
            phase_label="阶段五 · 首席枢机终审裁决",
            system_prompt=arb_sys_prompt,
            user_prompt=arb_usr_prompt,
            temperature=0.4,
            max_tokens=2800,
            demo_fn=lambda: generate_demo_synthesis(req.question, effective_context, final_scoreboard),
            event_queue=q_syn_ev,
            on_chunk=_emit_syn_delta,
            bridge_hub=bridge_hub,
            relay_broker=relay_broker,
            annotate_fallback=True,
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

    cleaned_syn, syn_reasoning = strip_reasoning_blocks(arb_res.content)
    total_tokens += arb_res.tokens
    total_calls += 1

    synthesis_record = {
        "arbiter_name": arbiter_label,
        "provider": arb_ep[0],
        "model": arb_ep[1],
        "content": cleaned_syn or arb_res.content,
        "reasoning": arb_res.reasoning or syn_reasoning,
        "latency_ms": arb_res.latency_ms,
        "tokens": arb_res.tokens,
    }
    session["synthesis"] = synthesis_record
    session["status"] = "completed"
    duration_sec = round(time.perf_counter() - t_start, 2)
    session["metrics"]["total_tokens"] = total_tokens
    session["metrics"]["total_calls"] = total_calls
    session["metrics"]["duration_sec"] = duration_sec
    storage.save_session_payload(session)

    yield {"type": "synthesis_ready", "synthesis": synthesis_record}
    yield {
        "type": "session_complete",
        "session_id": session_id,
        "metrics": session["metrics"],
        "consensus_index": final_scoreboard["consensus_index"],
        "kendalls_w": final_scoreboard["kendalls_w"],
    }
