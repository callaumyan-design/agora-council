"""Domain-aware sandbox simulation engine for zero-key out-of-the-box deliberation demos."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Tuple


def _extract_topic_and_options(question: str, context: str) -> Tuple[str, str, str, str]:
    """Extract core subject, Option A, Option B, and domain category from any Chinese/English prompt."""
    clean_q = question.strip().splitlines()[0].strip("？?。!！")
    domain = "general"
    combined = f"{question} {context}".lower()
    if any(k in combined for k in ("架构", "数据库", "微服务", "单体", "rust", "go", "postgres", "技术", "重构", "云", "模型", "saas", "api", "部署", "代码")):
        domain = "tech"
    elif any(k in combined for k in ("offer", "跳槽", "职业", "转行", "读博", "博士", "硕士", "毕业", "工作", "留学", "考研", "定居", "买房", "生活")):
        domain = "career"
    elif any(k in combined for k in ("投资", "并购", "融资", "预算", "定价", "出海", "商业", "扩张", "现金流", "to b", "tob", "plg", "创业")):
        domain = "business"

    m = re.search(r"(.+?)(?:还是|或者|\s+vs\.?\s+|\s+VS\s+)(.+)", clean_q)
    if m:
        left_trimmed = m.group(1).rstrip(" ，,：:；;")
        left_clause = re.split(r"[，,：:；;]", left_trimmed)[-1].strip()
        right_clause = re.split(r"[，,；;]", m.group(2).lstrip(" ，,"))[0].strip()
        opt_a = re.sub(r"^(是否应该|是否应|是否|应该优先|应优先|应该|应|优先|选择|采用|继续|整体|是)", "", left_clause).strip()
        opt_b = re.sub(r"^(应该|应|优先|选择|采用|整体|继续)", "", right_clause)
        opt_b = re.sub(r"(呢|吗|更优|更好|合适|该如何抉择).*$", "", opt_b).strip()
        if 2 <= len(opt_a) <= 36 and 2 <= len(opt_b) <= 36:
            return clean_q, opt_a, opt_b, domain

    return clean_q, "更主动的方案", "更稳妥的方案", domain


def generate_demo_proposal(
    question: str,
    context: str,
    seat: Dict[str, Any],
    seat_idx: int,
) -> str:
    """Generate a tailored, stance-authentic Phase 1 independent proposal for offline demo mode."""
    topic, opt_a, opt_b, domain = _extract_topic_and_options(question, context)
    stance_id = seat.get("stance_id", "first_principles")
    ctx_note = f"\n- **结合你给出的背景**：`{context.strip()[:120]}`" if context.strip() else ""

    domain_metrics = {
        "tech": ("长期维护成本、系统稳定性和团队上手难度", "迁移风险和中途返工成本", "小范围灰度验证"),
        "business": ("投入产出比、回款速度和客户留存", "现金流压力和精力分散", "小规模付费试点"),
        "career": ("核心能力积累、经济压力和未来选择面", "时间沉没成本和信息差风险", "先做低成本的实地调研和试水"),
        "general": ("核心目标匹配度、实际成本和容错空间", "前期乐观误判和隐性代价", "分阶段验证再拍板"),
    }[domain]

    if stance_id in ("first_principles", "blue_proponent"):
        return (
            f"### 核心判断：不要停留在表面二选一，有条件优先考虑【{opt_a}】\n\n"
            f"回到「**{topic}**」这个问题的本质，真正决定结果好坏的，是 **{domain_metrics[0]}**。{ctx_note}\n\n"
            f"#### 1. 关键分析\n"
            f"- **为什么不能只图眼下省心**：如果只选【{opt_b}】而忽略长期瓶颈，半年到一年后往往还是得回头面对同样的问题。\n"
            f"- **关键前提**：选择【{opt_a}】前，先把最核心的门槛和必备条件拆出来核实清楚，不要靠直觉硬上。\n\n"
            f"#### 2. 建议做法\n"
            f"1. **第一步（1–2 周内）**：围绕【{opt_a}】列出最硬的 3 个现实门槛，逐项拿真实信息核验。\n"
            f"2. **第二步（1 个月内）**：通过{domain_metrics[2]}确认真实反馈，达标再全力推进。"
        )

    if stance_id in ("devils_advocate", "red_prosecutor"):
        return (
            f"### 核心判断：警惕对【{opt_a}】的过度乐观，现阶段更建议先以【{opt_b}】托底\n\n"
            f"围绕「**{topic}**」，很多踩坑案例不是方向错了，而是低估了 **{domain_metrics[1]}**。{ctx_note}\n\n"
            f"#### 1. 最容易忽略的风险\n"
            f"- **精力与成本低估**：同时兼顾两边往往两边都做不深，真正遇到困难时容错空间很小。\n"
            f"- **反悔成本高**：如果【{opt_a}】需要长期锁定时间或资金，一旦中途发现不合适，回头代价很大。\n\n"
            f"#### 2. 更稳妥的替代思路\n"
            f"- 先以 **【{opt_b}】稳住基本盘**，确保最坏情况也能兜住底线。\n"
            f"- 在投入可控的前提下，先花少量时间精力对【{opt_a}】做真实试水，拿到硬证据再决定是否切换。"
        )

    if stance_id in ("pragmatic_operator", "user_humanist"):
        return (
            f"### 核心判断：优先走「先用【{opt_b}】稳住，再低成本验证【{opt_a}】」的务实路线\n\n"
            f"看「**{topic}**」不能只看纸面最优，更要看现阶段的精力、心理承受力和现实门槛能不能接住。{ctx_note}\n\n"
            f"#### 眼下可落地的三步\n"
            f"1. **先把底盘稳住**：围绕【{opt_b}】把近期最确定的收益或退路落袋，减少焦虑感。\n"
            f"2. **定一个小验证动作**：利用空余精力通过{domain_metrics[2]}，亲自测试【{opt_a}】到底适不适合自己。\n"
            f"3. **设一个明确截止点**：到节点根据真实结果拍板，避免一直纠结内耗。"
        )

    return (
        f"### 核心判断：分清可逆与不可逆，优先保底线、再留【{opt_a}】的后手\n\n"
        f"针对「**{topic}**」，算清时间账、经济账和退路，比赌单一结果更重要。{ctx_note}\n\n"
        f"| 维度 | 直接选【{opt_a}】 | 直接选【{opt_b}】 | 先稳盘再验证（推荐） |\n"
        f"| :--- | :---: | :---: | :---: |\n"
        f"| 长期上限 | 较高 | 中等 | 较高 |\n"
        f"| 踩坑代价 | 较高 | 较低 | 较低 |\n\n"
        f"- **综合建议**：先用【{opt_b}】守住最坏情况下的底线，同时留出明确窗口去核实【{opt_a}】的真实机会。"
    )


def generate_demo_peer_review(
    reviewer_seat: Dict[str, Any],
    reviewer_alias: str,
    all_aliases: List[str],
    seed_key: str,
) -> str:
    """Generate realistic anonymized Phase 2 JSON peer critique & ranking."""
    h = int(hashlib.sha256(f"{seed_key}:{reviewer_seat['seat_id']}".encode()).hexdigest()[:8], 16)
    other_aliases = [a for a in all_aliases if a != reviewer_alias]
    ordered = list(other_aliases)
    if h % 3 == 1 and len(ordered) >= 2:
        ordered[0], ordered[1] = ordered[1], ordered[0]
    if reviewer_alias in all_aliases:
        insert_pos = min(len(ordered), 1 if (h % 2 == 0) else 0)
        ranking = ordered[:insert_pos] + [reviewer_alias] + ordered[insert_pos:]
    else:
        ranking = ordered

    critique_pool = [
        ("抓住了核心目标和长期利弊，方向判断很清楚。", "对前期执行难度和现实门槛估计偏乐观，缺少保底退路。"),
        ("风险意识很强，点出了最容易踩的隐性坑。", "整体偏保守，如果一直停留在安全区可能会错过合适窗口。"),
        ("步骤具体、节奏务实，眼下就能照着验证推进。", "两边兼顾时容易分散精力，需要定清主次和截止节点。"),
        ("兼顾了底线安全与长期机会，权衡比较平衡。", "还缺少具体的判断标准，容易在犹豫中拖延拍板。"),
    ]

    evaluations = []
    n = len(ranking)
    for idx, alias in enumerate(all_aliases):
        rank_pos = ranking.index(alias)
        base = round(8.8 - (rank_pos / max(1, n - 1)) * 1.5, 1)
        merit, flaw = critique_pool[(idx + h) % len(critique_pool)]
        evaluations.append(
            {
                "alias": alias,
                "scores": {
                    "logic": round(min(9.5, base + 0.2), 1),
                    "feasibility": round(max(6.2, base - (0.3 if idx == 0 else -0.2)), 1),
                    "risk_control": round(min(9.5, base + (0.3 if idx % 2 == 1 else -0.2)), 1),
                    "insight": round(min(9.5, base + (0.3 if idx == 0 else 0.0)), 1),
                },
                "merit": merit,
                "flaw": flaw,
            }
        )

    return "```json\n" + json.dumps({"evaluations": evaluations, "ranking": ranking}, ensure_ascii=False, indent=2) + "\n```"


def generate_demo_rebuttal(
    question: str,
    context: str,
    seat: Dict[str, Any],
    alias: str,
    round_num: int,
) -> str:
    """Generate Phase 3 adversarial rebuttal & refined proposal JSON."""
    topic, opt_a, opt_b, _ = _extract_topic_and_options(question, context)
    stance_id = seat.get("stance_id", "first_principles")

    if round_num == 1 and stance_id in ("devils_advocate", "red_prosecutor"):
        action = "DEFEND"
        rebuttal = f"坚持风险提醒：在关键前提未核实前直接全押【{opt_a}】，反悔成本太高；但同意不能无限期停留在【{opt_b}】。"
        concessions = f"同意给【{opt_a}】留出一个有明确上限的验证窗口，只要拿到真实反馈就支持推进。"
        conf = 84
    else:
        action = "INTEGRATE"
        rebuttal = f"回应『同时兼顾容易分散精力』的批评：并不是五五开摇摆，而是以【{opt_b}】为主线，只用有限时间核实【{opt_a}】的关键前提。"
        concessions = "采纳其他视角的提醒：必须提前定好明确的判断标准和截止时间，到期不达标就果断止步。"
        conf = 86 if round_num == 1 else 90

    refined = (
        f"**【方案 {alias} · 修正版】关于「{topic}」的建议：**\n\n"
        f"1. **明确主线**：现阶段先把【{opt_b}】作为主要抓手，确保最坏情况也有稳妥退路。\n"
        f"2. **限时验证**：设定 1–2 个月的核验窗口，重点验证【{opt_a}】最关键的现实门槛与真实意愿。\n"
        f"3. **按证据拍板**：到期只看实际拿到的反馈和条件——达标就果断转向，不达标就踏实走主线，不再内耗。"
    )

    payload = {
        "stance_action": action,
        "key_rebuttal": rebuttal,
        "concessions": concessions,
        "refined_proposal": refined,
        "confidence": conf,
    }
    return "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```"


def generate_demo_final_vote(
    voter_seat: Dict[str, Any],
    all_aliases: List[str],
    preferred_order: List[str],
    seed_key: str,
) -> str:
    """Generate Phase 4 post-debate Borda vote showing higher post-rebuttal convergence."""
    h = int(hashlib.sha256(f"vote:{seed_key}:{voter_seat['seat_id']}".encode()).hexdigest()[:8], 16)
    ranking = [a for a in preferred_order if a in all_aliases]
    for a in all_aliases:
        if a not in ranking:
            ranking.append(a)
    if h % 4 == 3 and len(ranking) >= 3:
        ranking[1], ranking[2] = ranking[2], ranking[1]

    scores = {}
    for idx, alias in enumerate(ranking):
        s_base = round(9.0 - idx * 0.45, 1)
        scores[alias] = {
            "logic": round(min(9.6, s_base + 0.2), 1),
            "feasibility": round(min(9.5, s_base + 0.1), 1),
            "risk_control": round(min(9.5, s_base), 1),
            "insight": round(min(9.4, s_base - 0.1), 1),
        }

    payload = {
        "ranking": ranking,
        "scores": scores,
        "endorsed_alias": ranking[0],
        "rationale": f"方案 {ranking[0]} 兼顾了现实底线、长期空间和清晰的时间节点，最容易落地执行。",
        "caveat": "执行时一定要定清主次和截止日期，避免长时间在两个方向间摇摆内耗。",
    }
    return "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```"


def generate_demo_synthesis(
    question: str,
    context: str,
    scoreboard: Dict[str, Any],
) -> str:
    """Generate Phase 5 plain-language demo decision synthesis."""
    _, opt_a, opt_b, _ = _extract_topic_and_options(question, context)
    leader = (scoreboard.get("leaderboard") or [{}])[0]
    win_alias = leader.get("alias", "Alpha")
    win_name = leader.get("display_name", "胜出方案")
    c_idx = scoreboard.get("consensus_index", 86)

    return (
        f"> *（当前为离线演示沙盒生成的模拟结论；连接真实模型后将由真实 AI 结合你的具体情况深度讨论。）*\n\n"
        f"### 一、直接结论\n\n"
        f"综合多方讨论（共识度 **{c_idx}%**，参考方案 {win_alias} / {win_name}）："
        f"建议**先以【{opt_b}】稳住眼下的基本盘，同时在明确时间期限内，针对【{opt_a}】做一次低成本的真实核验**，拿到硬反馈后再决定是否切换。\n\n"
        f"### 二、核心理由与权衡\n\n"
        f"- **先稳住底线**：直接押注【{opt_a}】在前提未充分核实时容错率较低；先做好【{opt_b}】的准备，能避免被动陷入进退两难。\n"
        f"- **保留上升空间**：彻底放弃【{opt_a}】可能留下遗憾，用有限精力做前置验证，既不耽误主线，也能看清真实门槛。\n\n"
        f"### 三、几位 AI 的主要分歧与互相纠偏\n\n"
        f"- **看重长期机会的一方**担心只选【{opt_b}】会受限于天花板，提醒不要因为怕麻烦直接关掉【{opt_a}】的大门。\n"
        f"- **看重风险和现实条件的一方**指出【{opt_a}】隐性成本和失败代价更高，最终双方收敛到「明确主次 + 设定截止节点按证据拍板」。\n\n"
        f"### 四、最大风险与结论反转条件\n\n"
        f"- **最大风险**：两边都想抓却没有时间边界，最后两头落空。\n"
        f"- **什么时候直接选【{opt_a}】**：当你已经拿到了明确的硬条件支持、资源充足且亲自验证过自己确实想走这条路。\n"
        f"- **什么时候果断只选【{opt_b}】**：如果现实时间或经济缓冲非常紧张，应立刻停止分心，全力稳住主线。\n\n"
        f"### 五、接下来可以立刻做的事\n\n"
        f"1. 写下【{opt_a}】最核心的 3 个现实门槛，本周内找真实信息或过来人逐项核实。\n"
        f"2. 同时按【{opt_b}】的标准推进核心准备，不把所有希望押在单一假设上。\n"
        f"3. 给自己定一个明确的截止日期，届时只凭真实结果拍板。"
    )
