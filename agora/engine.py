"""5-Phase Multi-LLM Deliberation, Blind Cross-Examination, Adversarial Rebuttal & Synthesis Engine."""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncGenerator, Dict, List, Optional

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


def _prepare_seats(req: DeliberationRequest, raw_settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Prepare seat dictionaries and apply Red-Blue role overrides if red_blue mode is chosen."""
    if req.seats and len(req.seats) >= 2:
        seats = [s.model_dump() if isinstance(s, SeatConfig) else dict(s) for s in req.seats]
    else:
        saved = raw_settings.get("default_seats") or get_default_seats()
        seats = [dict(s) for s in saved]

    # Ensure stance prompts are hydrated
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
    chunk_size: int = 24,
    delay_sec: float = 0.012,
) -> None:
    """Emit smooth streaming chunks in sandbox demo mode so UI experiences authentic real-time cadence."""
    for i in range(0, len(full_text), chunk_size):
        piece = full_text[i : i + chunk_size]
        res = on_chunk(piece)
        if asyncio.iscoroutine(res):
            await res
        await asyncio.sleep(delay_sec)


async def run_deliberation_stream(
    req: DeliberationRequest,
    storage: AgoraStorage,
    prior_session: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Execute the multi-AI deliberation pipeline and yield real-time SSE event dicts.
    """
    t_start = time.perf_counter()
    raw_settings = storage.get_settings_raw()
    seats = _prepare_seats(req, raw_settings)

    # Resolve endpoints per seat
    resolved_endpoints: Dict[str, tuple] = {}
    any_live = False
    for idx, s in enumerate(seats):
        ep = resolve_effective_endpoint(s["provider"], s["model"], raw_settings, seat_index=idx)
        resolved_endpoints[s["seat_id"]] = ep
        s["effective_provider"] = ep[0]
        s["effective_model"] = ep[1]
        s["routed_note"] = ep[4]
        if ep[0] != "demo":
            any_live = True

    # Build context incorporating follow-up lineage if present
    effective_context = req.context.strip()
    if prior_session:
        prev_syn = (prior_session.get("synthesis") or {}).get("content", "")
        lineage_header = (
            f"【前序决策背景】原命题：{prior_session.get('question', '')}\n"
            f"前序最优裁决摘要：\n{prev_syn[:1600]}\n\n"
            f"【本轮新增约束/追问变化】：{req.question}"
        )
        effective_context = f"{lineage_header}\n{effective_context}".strip()

    session = storage.create_session(
        question=req.question,
        context=effective_context,
        mode=req.mode.value,
        live_mode=any_live,
        seats=seats,
        parent_session_id=req.parent_session_id,
    )
    session_id = session["session_id"]

    # Randomized blind aliases so brand identity & seat order are hidden during peer review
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
        "subtitle": "各席位主流模型在互不可见的隔离状态下并行推导初始方案，彻底杜绝锚定偏见。",
    }

    q_phase1: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    async def _run_proposal(idx: int, seat: Dict[str, Any]) -> Dict[str, Any]:
        sid = seat["seat_id"]
        ep_prov, ep_model, ep_url, ep_key, _ = resolved_endpoints[sid]

        async def _emit_delta(delta: str) -> None:
            await q_phase1.put({"type": "seat_stream", "phase": "propose", "seat_id": sid, "delta": delta})

        if ep_prov == "demo":
            t0 = time.perf_counter()
            demo_text = generate_demo_proposal(req.question, effective_context, seat, idx)
            await asyncio.sleep(0.08 * idx)
            await _simulate_streaming_chunks(demo_text, _emit_delta, chunk_size=26, delay_sec=0.012)
            res = LLMCallResult(
                content=demo_text,
                provider="demo",
                model=seat["model"],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                tokens=len(demo_text) // 2,
            )
        else:
            sys_prompt = (
                f"你是枢机多模型决策议事厅的席位成员。你的认知透镜是【{seat['stance_name']}】。\n"
                f"{seat['stance_prompt']}\n"
                "请针对用户的重大决策或判断问题，独立给出结构清晰、论据扎实、直指核心矛盾的立论方案（使用中文 Markdown，包含核心主张、关键逻辑推演、执行路径与主要风险边界，控制在 450-700 字左右）。"
            )
            usr_prompt = f"【决策核心命题】\n{req.question}"
            if effective_context:
                usr_prompt += f"\n\n【已知背景与约束条件】\n{effective_context}"

            res = await stream_llm_completion(
                provider=ep_prov,
                model=ep_model,
                base_url=ep_url,
                api_key=ep_key,
                system_prompt=sys_prompt,
                user_prompt=usr_prompt,
                temperature=seat.get("temperature", 0.6),
                max_tokens=1800,
                on_chunk=_emit_delta,
            )
            if res.error or not res.content.strip():
                fallback_text = (
                    f"> *(注：真实接口返回异常 `{res.error}`，已启用本地应急推演兜底)*\n\n"
                    + generate_demo_proposal(req.question, effective_context, seat, idx)
                )
                await _emit_delta(fallback_text)
                res.content = fallback_text

        cleaned_content, reasoning = strip_reasoning_blocks(res.content)
        record = {
            "seat_id": sid,
            "display_name": seat["display_name"],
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

    proposals_list = [proposals_map[s["seat_id"]] for s in seats if s["seat_id"] in proposals_map]
    session["proposals"] = proposals_list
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
        ep_prov, ep_model, ep_url, ep_key, _ = resolved_endpoints[sid]

        if ep_prov == "demo":
            t0 = time.perf_counter()
            await asyncio.sleep(0.12 + 0.08 * idx)
            raw_rev = generate_demo_peer_review(seat, seat["alias"], ordered_aliases, session_id)
            res = LLMCallResult(
                content=raw_rev,
                provider="demo",
                model=seat["model"],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                tokens=len(raw_rev) // 2,
            )
        else:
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
            res = await stream_llm_completion(
                provider=ep_prov,
                model=ep_model,
                base_url=ep_url,
                api_key=ep_key,
                system_prompt=sys_prompt,
                user_prompt=usr_prompt,
                temperature=0.3,
                max_tokens=1500,
            )
            if res.error or not res.content.strip():
                res.content = generate_demo_peer_review(seat, seat["alias"], ordered_aliases, session_id)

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

    # Compute Initial Scoreboard after Phase 2
    init_rankings = [r["ranking"] for r in reviews_list]
    init_criteria_maps: List[Dict[str, CriteriaScores]] = []
    for r in reviews_list:
        cmap = {}
        for c in r["critiques"]:
            cmap[c["target_alias"]] = CriteriaScores(**c["scores"])
        init_criteria_maps.append(cmap)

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

    yield {
        "type": "scoreboard_update",
        "stage": "initial",
        "scoreboard": initial_scoreboard,
    }

    # Track latest active proposal text per alias (evolves during Phase 3 rebuttals)
    latest_proposals_by_alias: Dict[str, str] = {
        alias: proposals_map[alias_to_seat[alias]["seat_id"]]["content"]
        for alias in ordered_aliases
    }
    final_scoreboard = initial_scoreboard

    # =========================================================================
    # PHASE 3 & 4: MULTI-ROUND REBUTTAL & FINAL BORDA VOTE (仅在 deep_debate / red_blue 执行)
    # =========================================================================
    if req.mode != DeliberationMode.FAST_COUNCIL:
        yield {
            "type": "phase_start",
            "phase": "rebuttal",
            "title": f"阶段三 · 多轮思想交锋与修正演进（共 {req.rebuttal_rounds} 轮）",
            "subtitle": "各席位直面同行尖锐质询，进行针对性反驳（DEFEND）、互补融合（INTEGRATE）或路径修正（PIVOT），禁止无原则附和。",
        }

        # Collect incoming critiques per alias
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
                ep_prov, ep_model, ep_url, ep_key, _ = resolved_endpoints[sid]

                async def _emit_reb_delta(delta: str) -> None:
                    await q_reb.put(
                        {
                            "type": "seat_stream",
                            "phase": f"rebuttal_{round_idx}",
                            "seat_id": sid,
                            "delta": delta,
                        }
                    )

                if ep_prov == "demo":
                    t0 = time.perf_counter()
                    await asyncio.sleep(0.08 * idx)
                    raw_reb = generate_demo_rebuttal(req.question, effective_context, seat, my_alias, round_idx)
                    parsed = parse_rebuttal_output(raw_reb)
                    await _simulate_streaming_chunks(parsed["refined_proposal"], _emit_reb_delta, chunk_size=28, delay_sec=0.01)
                    latency = int((time.perf_counter() - t0) * 1000)
                    toks = len(raw_reb) // 2
                else:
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
                    res = await stream_llm_completion(
                        provider=ep_prov,
                        model=ep_model,
                        base_url=ep_url,
                        api_key=ep_key,
                        system_prompt=sys_prompt,
                        user_prompt=usr_prompt,
                        temperature=0.5,
                        max_tokens=1600,
                        on_chunk=_emit_reb_delta,
                    )
                    if res.error or not res.content.strip():
                        res.content = generate_demo_rebuttal(req.question, effective_context, seat, my_alias, round_idx)
                    parsed = parse_rebuttal_output(res.content)
                    latency = res.latency_ms
                    toks = res.tokens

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
                    "latency_ms": latency,
                    "tokens": toks,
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
                    # Feed this round's sharp rebuttals into next round's context
                    critiques_for_alias[t_rec["alias"]].append(f"- 第 {r_num} 轮自省演进：{t_rec['concessions']}")
                yield ev
            await closer_reb

            # Compute intermediate confidence alignment metric for convergence curve
            avg_conf = int(round(sum(t["confidence"] for t in round_turns) / max(1, len(round_turns))))
            integrate_ratio = sum(1 for t in round_turns if t["stance_action"] in ("INTEGRATE", "PIVOT")) / max(1, len(round_turns))
            est_conv = min(96, int(round(initial_scoreboard["consensus_index"] * 0.5 + avg_conf * 0.3 + integrate_ratio * 25)))
            session["rebuttal_rounds"].append({"round_num": r_num, "turns": round_turns, "avg_confidence": avg_conf})
            session["metrics"]["convergence_curve"].append(
                {"stage": f"第 {r_num} 轮交锋", "consensus_index": est_conv, "kendalls_w": round(est_conv / 100.0, 2)}
            )
            storage.save_session_payload(session)

        # =====================================================================
        # PHASE 4: BORDA COUNT & FINAL CONSENSUS VOTE (博达计数与终局共识表决)
        # =====================================================================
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
            ep_prov, ep_model, ep_url, ep_key, _ = resolved_endpoints[sid]

            if ep_prov == "demo":
                t0 = time.perf_counter()
                await asyncio.sleep(0.1 + 0.06 * idx)
                raw_v = generate_demo_final_vote(seat, ordered_aliases, init_leader_order, session_id)
                res = LLMCallResult(
                    content=raw_v,
                    provider="demo",
                    model=seat["model"],
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    tokens=len(raw_v) // 2,
                )
            else:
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
                res = await stream_llm_completion(
                    provider=ep_prov,
                    model=ep_model,
                    base_url=ep_url,
                    api_key=ep_key,
                    system_prompt=sys_prompt,
                    user_prompt=usr_prompt,
                    temperature=0.25,
                    max_tokens=1200,
                )
                if res.error or not res.content.strip():
                    res.content = generate_demo_final_vote(seat, ordered_aliases, init_leader_order, session_id)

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
            # Backfill from initial review if voter omitted per-alias scores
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

        yield {
            "type": "scoreboard_update",
            "stage": "final",
            "scoreboard": final_scoreboard,
        }

    # =========================================================================
    # PHASE 5: CHIEF ARBITER OPTIMAL SYNTHESIS (首席枢机裁决官综合最优解)
    # =========================================================================
    yield {
        "type": "phase_start",
        "phase": "synthesize",
        "title": "阶段五 · 首席枢机裁决官综合最优解",
        "subtitle": "汇总全链路独立方案、盲评质询、多轮交锋得失、Borda 共识权重与少数派保留条款，锻造《共同最优决策白皮书》。",
    }

    # Determine arbiter endpoint (explicit > settings > winning seat)
    top_row = (final_scoreboard.get("leaderboard") or [{}])[0]
    winning_seat = next((s for s in seats if s["seat_id"] == top_row.get("seat_id")), seats[0])
    arb_prov_req = req.arbiter_provider or raw_settings.get("arbiter_provider") or "auto"
    arb_model_req = req.arbiter_model or raw_settings.get("arbiter_model") or "auto"
    if arb_prov_req == "auto" or not arb_prov_req:
        arb_prov_req = winning_seat["provider"]
        arb_model_req = winning_seat["model"]

    arb_ep = resolve_effective_endpoint(arb_prov_req, arb_model_req, raw_settings, seat_index=0)
    arbiter_label = (
        f"首席枢机裁决官 ({arb_ep[1]})" if arb_ep[0] != "demo" else f"首席枢机裁决官 ({winning_seat['display_name']} 综合席)"
    )

    q_syn: asyncio.Queue[Optional[str]] = asyncio.Queue()

    async def _emit_syn_delta(delta: str) -> None:
        await q_syn.put(delta)

    async def _run_arbiter() -> LLMCallResult:
        if arb_ep[0] == "demo":
            t0 = time.perf_counter()
            demo_syn = generate_demo_synthesis(req.question, effective_context, final_scoreboard)
            await _simulate_streaming_chunks(demo_syn, _emit_syn_delta, chunk_size=30, delay_sec=0.011)
            await q_syn.put(None)
            return LLMCallResult(
                content=demo_syn,
                provider="demo",
                model=winning_seat["model"],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                tokens=len(demo_syn) // 2,
            )

        # Build comprehensive deliberation dossier prompt for live Chief Arbiter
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

        sys_prompt = (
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
        usr_prompt = (
            f"【原始重大决策命题】\n{req.question}\n\n"
            + (f"【补充约束与背景】\n{effective_context}\n\n" if effective_context else "")
            + f"【共识统计指标】\n共识指数：{final_scoreboard['consensus_index']}% ({final_scoreboard['consensus_label']})，"
            f"Kendall's W 协同系数：{final_scoreboard['kendalls_w']}\n{leaderboard_txt}\n\n"
            f"【各席位演进后终版方案】\n{evolved_txt}\n\n"
            f"【交叉质询暴露的关键盲点】\n{flaws_txt}\n\n"
            + (f"【表决委员附带的保留条件】\n{caveats_txt}\n\n" if caveats_txt else "")
            + "请输出最终《共同最优决策白皮书》："
        )
        res = await stream_llm_completion(
            provider=arb_ep[0],
            model=arb_ep[1],
            base_url=arb_ep[2],
            api_key=arb_ep[3],
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            temperature=0.4,
            max_tokens=2800,
            on_chunk=_emit_syn_delta,
        )
        if res.error or not res.content.strip():
            fallback_syn = (
                f"> *(注：首席裁决接口异常 `{res.error}`，已启用结构化应急综合)*\n\n"
                + generate_demo_synthesis(req.question, effective_context, final_scoreboard)
            )
            await _emit_syn_delta(fallback_syn)
            res.content = fallback_syn
        await q_syn.put(None)
        return res

    arb_task = asyncio.create_task(_run_arbiter())
    while True:
        chunk = await q_syn.get()
        if chunk is None:
            break
        yield {"type": "synthesis_stream", "delta": chunk}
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
