"""Async tests for the 5-phase deliberation engine, Red-Blue stress roles, and smart provider routing."""

import pytest

from agora.engine import run_deliberation_stream
from agora.models import DeliberationMode, DeliberationRequest, SeatConfig
from agora.providers import resolve_effective_endpoint
from agora.storage import AgoraStorage


@pytest.mark.asyncio
async def test_deep_debate_full_pipeline(tmp_path):
    storage = AgoraStorage(db_path=tmp_path / "test_agora.db")
    storage.update_settings({"force_demo_mode": True})
    req = DeliberationRequest(
        question="初创公司应该优先切入私有化大客户还是公有云 PLG 订阅？",
        context="9人团队，14个月现金流",
        mode=DeliberationMode.DEEP_DEBATE,
        rebuttal_rounds=2,
    )

    events = []
    async for ev in run_deliberation_stream(req, storage):
        events.append(ev)

    event_types = [e["type"] for e in events]
    assert "session_init" in event_types
    assert "proposal_ready" in event_types
    assert "review_ready" in event_types
    assert "rebuttal_ready" in event_types
    assert "vote_ready" in event_types
    assert "synthesis_ready" in event_types
    assert event_types[-1] == "session_complete"

    sid = events[0]["session_id"]
    saved = storage.get_session(sid)
    assert saved is not None
    assert saved["status"] == "completed"
    assert len(saved["proposals"]) == 4
    assert len(saved["peer_reviews"]) == 4
    assert len(saved["rebuttal_rounds"]) == 2
    assert len(saved["final_votes"]) == 4
    assert saved["final_scoreboard"]["consensus_index"] > 0
    assert "直接结论" in saved["synthesis"]["content"]


@pytest.mark.asyncio
async def test_fast_council_and_red_blue_modes(tmp_path):
    storage = AgoraStorage(db_path=tmp_path / "test_modes.db")
    storage.update_settings({"force_demo_mode": True})

    # Fast council skips rebuttal & vote
    req_fast = DeliberationRequest(
        question="技术栈选 Rust 还是 Go？",
        mode=DeliberationMode.FAST_COUNCIL,
    )
    fast_events = [ev async for ev in run_deliberation_stream(req_fast, storage)]
    fast_types = {e["type"] for e in fast_events}
    assert "rebuttal_ready" not in fast_types
    assert "vote_ready" not in fast_types
    assert "synthesis_ready" in fast_types

    # Red-Blue assigns adversarial roles automatically
    req_rb = DeliberationRequest(
        question="是否投入 40% 预算自研微调底座模型？",
        mode=DeliberationMode.RED_BLUE,
        rebuttal_rounds=1,
    )
    rb_events = [ev async for ev in run_deliberation_stream(req_rb, storage)]
    init_ev = rb_events[0]
    stance_ids = [s["stance_id"] for s in init_ev["seats"]]
    assert stance_ids[:2] == ["blue_proponent", "red_prosecutor"]


def test_single_key_smart_routing(monkeypatch):
    monkeypatch.setattr("agora.local_cli.find_cli_binary", lambda *a, **kw: None)
    # Only OpenRouter key configured -> Anthropic seat routes cleanly via OpenRouter
    raw_or = {"keys": {"openrouter": "sk-or-test123456"}, "force_demo_mode": False}
    prov, model, url, key, note = resolve_effective_endpoint("anthropic", "claude-sonnet-4-20250514", raw_or, 1)
    assert prov == "openrouter"
    assert model == "anthropic/claude-sonnet-4"
    assert key == "sk-or-test123456"
    assert "OpenRouter" in note

    # Only DeepSeek key configured -> OpenAI seat routes to DeepSeek without crashing
    raw_ds = {"keys": {"deepseek": "sk-ds-99998888"}, "force_demo_mode": False}
    prov2, model2, _, key2, _ = resolve_effective_endpoint("openai", "gpt-4o", raw_ds, 0)
    assert prov2 == "deepseek"
    assert model2 in ("deepseek-chat", "deepseek-reasoner")
    assert key2 == "sk-ds-99998888"


