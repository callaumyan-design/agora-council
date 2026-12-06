"""Domain-aware sandbox simulation engine for zero-key out-of-the-box deliberation demos."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Tuple


def _extract_topic_and_options(question: str, context: str) -> Tuple[str, str, str, str]:
    """Extract core subject, Option A, Option B, and domain category from any Chinese/English prompt."""
    clean_q = question.strip().splitlines()[0].strip("？?。!！")
    domain = "strategic"
    combined = f"{question} {context}".lower()
    if any(k in combined for k in ("架构", "数据库", "微服务", "单体", "rust", "go", "postgres", "技术", "重构", "云", "模型", "saas", "api", "部署")):
        domain = "tech"
    elif any(k in combined for k in ("offer", "跳槽", "创业", "大厂", "职业", "合伙", "转行", "读博", "定居")):
        domain = "career"
    elif any(k in combined for k in ("投资", "并购", "融资", "预算", "定价", "出海", "商业", "扩张", "现金流", "to b", "tob", "plg")):
        domain = "business"

    # Detect explicit A vs B patterns: "还是", "vs", "或者"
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

    return clean_q, "激进突破路径（高投入重构/主动进攻）", "渐进演进路径（分阶段验证/稳健防守）", domain


def generate_demo_proposal(
    question: str,
    context: str,
    seat: Dict[str, Any],
    seat_idx: int,
) -> str:
    """Generate a tailored, stance-authentic Phase 1 independent proposal."""
    topic, opt_a, opt_b, domain = _extract_topic_and_options(question, context)
    stance_id = seat.get("stance_id", "first_principles")
    ctx_note = f"\n- **已知边界纳入考量**：`{context.strip()[:120]}`" if context.strip() else ""

    domain_metrics = {
        "tech": ("系统可演进性、MTTR 故障恢复与研发吞吐率", "技术债复利与迁移停机窗口", "灰度双写与流量切分"),
        "business": ("LTV/CAC 单位经济模型、回本周期与毛利结构", "现金流消耗率（Burn Rate）与大客户定制泥潭", "最小付费闭环验证（ Paid PoC ）"),
        "career": ("能力复利斜率、人脉杠杆与下行期权保护", "沉没成本锁定与平台光环幻觉", "低成本副业/顾问式前置验证"),
        "strategic": ("核心杠杆率、不可逆成本与长期生态位", "资源分散与组织执行熵增", "两阶段里程碑门禁（Stage-Gate）"),
    }[domain]

    if stance_id in ("first_principles", "blue_proponent"):
        return (
            f"### 核心主张：以「底层变量解耦」重构选择框架，有条件主推【{opt_a} + 模块化护栏】\n\n"
            f"从第一性原理审视「**{topic}**」，表面上是在 **{opt_a}** 与 **{opt_b}** 之间做非黑即白的二选一，"
            f"但决定成败的第一性变量其实是 **{domain_metrics[0]}**。{ctx_note}\n\n"
            f"#### 1. 结构性推演\n"
            f"- **为什么单纯守旧不可取**：若仅停留在纯防守姿态，隐性机会成本将在 6–12 个月内呈指数级放大；核心瓶颈并不会因为拖延而自动消失。\n"
            f"- **关键破局点**：将【{opt_a}】中不可逆的重资产投入剥离，保留其高杠杆内核，用标准化接口隔离局部复杂度。\n\n"
            f"#### 2. 建议执行结构\n"
            f"1. **第一阶段（第 1–4 周）**：划定核心主航道，仅在最高收益密度的 20% 场景切入【{opt_a}】。\n"
            f"2. **第二阶段（第 5–12 周）**：建立量化北极星指标，通过 {domain_metrics[2]} 验证真实边际收益，达标后再全面替代旧路径。\n\n"
            f"#### 3. 预期赔率判断\n"
            f"上线收益上限高（期望回报比约 `2.8x`），但必须设置硬性止损熔断线以防范早期预估乐观偏差。"
        )

    if stance_id in ("devils_advocate", "red_prosecutor"):
        return (
            f"### 核心主张：红队事前验尸（Pre-mortem）警示——警惕【{opt_a}】的乐观幻觉，倾向以【{opt_b}】筑底\n\n"
            f"假设我们在 12 个月后回头看，发现针对「**{topic}**」的决策彻底失败，最可能的死因绝不是方向不够宏大，"
            f"而是低估了 **{domain_metrics[1]}**。{ctx_note}\n\n"
            f"#### 1. 三大隐含假设刺破\n"
            f"- **致命假设一（资源无限幻觉）**：主流方案往往默认团队带宽充裕且外部环境配合，一旦遭遇真实摩擦，双线作战会迅速拖垮核心执行力。\n"
            f"- **致命假设二（幸存者偏差）**：外部标杆案例成功选择【{opt_a}】往往具备先发资本或垄断流量红利，盲目照搬极易落入高成本陷阱。\n"
            f"- **致命假设三（不可逆切换代价）**：一旦跨过单向门，回滚成本将高达初始投入的 `3–5 倍`。\n\n"
            f"#### 2. 红队替代方案\n"
            f"- 现阶段应以 **【{opt_b}】作为安全基本盘**，先砍掉非核心伪需求，把存量效率榨干至 85% 以上。\n"
            f"- 仅允许动用不超过 **15% 的机动资源** 对【{opt_a}】做沙盒极限测试，未拿到硬数据前严禁全盘押注。"
        )

    if stance_id in ("pragmatic_operator", "user_humanist"):
        return (
            f"### 核心主张：拒绝一步到位的理想主义，采用「{opt_b}稳盘 → {opt_a}增量切入」的双轨制务实路径\n\n"
            f"围绕「**{topic}**」，从一线组织落地与激励相容视角来看，最危险的不是选错方向，而是**方案超出当前团队的执行承接极限**。{ctx_note}\n\n"
            f"#### 1. 落地约束与摩擦审计\n"
            f"- **短期确定性**：【{opt_b}】路径清晰、团队认知对齐成本最低，能在 30 天内持续产出正反馈，稳住基本盘与士气。\n"
            f"- **中长期天花板**：但若永远停留在【{opt_b}】，半年后会遭遇明显的边际收益递减，因此必须预留向【{opt_a}】平滑跃迁的跳板。\n\n"
            f"#### 2. 可落地的三步闭环（MVP）\n"
            f"1. **前 30 天（止血与聚焦）**：依托【{opt_b}】确立基准现金流/稳定性，明确唯一负责人（DRI）。\n"
            f"2. **第 31–60 天（单点验证）**：选取单一高价值切口试水【{opt_a}】，通过 {domain_metrics[2]} 获取真实反馈而非PPT推演。\n"
            f"3. **第 61–90 天（门禁拍板）**：若核心转化/效率指标提升超 `25%` 则全面切换，否则果断回收资源。"
        )

    # quant_risk / long_term_strategist / fallback
    return (
        f"### 核心主张：非对称赔率组合（杠铃策略）——80% 仓位锁死确定性，20% 高赔率期权押注终局\n\n"
        f"从期望值（EV）与二阶博弈视角分析「**{topic}**」，我们需要区分**单向门（不可逆）**与**双向门（可回滚）**决策。{ctx_note}\n\n"
        f"#### 1. 期望矩阵测算\n"
        f"| 维度 | 全力押注【{opt_a}】 | 保守固守【{opt_b}】 | 杠铃期权组合（推荐） |\n"
        f"| :--- | :---: | :---: | :---: |\n"
        f"| 成功上限（Upside） | 极高 (`9.0/10`) | 中等 (`5.5/10`) | 高 (`8.5/10`) |\n"
        f"| 尾部破产/失控风险 | 高 (`42%`) | 低 (`12%`) | 极低 (`<10%`) |\n"
        f"| 决策可逆性 | 单向门（难回退） | 双向门 | 双向门（带看涨期权） |\n\n"
        f"#### 2. 终局推演与二阶效应\n"
        f"- 未来 18–36 个月的终局竞争必然收敛于【{opt_a}】所代表的高壁垒形态，但过早全仓投入容易倒在黎明前的流动性/复杂度低谷。\n"
        f"- **最优解结构**：用【{opt_b}】锁定确定性下限（保生存），同步将核心增量架构/商业实验锚定在【{opt_a}】（博上限），以明确的数据触发器替代主观争论。"
    )


def generate_demo_peer_review(
    reviewer_seat: Dict[str, Any],
    reviewer_alias: str,
    all_aliases: List[str],
    seed_key: str,
) -> str:
    """Generate realistic anonymized Phase 2 JSON peer critique & ranking."""
    h = int(hashlib.sha256(f"{seed_key}:{reviewer_seat['seat_id']}".encode()).hexdigest()[:8], 16)
    # Build varied but realistic consensus tendency (usually favoring pragmatic/barbell synthesis)
    other_aliases = [a for a in all_aliases if a != reviewer_alias]
    ordered = list(other_aliases)
    if h % 3 == 1 and len(ordered) >= 2:
        ordered[0], ordered[1] = ordered[1], ordered[0]
    # Reviewers do not shamelessly rank themselves 1st every time
    insert_pos = min(len(ordered), 1 if (h % 2 == 0) else 0)
    ranking = ordered[:insert_pos] + [reviewer_alias] + ordered[insert_pos:]

    critique_Pool = [
        ("底层变量拆解极为犀利，抓住了长期上限与核心杠杆。", "对早期执行摩擦与资源带宽消耗的估算偏乐观，缺少极端承压下的降级预案。"),
        ("风险边界意识极强，事前验尸精准刺破了幸存者偏差。", "防御姿态略显保守，若长期停留在安全区可能错失关键战略窗口期。"),
        ("分阶段里程碑与最小闭环（MVP）设计具备极强的即刻可执行性。", "双轨并行期间可能出现团队注意力撕裂，需补充更硬性的资源隔离规则。"),
        ("单向门/双向门区分与杠铃赔率测算框架严谨，兼顾了下限安全与上限期权。", "定量门禁指标的采集口径需要进一步具象化，避免执行层各自解读。"),
    ]

    evaluations = []
    n = len(ranking)
    for idx, alias in enumerate(all_aliases):
        rank_pos = ranking.index(alias)
        base = round(9.0 - (rank_pos / max(1, n - 1)) * 1.6, 1)
        merit, flaw = critique_Pool[(idx + h) % len(critique_Pool)]
        evaluations.append(
            {
                "alias": alias,
                "scores": {
                    "logic": round(min(9.6, base + 0.2), 1),
                    "feasibility": round(max(6.2, base - (0.3 if idx == 0 else -0.2)), 1),
                    "risk_control": round(min(9.5, base + (0.3 if idx % 2 == 1 else -0.2)), 1),
                    "insight": round(min(9.6, base + (0.4 if idx == 0 else 0.0)), 1),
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

    if round_num == 1:
        if stance_id in ("devils_advocate", "red_prosecutor"):
            action = "DEFEND"
            rebuttal = (
                f"反驳激进派关于『窗口期踏空』的焦虑：在多数失败案例中，死于过早重仓【{opt_a}】导致的失血远多于死于慢半拍。"
                f"但我认可同行指出的长期天花板问题，同意不能永久固守【{opt_b}】。"
            )
            concessions = f"吸收杠铃策略的期权思想：同意设立独立小规模特遣单元先行验证【{opt_a}】，但预算硬顶不得突破 20%。"
            conf = 84
        elif stance_id in ("first_principles", "blue_proponent"):
            action = "INTEGRATE"
            rebuttal = (
                f"回应针对『执行带宽乐观』的质询：我主张切入【{opt_a}】并非全盘推翻存量，而是仅重构核心瓶颈链路。"
            )
            concessions = (
                f"完全采纳红队与实操席位提出的『单向门熔断机制』：在全面推进【{opt_a}】前，增设为期 4 周的最小闭环验证门禁，未达标自动退回【{opt_b}】。"
            )
            conf = 87
        else:
            action = "INTEGRATE"
            rebuttal = "回应『双轨制可能分散精力』的质疑：只要明确主副航道物理隔离（80% 存量稳盘团队与 20% 创新突击组分离考核），即可消除摇摆。"
            concessions = "融合量化席位的赔率阈值与第一性原理席位的模块化接口设计，将阶段跃迁条件锁定为可度量的客观指标。"
            conf = 89
    else:
        action = "INTEGRATE"
        rebuttal = (
            f"经过前序交锋，各方核心分歧已从『选 {opt_a} 还是选 {opt_b}』收敛至『如何设定从 {opt_b} 跃迁至 {opt_a} 的量化触发阈值』。"
        )
        concessions = (
            "四席已达成高度结构共识：拒绝裸奔式激进切换，也拒绝被动守旧，统一收敛至『80/20 物理隔离杠铃架构 + 阶段门禁自动触发 + 事前熔断红线』。"
        )
        conf = 92

    refined = (
        f"**【方案 {alias} · 第 {round_num} 轮演进升级版】针对「{topic}」的融合协议：**\n\n"
        f"1. **底线隔离（80% 资源）**：短期依托【{opt_b}】确保核心现金流/系统稳定性零抖动，严禁核心主干团队分心双线作战。\n"
        f"2. **高赔率突击（20% 封顶资源）**：组建独立小闭环单元攻坚【{opt_a}】最高价值切口，采用可逆双向门设计。\n"
        f"3. **硬性升舱门禁（Stage-Gate）**：设定 45 天验证期——唯有验证指标优于基线 `≥25%` 且尾部风险可控时，才启动主航道切换；若跌破安全红线则无条件熔断回退。"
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
    ranking = list(preferred_order)
    # Slight realistic variation on 2nd/3rd place while converging strongly on top synthesis
    if h % 4 == 3 and len(ranking) >= 3:
        ranking[1], ranking[2] = ranking[2], ranking[1]

    scores = {}
    for idx, alias in enumerate(ranking):
        s_base = round(9.3 - idx * 0.45, 1)
        scores[alias] = {
            "logic": round(min(9.7, s_base + 0.2), 1),
            "feasibility": round(min(9.6, s_base + 0.1), 1),
            "risk_control": round(min(9.6, s_base), 1),
            "insight": round(min(9.5, s_base - 0.1), 1),
        }

    payload = {
        "ranking": ranking,
        "scores": scores,
        "endorsed_alias": ranking[0],
        "rationale": f"方案 {ranking[0]} 最完整地融合了底层杠杆突破、分阶段验证闭环与尾部风险硬熔断，风险调整后期望收益最高。",
        "caveat": "执行中须严防『80/20 双轨』演变为职责不清的五五开内耗，必须指定单一直接负责人（DRI）。",
    }
    return "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```"


def generate_demo_synthesis(
    question: str,
    context: str,
    scoreboard: Dict[str, Any],
) -> str:
    """Generate Phase 5 Chief Arbiter Executive Decision Dossier."""
    topic, opt_a, opt_b, _ = _extract_topic_and_options(question, context)
    leader = (scoreboard.get("leaderboard") or [{}])[0]
    win_alias = leader.get("alias", "Alpha")
    win_name = leader.get("display_name", "首席胜出方案")
    c_idx = scoreboard.get("consensus_index", 86)
    kw = scoreboard.get("kendalls_w", 0.82)

    return (
        f"### 一、核心裁决结论（Executive Verdict）\n\n"
        f"经过多席位独立盲评立论、匿名交叉质询与多轮对抗演进，枢机院以 **{c_idx}% 共识度（Kendall's W = `{kw}`）** 裁定：\n\n"
        f"> **拒绝在「裸奔激进切换【{opt_a}】」与「被动固守【{opt_b}】」之间做粗暴的静态二选一。共同最优解是采用『80/20 物理隔离杠铃策略 + 45 天硬性门禁跃迁协议』（以胜出的方案 {win_alias} / {win_name} 演进版为蓝本，并嵌入红队熔断条款）。**\n\n"
        f"---\n\n"
        f"### 二、共同最优解完整架构（Optimal Consensus Solution）\n\n"
        f"1. **基本盘护城河（80% 资源锁定【{opt_b}】）**：\n"
        f"   - 在未来 1–2 个周期内，以【{opt_b}】保障确定性的现金流/系统鲁棒性与团队运转节奏，将一切不可逆的『单向门风险』挡在主干之外。\n"
        f"2. **高赔率看涨期权（20% 封顶资源攻坚【{opt_a}】）**：\n"
        f"   - 抽调精干力量组建独立闭环小组（独立指标、免受存量包袱干扰），仅针对【{opt_a}】中收益密度最高的单一核心场景构建最小验证原型（MVP）。\n"
        f"3. **客观跃迁门禁（Stage-Gate 替代主观争论）**：\n"
        f"   - 以第 **45 天** 为硬性复盘节点：唯有当【{opt_a}】试点在真实环境中跑通且核心效率/回报率超越基线 **`≥ 25%`** 时，才批准追加预算进行主航道切换；否则立即止损并复用沉淀模块。\n\n"
        f"---\n\n"
        f"### 三、思想碰撞如何修正了单一 AI 盲区？\n\n"
        f"| 争论焦点 | 初始单视角偏差 | 交叉质询与交锋后的升级共识 |\n"
        f"| :--- | :--- | :--- |\n"
        f"| **时机与节奏** | 激进席位倾向一步到位切入【{opt_a}】，低估迁移摩擦 | 引入 **双向门灰度验证**，把全盘豪赌拆解为低成本期权试错 |\n"
        f"| **机会成本** | 红队席位早期过度聚焦下行风险，倾向长期固守【{opt_b}】 | 承认中长期天花板约束，同意开辟 **20% 预算上限的特遣试验田** |\n"
        f"| **组织执行** | 双轨并行极易引发团队注意力撕裂与考核混乱 | 增补 **物理职责隔离 + 单一直接负责人（DRI）** 刚性纪律 |\n\n"
        f"---\n\n"
        f"### 四、风险矩阵与红队熔断预案（Pre-Mortem Safeguards）\n\n"
        f"- **风险 1：试点范围蔓延（Scope Creep）吞噬主业带宽**\n"
        f"  - *缓释与熔断*：严格执行 20% 预算/人力硬顶；若主干基本盘关键指标下滑超过 `5%`，无条件暂停试点先行回防。\n"
        f"- **风险 2：验证数据失真或报喜不报忧**\n"
        f"  - *缓释与熔断*：由持怀疑立场的审计角色预先定义验收指标口径，拒绝用虚荣指标替代真实留存/吞吐/回款数据。\n\n"
        f"---\n\n"
        f"### 五、少数派保留意见与结论反转条件（When Optimal Flips）\n\n"
        f"在以下两类极端边界出现时，本裁决结论应当立即反转：\n"
        f"1. **立即全仓转向【{opt_a}】的触发条件**：外部监管/底层技术范式突变导致【{opt_b}】在 6 个月内确定性失效，且团队已储备至少 12 个月安全缓冲冗余。\n"
        f"2. **彻底冻结【{opt_a}】100% 收缩至【{opt_b}】的触发条件**：核心生存周期（Runway / 容错窗口）不足 3 个月，此时任何试错分流均为致命负期望行为。\n\n"
        f"---\n\n"
        f"### 六、即刻行动路线图（Next Actions）\n\n"
        f"- **第 1–7 天（边界冻结与指标对齐）**：书面签发【{opt_b}】稳定目标与【{opt_a}】20% 试点边界，任命试点唯一负责人，敲定第 45 天门禁的 3 个硬性数字指标。\n"
        f"- **第 8–35 天（小闭环极限压测）**：在真实但隔离的局部场景运行【{opt_a}】最小闭环，每周同步阻塞点与边际成本数据。\n"
        f"- **第 36–45 天（门禁终审拍板）**：依据实测数据对照预设阈值，执行『扩容升舱』或『止损归档』，彻底终结反复拉锯。"
    )
