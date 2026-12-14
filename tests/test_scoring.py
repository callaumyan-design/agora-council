"""Unit tests for blind alias assignment, fault-tolerant parsers, Borda count, and Kendall's W math."""

from agora.models import CriteriaScores
from agora.scoring import (
    assign_blind_aliases,
    compute_consensus_scoreboard,
    parse_peer_review_output,
    parse_rebuttal_output,
    strip_reasoning_blocks,
)


def test_strip_reasoning_blocks():
    raw = "<think>Let me analyze step by step...</think>\n\n### 核心主张\n采用双轨制。"
    cleaned, reason = strip_reasoning_blocks(raw)
    assert "### 核心主张" in cleaned
    assert "<think>" not in cleaned
    assert "step by step" in reason


def test_assign_blind_aliases_bijection():
    seats = ["s1", "s2", "s3", "s4"]
    mapping = assign_blind_aliases(seats, "session_abc_123")
    assert set(mapping.keys()) == set(seats)
    assert set(mapping.values()) == {"Alpha", "Beta", "Gamma", "Delta"}
    # Deterministic for same seed
    assert mapping == assign_blind_aliases(seats, "session_abc_123")


def test_kendalls_w_unanimous_vs_divergent():
    aliases = ["Alpha", "Beta", "Gamma", "Delta"]
    meta = {a: {"seat_id": a, "display_name": a, "model": "m", "stance_name": "s"} for a in aliases}
    cmaps = [
        {a: CriteriaScores(logic=9 - i, feasibility=9 - i, risk_control=9 - i, insight=9 - i) for i, a in enumerate(aliases)}
        for _ in range(4)
    ]

    # 1. Unanimous agreement -> Kendall's W == 1.0, Consensus Index == 100
    unanimous = [["Alpha", "Beta", "Gamma", "Delta"]] * 4
    sb_uni = compute_consensus_scoreboard(aliases, meta, unanimous, cmaps)
    assert sb_uni["kendalls_w"] == 1.0
    assert sb_uni["consensus_index"] == 100
    assert sb_uni["leaderboard"][0]["alias"] == "Alpha"

    # 2. Cyclic Latin square rankings -> rank sums equal -> Kendall's W == 0.0
    cyclic = [
        ["Alpha", "Beta", "Gamma", "Delta"],
        ["Beta", "Gamma", "Delta", "Alpha"],
        ["Gamma", "Delta", "Alpha", "Beta"],
        ["Delta", "Alpha", "Beta", "Gamma"],
    ]
    sb_div = compute_consensus_scoreboard(aliases, meta, cyclic, [])
    assert sb_div["kendalls_w"] == 0.0


def test_parse_peer_review_and_rebuttal_fallbacks():
    aliases = ["Alpha", "Beta", "Gamma"]
    raw_fallback = "我认为各方案互有优劣。\nRANKING: Gamma > Alpha > Beta"
    critiques, ranking = parse_peer_review_output(raw_fallback, aliases)
    assert ranking == ["Gamma", "Alpha", "Beta"]
    assert len(critiques) == 3

    reb_json = '```json\n{"stance_action": "DEFEND", "key_rebuttal": "反驳带宽质疑", "concessions": "吸收熔断线", "refined_proposal": "新版方案", "confidence": 91}\n```'
    parsed_reb = parse_rebuttal_output(reb_json)
    assert parsed_reb["stance_action"] == "DEFEND"
    assert parsed_reb["confidence"] == 91
    assert parsed_reb["refined_proposal"] == "新版方案"


def test_extract_topic_and_options_chinese_clauses():
    from agora.demo_simulator import _extract_topic_and_options

    _, opt_a, opt_b, dom = _extract_topic_and_options(
        "初创团队做企业级 AI 产品，应优先切入高客单价私有化部署大客户，还是坚持公有云标准化 PLG 订阅？",
        "",
    )
    assert opt_a == "切入高客单价私有化部署大客户"
    assert opt_b == "坚持公有云标准化 PLG 订阅"
    assert dom == "tech" or dom == "business"


def test_leave_one_out_strips_self_votes_and_recovers_kendalls_w():
    aliases = ["Alpha", "Beta", "Gamma"]
    meta = {a: {"seat_id": a, "display_name": a, "model": "m", "stance_name": "s"} for a in aliases}
    # Every model puts itself #1 and gives itself 10/10, while agreeing externally on Beta > Alpha > Gamma
    rankings = [
        ["Alpha", "Beta", "Gamma"],
        ["Beta", "Alpha", "Gamma"],
        ["Gamma", "Beta", "Alpha"],
    ]
    cmaps = [
        {
            "Alpha": CriteriaScores(logic=10, feasibility=10, risk_control=10, insight=10),
            "Beta": CriteriaScores(logic=9, feasibility=9, risk_control=9, insight=9),
            "Gamma": CriteriaScores(logic=6, feasibility=6, risk_control=6, insight=6),
        },
        {
            "Alpha": CriteriaScores(logic=8, feasibility=8, risk_control=8, insight=8),
            "Beta": CriteriaScores(logic=10, feasibility=10, risk_control=10, insight=10),
            "Gamma": CriteriaScores(logic=6, feasibility=6, risk_control=6, insight=6),
        },
        {
            "Alpha": CriteriaScores(logic=8, feasibility=8, risk_control=8, insight=8),
            "Beta": CriteriaScores(logic=9, feasibility=9, risk_control=9, insight=9),
            "Gamma": CriteriaScores(logic=10, feasibility=10, risk_control=10, insight=10),
        },
    ]
    sb = compute_consensus_scoreboard(
        aliases, meta, rankings, cmaps, voter_aliases=["Alpha", "Beta", "Gamma"], exclude_self=True
    )
    assert sb["blind_mode"] == "leave_one_out"
    assert sb["kendalls_w"] == 1.0
    assert sb["consensus_index"] == 100
    assert sb["leaderboard"][0]["alias"] == "Beta"
    assert sb["leaderboard"][0]["criteria"]["logic"] == 9.0
    assert sb["leaderboard"][2]["alias"] == "Gamma"
    assert sb["leaderboard"][2]["criteria"]["logic"] == 6.0