@pytest.mark.asyncio
async def test_auto_assign_roles_distinct_and_domain_aware(tmp_path):
    storage = AgoraStorage(db_path=tmp_path / "test_auto_roles.db")
    storage.update_settings({"force_demo_mode": True})
    req = DeliberationRequest(
        question="日订单峰值 1500 万的清结算数据库架构选 PostgreSQL 还是 TiDB？",
        context="DBA 团队仅 4 人，高可用要求 99.99%",
        mode=DeliberationMode.FAST_COUNCIL,
        auto_assign_roles=True,
        seats=[
            SeatConfig(seat_id="s1", display_name="ChatGPT", provider="openai", model="gpt-4o", stance_id="auto"),
            SeatConfig(seat_id="s2", display_name="Claude", provider="anthropic", model="claude-sonnet-4-20250514", stance_id="auto"),
            SeatConfig(seat_id="s3", display_name="Gemini", provider="gemini", model="gemini-2.5-pro", stance_id="auto"),
            SeatConfig(seat_id="s4", display_name="DeepSeek-R1", provider="deepseek", model="deepseek-reasoner", stance_id="auto"),
        ],
    )
    events = [ev async for ev in run_deliberation_stream(req, storage)]
    init_ev = events[0]
    assert init_ev["type"] == "session_init"
    assert init_ev["roles_auto_assigned"] is True
    seats = init_ev["seats"]
    stance_ids = [s["stance_id"] for s in seats]
    assert len(set(stance_ids)) == 4
    assert all(s["stance_id"] != "auto" for s in seats)
    assert all(bool(s.get("role_reason")) for s in seats)
    assert any(ev["type"] == "roles_assigned" for ev in events)


@pytest.mark.asyncio
async def test_live_failure_never_injects_demo_fallback(tmp_path, monkeypatch):
    """When a live model fails in live mode, engine must surface honest error and never substitute demo MBA prose."""
    from agora.providers import LLMCallResult

    storage = AgoraStorage(db_path=tmp_path / "test_live_fail.db")
    storage.update_settings({"force_demo_mode": False, "custom_base_url": "http://127.0.0.1:9/v1"})

    async def _fake_stream_fail(**kwargs):
        if kwargs.get("model") == "bad-model":
            return LLMCallResult(content="", provider="custom", model="bad-model", latency_ms=15, error="simulated 502 error")
        return LLMCallResult(
            content="这是一个真实的回答，建议先核实核心条件再做决定。",
            provider="custom",
            model=kwargs.get("model", "good-model"),
            latency_ms=20,
            tokens=50,
        )

    monkeypatch.setattr("agora.engine.stream_llm_completion", _fake_stream_fail)

    req = DeliberationRequest(
        question="硕士毕业读博还是工作？",
        mode=DeliberationMode.FAST_COUNCIL,
        seats=[
            SeatConfig(seat_id="s1", display_name="GoodModel", provider="custom", model="good-model", stance_id="first_principles"),
            SeatConfig(seat_id="s2", display_name="BadModel", provider="custom", model="bad-model", stance_id="devils_advocate"),
        ],
    )
    events = [ev async for ev in run_deliberation_stream(req, storage)]
    proposals = [e["proposal"] for e in events if e["type"] == "proposal_ready"]
    bad_prop = next(p for p in proposals if p["seat_id"] == "s2")
    assert bad_prop["failed"] is True
    assert "502" in bad_prop["error"]
    assert "杠铃策略" not in bad_prop["content"]
    assert "DRI" not in bad_prop["content"]

    syn = next(e["synthesis"] for e in events if e["type"] == "synthesis_ready")
    assert "这是一个真实的回答" in syn["content"]
    assert "杠铃策略" not in syn["content"]


