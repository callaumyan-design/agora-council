"""Async tests for the 5-phase deliberation engine, Red-Blue stress roles, and smart provider routing."""

import pytest

from agora.engine import run_deliberation_stream
from agora.models import DeliberationMode, DeliberationRequest
from agora.providers import resolve_effective_endpoint
from agora.storage import AgoraStorage


@pytest.mark.asyncio
async def test_deep_debate_full_pipeline(tmp_path):
    storage = AgoraStorage(db_path=tmp_path / "test_agora.db")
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
    assert "共同最优解" in saved["synthesis"]["content"]


@pytest.mark.asyncio
async def test_fast_council_and_red_blue_modes(tmp_path):
    storage = AgoraStorage(db_path=tmp_path / "test_modes.db")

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


def test_single_key_smart_routing():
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
