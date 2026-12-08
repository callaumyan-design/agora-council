"""Unit and API tests for v2.5.0 dshx-token-cost-style Token Usage & Cost Metering."""

from __future__ import annotations

import os
import time
from datetime import datetime

from fastapi.testclient import TestClient

from agora.main import create_app
from agora.token_cost import (
    build_token_cost_usage_report,
    compute_call_cost_usd,
    extract_session_usage_calls,
    resolve_cost_window,
    resolve_model_price,
)


def test_cny_native_and_usd_pricing_round_trip():
    # CNY-native models (qwen4-max, deepseek-chat) must yield exact RMB totals regardless of FX rate.
    for fx in (6.8, 7.1, 7.35):
        p_qwen = resolve_model_price("qwen", "qwen4-max", fx)
        assert p_qwen.priced is True
        assert p_qwen.native_currency == "CNY"
        cost_usd = compute_call_cost_usd(
            {"input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000, "cache_write": 0},
            p_qwen,
        )
        # 2.4 + 9.6 + 0.24 = 12.24 CNY exact
        assert abs(cost_usd * fx - 12.24) < 1e-6

        p_ds = resolve_model_price("deepseek", "deepseek-chat", fx)
        assert p_ds.priced is True
        ds_usd = compute_call_cost_usd({"input": 1_000_000, "output": 1_000_000, "cache_read": 0, "cache_write": 0}, p_ds)
        assert abs(ds_usd * fx - 5.0) < 1e-6

    # USD-quoted models (GPT-6.2-Sol & Gemini 4 Neon)
    p_sol = resolve_model_price("chatgpt_sub", "gpt-6.2-sol", 7.1)
    assert p_sol.priced is True
    assert p_sol.label == "gpt-6.2-sol"
    sol_usd = compute_call_cost_usd({"input": 500_000, "output": 200_000, "cache_read": 1_000_000, "cache_write": 0}, p_sol)
    # 0.5*2 + 0.2*10 + 1*0.2 = 3.20 USD
    assert abs(sol_usd - 3.20) < 1e-6

    # Ollama is locally free ($0 and priced=True so never flagged unpriced)
    p_oll = resolve_model_price("ollama", "llama3.3:70b", 7.1)
    assert p_oll.priced is True
    assert compute_call_cost_usd({"input": 500_000, "output": 500_000}, p_oll) == 0.0

    # Unknown custom model flagged unpriced
    p_unk = resolve_model_price("custom", "mystery-unlisted-9b", 7.1)
    assert p_unk.priced is False


def test_disjoint_4_bucket_rollup_route_merge_and_demo_exclusion():
    now_ms = int(time.time() * 1000)
    today_iso = datetime.now().date().isoformat()
    win = resolve_cost_window("30", None, None)

    sessions = [
        # Demo session should be completely excluded
        {
            "session_id": "dec_demo_1",
            "live_mode": False,
            "usage_calls": [
                {
                    "ts_ms": now_ms,
                    "provider": "demo",
                    "model": "sandbox-a",
                    "billing_mode": "demo",
                    "input": 5000,
                    "output": 5000,
                    "total": 10000,
                }
            ],
        },
        # Live session with API + subscription + multi-route same model
        {
            "session_id": "dec_live_1",
            "live_mode": True,
            "usage_calls": [
                {
                    "ts_ms": now_ms,
                    "provider": "qwen",
                    "model": "qwen4-max",
                    "billing_mode": "api",
                    "input": 1000,
                    "output": 2000,
                    "cache_read": 500,
                    "cache_write": 0,
                    "reasoning": 900,  # already included in output; must NOT add to total
                    "total": 3500,
                    "exact": True,
                },
                {
                    "ts_ms": now_ms,
                    "provider": "openrouter",
                    "model": "qwen/qwen4-max",
                    "billing_mode": "api",
                    "input": 500,
                    "output": 500,
                    "cache_read": 0,
                    "cache_write": 0,
                    "reasoning": 0,
                    "total": 1000,
                    "exact": True,
                },
                {
                    "ts_ms": now_ms,
                    "provider": "chatgpt_sub",
                    "model": "gpt-6.2-sol",
                    "billing_mode": "subscription",
                    "input": 2000,
                    "output": 1000,
                    "cache_read": 0,
                    "cache_write": 0,
                    "reasoning": 0,
                    "total": 3000,
                    "exact": False,
                },
            ],
        },
    ]

    report = build_token_cost_usage_report(sessions, win, {"usdToCny": 7.1, "source": "test", "fetchedAt": now_ms})
    tot = report["total"]
    assert tot["total"] == tot["input"] + tot["output"] + tot["cacheRead"] + tot["cacheWrite"]
    assert tot["total"] == 7500
    assert tot["reasoning"] == 900
    assert tot["calls"] == 3
    assert tot["sessions"] == 1
    assert tot["apiCalls"] == 2
    assert tot["subCalls"] == 1
    assert tot["apiCost"] > 0
    assert tot["subCost"] > 0
    assert abs((tot["apiCost"] + tot["subCost"]) - tot["cost"]) < 1e-9

    # Multi-route merge on qwen4-max
    qwen_row = next(m for m in report["models"] if m["label"] == "qwen4-max")
    assert len(qwen_row["routes"]) == 2
    assert qwen_row["total"] == 4500

    # Hourly sum == daily sum == total
    assert sum(h["total"] for h in report["hours"]) == tot["total"]
    assert sum(d["total"] for d in report["days"]) == tot["total"]
    assert report["days"][0]["date"] == today_iso


def test_legacy_session_backfill_and_report_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("AGORA_DISABLE_EXTERNAL_FX", "1")
    app = create_app(db_path=tmp_path / "cost.db")
    storage = app.state.storage

    # Insert a legacy v2.4.1 live session (no `usage_calls` key)
    sess = storage.create_session(
        question="30万两年后买房首付怎么配置？",
        context="不想冒本金亏损风险",
        mode="fast_council",
        live_mode=True,
        seats=[
            {"seat_id": "seat_1", "display_name": "Qwen4 Max", "provider": "qwen", "model": "qwen4-max", "effective_provider": "qwen", "effective_model": "qwen4-max"},
            {"seat_id": "seat_2", "display_name": "GPT-6.2-Sol", "provider": "chatgpt_sub", "model": "gpt-6.2-sol", "effective_provider": "chatgpt_sub", "effective_model": "gpt-6.2-sol"},
        ],
    )
    sess.pop("usage_calls", None)
    sess["proposals"] = [
        {"seat_id": "seat_1", "provider": "qwen", "model": "qwen4-max", "content": "建议以两年期大额存单和短债基金为主，严控波动。", "tokens": 900, "failed": False},
        {"seat_id": "seat_2", "provider": "chatgpt_sub", "model": "gpt-6.2-sol", "content": "建议分层配置：70% 存款 + 30% 国债逆回购与货基。", "tokens": 1100, "failed": False},
    ]
    sess["synthesis"] = {
        "arbiter_name": "综合总结",
        "provider": "qwen",
        "model": "qwen4-max",
        "content": "综合建议：两年内要用的买房首付核心原则是保本和到期日匹配。",
        "tokens": 1200,
    }
    sess["status"] = "completed"
    storage.save_session_payload(sess)

    # Verify backfill extracts 3 calls
    extracted = extract_session_usage_calls(sess)
    assert len(extracted) == 3

    # Verify HTTP endpoint + reversed custom date window normalization
    client = TestClient(app)
    today = datetime.now().date().isoformat()
    r = client.get(f"/api/token-cost/report?from={today}&to=2020-01-01")
    assert r.status_code == 200
    body = r.json()
    assert body["usage"]["available"] is True
    assert body["usage"]["truncated"] is True
    assert body["usage"]["windowDays"] == 365
    assert body["usage"]["total"]["calls"] == 3
    assert body["usage"]["total"]["cost"] > 0
    assert body["usage"]["meta"]["usdToCny"] == 7.1
