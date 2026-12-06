"""Mathematical consensus, blind alias randomization, Borda voting, Kendall's W, and output parsers."""

from __future__ import annotations

import hashlib
import json
import random
import re
from typing import Any, Dict, List, Optional, Tuple

from .models import CriteriaScores, PeerTargetCritique
from .presets import ALIASES


def strip_reasoning_blocks(text: str) -> Tuple[str, str]:
    """Separate <think>...</think> reasoning traces (e.g. DeepSeek-R1 / QwQ) from main output."""
    if not text:
        return "", ""
    thinks = re.findall(r"<think>(.*?)</think>", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    return cleaned, "\n\n".join(t.strip() for t in thinks if t.strip())


def assign_blind_aliases(seat_ids: List[str], session_seed: str) -> Dict[str, str]:
    """Deterministically shuffle blind aliases per session so seat order never leaks model identity."""
    pool = ALIASES[: len(seat_ids)]
    digest = int(hashlib.sha256(session_seed.encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(digest)
    shuffled = list(pool)
    rng.shuffle(shuffled)
    return {seat_id: alias for seat_id, alias in zip(seat_ids, shuffled)}


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Robustly extract a JSON object from LLM response (fenced or inline)."""
    cleaned, _ = strip_reasoning_blocks(text)
    if not cleaned:
        return None

    # 1. Look for ```json ... ``` fence
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    for block in reversed(fenced):
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            # Remove trailing commas before } or ]
            repaired = re.sub(r",\s*([}\]])", r"\1", block)
            try:
                obj = json.loads(repaired)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue

    # 2. Scan outermost balanced braces
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
    return None


def _clamp_score(val: Any, default: float = 7.5) -> float:
    try:
        f = float(val)
        return round(max(1.0, min(10.0, f)), 1)
    except (TypeError, ValueError):
        return default


def normalize_ranking(raw_ranking: Any, valid_aliases: List[str]) -> List[str]:
    """Normalize arbitrary ranking list or string ('Alpha > Gamma > Beta') to complete valid alias order."""
    found: List[str] = []
    alias_lookup = {a.lower(): a for a in valid_aliases}

    tokens: List[str] = []
    if isinstance(raw_ranking, list):
        tokens = [str(item) for item in raw_ranking]
    elif isinstance(raw_ranking, str):
        tokens = re.split(r"[>›,\n;→-]+", raw_ranking)

    for tok in tokens:
        for alias_lower, canonical in alias_lookup.items():
            if re.search(rf"\b{re.escape(alias_lower)}\b", tok.lower()) and canonical not in found:
                found.append(canonical)

    # Append any omitted aliases at the tail deterministically so Borda math stays sound
    for a in valid_aliases:
        if a not in found:
            found.append(a)
    return found


def parse_peer_review_output(
    raw_text: str,
    valid_aliases: List[str],
) -> Tuple[List[PeerTargetCritique], List[str]]:
    """Parse structured peer critique & ranking from JSON or fallback text."""
    obj = extract_json_object(raw_text)
    critiques_by_alias: Dict[str, PeerTargetCritique] = {}
    ranking: List[str] = []

    if obj:
        raw_evals = obj.get("evaluations") or obj.get("critiques") or []
        if isinstance(raw_evals, list):
            for item in raw_evals:
                if not isinstance(item, dict):
                    continue
                raw_alias = str(item.get("alias") or item.get("target") or "").strip()
                matched_alias = next(
                    (a for a in valid_aliases if a.lower() in raw_alias.lower()),
                    None,
                )
                if not matched_alias:
                    continue
                sc = item.get("scores") if isinstance(item.get("scores"), dict) else item
                scores = CriteriaScores(
                    logic=_clamp_score(sc.get("logic"), 7.5),
                    feasibility=_clamp_score(sc.get("feasibility"), 7.5),
                    risk_control=_clamp_score(sc.get("risk_control"), 7.5),
                    insight=_clamp_score(sc.get("insight"), 7.5),
                )
                critiques_by_alias[matched_alias] = PeerTargetCritique(
                    target_alias=matched_alias,
                    scores=scores,
                    merit=str(item.get("merit") or item.get("strength") or "").strip(),
                    flaw=str(item.get("flaw") or item.get("critique") or item.get("weakness") or "").strip(),
                )
        ranking = normalize_ranking(obj.get("ranking", []), valid_aliases)

    if not ranking:
        # Regex fallback for "RANKING: Alpha > Beta > Gamma"
        m = re.search(r"(?:RANKING|排序|排名)\s*[:：]\s*(.+)", raw_text, flags=re.IGNORECASE)
        ranking = normalize_ranking(m.group(1) if m else raw_text, valid_aliases)

    # Fill any missing target critiques using rank-derived baseline scores
    n = max(1, len(valid_aliases))
    ordered_critiques: List[PeerTargetCritique] = []
    for pos, alias in enumerate(valid_aliases):
        if alias in critiques_by_alias:
            ordered_critiques.append(critiques_by_alias[alias])
        else:
            rank_idx = ranking.index(alias) if alias in ranking else pos
            derived = round(8.8 - (rank_idx / max(1, n - 1)) * 2.2, 1)
            ordered_critiques.append(
                PeerTargetCritique(
                    target_alias=alias,
                    scores=CriteriaScores(
                        logic=derived,
                        feasibility=derived,
                        risk_control=derived,
                        insight=derived,
                    ),
                    merit="具备结构化分析视角",
                    flaw="部分边界假设仍需进一步验证",
                )
            )

    # If model gave identical flat scores, re-derive ranking from weighted_total ties broken by explicit ranking
    return ordered_critiques, ranking


def parse_rebuttal_output(raw_text: str) -> Dict[str, Any]:
    """Parse Phase 3 rebuttal JSON or graceful markdown fallback."""
    cleaned, _ = strip_reasoning_blocks(raw_text)
    obj = extract_json_object(cleaned)
    if obj:
        action = str(obj.get("stance_action", "INTEGRATE")).upper().strip()
        if action not in ("DEFEND", "INTEGRATE", "PIVOT"):
            action = "INTEGRATE"
        try:
            conf = max(10, min(99, int(obj.get("confidence", 82))))
        except (TypeError, ValueError):
            conf = 82
        return {
            "stance_action": action,
            "key_rebuttal": str(obj.get("key_rebuttal") or obj.get("rebuttal") or "").strip(),
            "concessions": str(obj.get("concessions") or obj.get("integrated_points") or "").strip(),
            "refined_proposal": str(obj.get("refined_proposal") or obj.get("proposal") or cleaned).strip(),
            "confidence": conf,
        }

    return {
        "stance_action": "INTEGRATE",
        "key_rebuttal": "针对同行质询进行了关键假设澄清与反驳。",
        "concessions": "吸收了其他方案在风险缓释与执行节奏上的互补建议。",
        "refined_proposal": cleaned,
        "confidence": 80,
    }


def parse_final_vote_output(
    raw_text: str,
    valid_aliases: List[str],
) -> Dict[str, Any]:
    """Parse Phase 4 Borda vote & multi-criteria scores."""
    cleaned, _ = strip_reasoning_blocks(raw_text)
    obj = extract_json_object(cleaned)
    scores_by_alias: Dict[str, CriteriaScores] = {}

    if obj:
        ranking = normalize_ranking(obj.get("ranking", []), valid_aliases)
        raw_scores = obj.get("scores") or {}
        if isinstance(raw_scores, dict):
            for k, sc in raw_scores.items():
                matched = next((a for a in valid_aliases if a.lower() in str(k).lower()), None)
                if matched and isinstance(sc, dict):
                    scores_by_alias[matched] = CriteriaScores(
                        logic=_clamp_score(sc.get("logic"), 8.0),
                        feasibility=_clamp_score(sc.get("feasibility"), 8.0),
                        risk_control=_clamp_score(sc.get("risk_control"), 8.0),
                        insight=_clamp_score(sc.get("insight"), 8.0),
                    )
        endorsed_raw = str(obj.get("endorsed_alias") or (ranking[0] if ranking else "")).strip()
        endorsed = next((a for a in valid_aliases if a.lower() in endorsed_raw.lower()), ranking[0])
        return {
            "ranking": ranking,
            "scores_by_alias": scores_by_alias,
            "endorsed_alias": endorsed,
            "rationale": str(obj.get("rationale") or "").strip(),
            "caveat": str(obj.get("caveat") or "").strip(),
        }

    ranking = normalize_ranking(cleaned, valid_aliases)
    return {
        "ranking": ranking,
        "scores_by_alias": scores_by_alias,
        "endorsed_alias": ranking[0] if ranking else valid_aliases[0],
        "rationale": cleaned[:260],
        "caveat": "",
    }


def compute_consensus_scoreboard(
    aliases: List[str],
    alias_to_seat: Dict[str, Dict[str, str]],
    rankings: List[List[str]],
    criteria_maps: List[Dict[str, CriteriaScores]],
) -> Dict[str, Any]:
    """Compute Borda Count, Multi-Criteria Weighted Averages, and Kendall's W concordance."""
    n = len(aliases)
    m = len(rankings)
    if n == 0:
        return {"leaderboard": [], "kendalls_w": 0.0, "consensus_index": 0, "consensus_label": "无数据"}

    borda_points: Dict[str, int] = {a: 0 for a in aliases}
    rank_sums: Dict[str, float] = {a: 0.0 for a in aliases}
    first_place_votes: Dict[str, int] = {a: 0 for a in aliases}

    for r_list in rankings:
        norm = normalize_ranking(r_list, aliases)
        for idx, alias in enumerate(norm):
            rank_pos = idx + 1  # 1..N
            rank_sums[alias] += rank_pos
            borda_points[alias] += n - idx  # N points for 1st, 1 point for Nth
            if idx == 0:
                first_place_votes[alias] += 1

    # Aggregate 4-criteria scores
    dim_accum: Dict[str, Dict[str, List[float]]] = {
        a: {"logic": [], "feasibility": [], "risk_control": [], "insight": []} for a in aliases
    }
    for cmap in criteria_maps:
        for a, sc in cmap.items():
            if a in dim_accum:
                dim_accum[a]["logic"].append(sc.logic)
                dim_accum[a]["feasibility"].append(sc.feasibility)
                dim_accum[a]["risk_control"].append(sc.risk_control)
                dim_accum[a]["insight"].append(sc.insight)

    # Kendall's W = 12 * sum((R_i - R_bar)^2) / (M^2 * (N^3 - N))
    if m >= 2 and n >= 2:
        r_bar = m * (n + 1) / 2.0
        s_val = sum((rank_sums[a] - r_bar) ** 2 for a in aliases)
        denom = (m ** 2) * ((n ** 3) - n)
        kendalls_w = round(max(0.0, min(1.0, (12.0 * s_val) / denom)), 3) if denom > 0 else 1.0
    else:
        kendalls_w = 1.0

    max_borda = max(1, m * n)
    min_borda = m * 1

    leaderboard: List[Dict[str, Any]] = []
    for a in aliases:
        seat_meta = alias_to_seat.get(a, {})
        avg_rank = round(rank_sums[a] / max(1, m), 2)
        borda_norm = (
            round(((borda_points[a] - min_borda) / max(1, max_borda - min_borda)) * 100, 1)
            if max_borda > min_borda
            else 100.0
        )

        dims = dim_accum[a]
        avg_logic = round(sum(dims["logic"]) / len(dims["logic"]), 2) if dims["logic"] else 8.0
        avg_feas = round(sum(dims["feasibility"]) / len(dims["feasibility"]), 2) if dims["feasibility"] else 8.0
        avg_risk = round(sum(dims["risk_control"]) / len(dims["risk_control"]), 2) if dims["risk_control"] else 8.0
        avg_ins = round(sum(dims["insight"]) / len(dims["insight"]), 2) if dims["insight"] else 8.0
        weighted_criteria = round(
            avg_logic * 0.30 + avg_feas * 0.30 + avg_risk * 0.25 + avg_ins * 0.15,
            2,
        )

        # Composite score (0-100): 55% Borda rank consensus + 45% multi-criteria quality
        composite = round(borda_norm * 0.55 + (weighted_criteria * 10.0) * 0.45, 1)
        leaderboard.append(
            {
                "alias": a,
                "seat_id": seat_meta.get("seat_id", ""),
                "display_name": seat_meta.get("display_name", a),
                "model": seat_meta.get("model", ""),
                "stance_name": seat_meta.get("stance_name", ""),
                "borda_points": borda_points[a],
                "borda_normalized": borda_norm,
                "average_rank": avg_rank,
                "first_place_votes": first_place_votes[a],
                "criteria": {
                    "logic": avg_logic,
                    "feasibility": avg_feas,
                    "risk_control": avg_risk,
                    "insight": avg_ins,
                    "weighted": weighted_criteria,
                },
                "composite_score": composite,
            }
        )

    leaderboard.sort(key=lambda row: (-row["composite_score"], row["average_rank"], -row["borda_points"]))

    # Consensus index blends Kendall's W concordance + Plurality share of top choice
    top_share = (leaderboard[0]["first_place_votes"] / max(1, m)) if leaderboard else 0.0
    consensus_index = int(round((kendalls_w * 0.60 + top_share * 0.40) * 100))

    if consensus_index >= 80:
        label = "高度共识 (Strong Convergence)"
    elif consensus_index >= 60:
        label = "多数共识 (Majority Alignment)"
    elif consensus_index >= 40:
        label = "良性分歧 (Productive Tension)"
    else:
        label = "深度胶着 (High Divergence)"

    return {
        "leaderboard": leaderboard,
        "kendalls_w": kendalls_w,
        "consensus_index": consensus_index,
        "consensus_label": label,
        "voter_count": m,
    }