@pytest.mark.asyncio
async def test_v02_quality_upgrades_coordinator_preflight_loo_arbiter_and_straggler(tmp_path, monkeypatch):
    import asyncio
    from agora.providers import LLMCallResult
    from agora.tools import ToolRegistry

    storage = AgoraStorage(db_path=tmp_path / "test_v02.db")
    storage.update_settings({"force_demo_mode": False, "custom_base_url": "http://127.0.0.1:9/v1"})
    monkeypatch.setenv("AGORA_STRAGGLER_GRACE_MS", "80")

    captured_calls = []

    async def _fake_stream(**kwargs):
        sys_p = kwargs.get("system_prompt", "")
        usr_p = kwargs.get("user_prompt", "")
        model = kwargs.get("model", "")
        captured_calls.append({"model": model, "sys": sys_p, "usr": usr_p})
        if "分工协调员" in sys_p:
            return LLMCallResult(
                content='{"seat_1":{"stance_id":"first_principles","role_title":"核心架构拆解","focus":"评估扩展边界"},"seat_2":{"stance_id":"devils_advocate","role_title":"隐性风险挑刺","focus":"排查迁移成本"},"seat_3":{"stance_id":"pragmatic_operator","role_title":"分阶段落地","focus":"制定渐进方案"}}',
                provider="custom",
                model=model,
                tokens=80,
            )
        if "事实预检索规划员" in sys_p:
            return LLMCallResult(
                content='{"queries":["PostgreSQL scaling benchmark 2026","TiDB operational overhead"]}',
                provider="custom",
                model=model,
                tokens=40,
            )
        if "匿名评审" in sys_p:
            if model == "slow-model":
                await asyncio.sleep(3.0)
            return LLMCallResult(
                content='```json\n{"evaluations":[{"alias":"Alpha","scores":{"logic":8.8,"feasibility":8.6,"risk_control":8.5,"insight":8.7},"merit":"稳妥","flaw":"偏保守"},{"alias":"Beta","scores":{"logic":9.1,"feasibility":8.9,"risk_control":8.8,"insight":9.0},"merit":"清晰","flaw":"缺回滚细节"},{"alias":"Gamma","scores":{"logic":7.5,"feasibility":7.6,"risk_control":7.4,"insight":7.5},"merit":"激进","flaw":"运维重"}],"ranking":["Beta","Alpha","Gamma"]}\n```',
                provider="custom",
                model=model,
                tokens=90,
            )
        if "首席决策顾问" in sys_p:
            return LLMCallResult(
                content="### 一、直接结论\n先用 PostgreSQL 单库优化并预留分区边界。\n\n### 二、核心理由与权衡\n算清人力与迁移账。",
                provider="custom",
                model=model,
                tokens=120,
            )
        return LLMCallResult(
            content=f"{model} 独立观点：建议先评估单机 PostgreSQL 垂直扩展。",
            provider="custom",
            model=model,
            tokens=100,
        )

    async def _fake_complete_with_tools(**kwargs):
        res = await _fake_stream(**kwargs)
        return res, []

    async def _fake_tool_exec(self, name, args):
        return {
            "ok": True,
            "output": f"联网搜索结果（关键词：{args.get('query', '')}）：1. **DB Benchmark**\n   URL: https://example.org/db\n   摘要: PostgreSQL handles 50k QPS cleanly.",
            "latency_ms": 5,
        }

    monkeypatch.setattr("agora.engine.stream_llm_completion", _fake_stream)
    monkeypatch.setattr("agora.engine.complete_llm_with_tools", _fake_complete_with_tools)
    monkeypatch.setattr(ToolRegistry, "execute", _fake_tool_exec)

    req = DeliberationRequest(
        question="小团队后台数据库该选 PostgreSQL 还是直接上分布式数据库？",
        mode=DeliberationMode.FAST_COUNCIL,
        auto_assign_roles=True,
        enable_tools=True,
        seats=[
            SeatConfig(seat_id="seat_rand_a", display_name="ModelA", provider="custom", model="fast-a", stance_id="auto"),
            SeatConfig(seat_id="seat_rand_b", display_name="ModelB", provider="custom", model="fast-b", stance_id="auto"),
            SeatConfig(seat_id="seat_rand_c", display_name="SlowC", provider="custom", model="slow-model", stance_id="auto"),
        ],
    )
    events = [ev async for ev in run_deliberation_stream(req, storage)]
    sid = events[0]["session_id"]
    saved = storage.get_session(sid)

    # 1. Coordinator mapped canonical seat_1..3 onto random seat_ids
    assert saved["roles_meta"]["source"] == "coordinator"
    assert saved["roles_meta"]["applied_count"] == 3
    assert saved["seats"][0]["stance_name"] == "核心架构拆解"

    # 2. Pre-flight shared facts ran and fed ALL seats
    assert len(saved["preflight_facts"]) == 2
    propose_calls = [c for c in captured_calls if "独立建议" in c["sys"]]
    assert len(propose_calls) == 3
    assert all("会前联网核实的共享参考资料" in c["usr"] and "example.org/db" in c["usr"] for c in propose_calls)

    # 3. Leave-one-out blind critique hid each seat's own proposal
    assert saved["initial_scoreboard"]["blind_mode"] == "leave_one_out"
    crit_calls = [c for c in captured_calls if "匿名评审" in c["sys"]]
    for seat in saved["seats"]:
        my_crit = next(c for c in crit_calls if c["model"] == seat["model"])
        assert f"## 方案 {seat['alias']}" not in my_crit["usr"]

    # 4. Straggler grace auto-skipped SlowC in critique phase without stalling
    assert any(e["type"] == "straggler_warning" for e in events)
    assert any(e["type"] == "phase_stragglers_skipped" for e in events)
    slow_rev = next(r for r in saved["peer_reviews"] if r["reviewer_seat_id"] == "seat_rand_c")
    assert slow_rev["failed"] is True and slow_rev["skipped"] is True

    # 5. Chief arbiter received real names, leaderboard, and alias-ban instruction
    arb_call = next(c for c in captured_calls if "首席决策顾问" in c["sys"])
    assert "严禁暴露盲评代号" in arb_call["sys"]
    assert "留一法盲评（已剔除自评）共识榜单" in arb_call["usr"]
    assert "评方案 Alpha" not in arb_call["usr"]

