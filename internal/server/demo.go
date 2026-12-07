package server

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"
)

var (
	abSplitRe      = regexp.MustCompile(`(.+?)(?:还是|或者|\s+vs\.?\s+|\s+VS\s+)(.+)`)
	clauseSplitRe  = regexp.MustCompile(`[，,：:；;]`)
	optAPrefixRe   = regexp.MustCompile(`^(是否应该|是否应|是否|应该优先|应优先|应该|应|优先|选择|采用|继续|整体|是)`)
	optBPrefixRe   = regexp.MustCompile(`^(应该|应|优先|选择|采用|整体|继续)`)
	optBSuffixRe   = regexp.MustCompile(`(呢|吗|更优|更好|合适|该如何抉择).*$`)
)

func ExtractTopicAndOptions(question, contextStr string) (topic, optA, optB, domain string) {
	firstLine := strings.Split(strings.TrimSpace(question), "\n")[0]
	cleanQ := strings.TrimRight(firstLine, "？?。!！ ")

	domain = "strategic"
	combined := strings.ToLower(question + " " + contextStr)
	switch {
	case containsAny(combined, "架构", "数据库", "微服务", "单体", "rust", "go", "postgres", "技术", "重构", "云", "模型", "saas", "api", "部署"):
		domain = "tech"
	case containsAny(combined, "offer", "跳槽", "创业", "大厂", "职业", "合伙", "转行", "读博", "定居"):
		domain = "career"
	case containsAny(combined, "投资", "并购", "融资", "预算", "定价", "出海", "商业", "扩张", "现金流", "to b", "tob", "plg"):
		domain = "business"
	}

	if m := abSplitRe.FindStringSubmatch(cleanQ); len(m) == 3 {
		leftTrim := strings.TrimRight(m[1], " ，,：:；;")
		leftParts := clauseSplitRe.Split(leftTrim, -1)
		leftClause := strings.TrimSpace(leftParts[len(leftParts)-1])

		rightParts := clauseSplitRe.Split(strings.TrimLeft(m[2], " ，,"), -1)
		rightClause := strings.TrimSpace(rightParts[0])

		a := strings.TrimSpace(optAPrefixRe.ReplaceAllString(leftClause, ""))
		b := optBPrefixRe.ReplaceAllString(rightClause, "")
		b = strings.TrimSpace(optBSuffixRe.ReplaceAllString(b, ""))

		if len([]rune(a)) >= 2 && len([]rune(a)) <= 36 && len([]rune(b)) >= 2 && len([]rune(b)) <= 36 {
			return cleanQ, a, b, domain
		}
	}
	return cleanQ, "激进突破路径（高投入重构/主动进攻）", "渐进演进路径（分阶段验证/稳健防守）", domain
}

func containsAny(haystack string, needles ...string) bool {
	for _, n := range needles {
		if strings.Contains(haystack, n) {
			return true
		}
	}
	return false
}

func GenerateDemoProposal(question, ctx string, seat SeatConfig) string {
	topic, optA, optB, domain := ExtractTopicAndOptions(question, ctx)
	ctxNote := ""
	if strings.TrimSpace(ctx) != "" {
		r := []rune(strings.TrimSpace(ctx))
		if len(r) > 120 {
			r = r[:120]
		}
		ctxNote = fmt.Sprintf("\n- **已知边界纳入考量**：`%s`", string(r))
	}

	metrics := map[string][3]string{
		"tech":      {"系统可演进性、MTTR 故障恢复与研发吞吐率", "技术债复利与迁移停机窗口", "灰度双写与流量切分"},
		"business":  {"LTV/CAC 单位经济模型、回本周期与毛利结构", "现金流消耗率（Burn Rate）与大客户定制泥潭", "最小付费闭环验证（Paid PoC）"},
		"career":    {"能力复利斜率、人脉杠杆与下行期权保护", "沉没成本锁定与平台光环幻觉", "低成本副业/顾问式前置验证"},
		"strategic": {"核心杠杆率、不可逆成本与长期生态位", "资源分散与组织执行熵增", "两阶段里程碑门禁（Stage-Gate）"},
	}[domain]

	switch seat.StanceID {
	case "first_principles", "blue_proponent":
		return fmt.Sprintf(
			"### 核心主张：以「底层变量解耦」重构选择框架，有条件主推【%s + 模块化护栏】\n\n"+
				"从第一性原理审视「**%s**」，表面上是在 **%s** 与 **%s** 之间做非黑即白的二选一，但决定成败的第一性变量其实是 **%s**。%s\n\n"+
				"#### 1. 结构性推演\n"+
				"- **为什么单纯守旧不可取**：若仅停留在纯防守姿态，隐性机会成本将在 6–12 个月内呈指数级放大。\n"+
				"- **关键破局点**：将【%s】中不可逆的重资产投入剥离，保留其高杠杆内核，用标准化接口隔离局部复杂度。\n\n"+
				"#### 2. 建议执行结构\n"+
				"1. **第一阶段（第 1–4 周）**：仅在最高收益密度的 20%% 场景切入【%s】。\n"+
				"2. **第二阶段（第 5–12 周）**：通过 %s 验证真实边际收益，达标后再全面替代旧路径。",
			optA, topic, optA, optB, metrics[0], ctxNote, optA, optA, metrics[2],
		)
	case "devils_advocate", "red_prosecutor":
		return fmt.Sprintf(
			"### 核心主张：红队事前验尸（Pre-mortem）警示——警惕【%s】的乐观幻觉，倾向以【%s】筑底\n\n"+
				"假设我们在 12 个月后回头看，发现针对「**%s**」的决策彻底失败，最可能的死因是低估了 **%s**。%s\n\n"+
				"#### 1. 隐含假设刺破\n"+
				"- **资源带宽幻觉**：一旦遭遇真实摩擦，双线重投入会迅速拖垮核心执行力。\n"+
				"- **不可逆切换代价**：一旦跨过单向门，回滚成本将高达初始投入的 `3–5 倍`。\n\n"+
				"#### 2. 红队替代方案\n"+
				"- 现阶段应以 **【%s】作为安全基本盘**，先将存量效率推至极限。\n"+
				"- 仅允许动用不超过 **15%%–20%% 的封顶机动资源** 对【%s】做沙盒压测，未拿到硬数据前严禁全盘押注。",
			optA, optB, topic, metrics[1], ctxNote, optB, optA,
		)
	case "pragmatic_operator", "user_humanist":
		return fmt.Sprintf(
			"### 核心主张：拒绝一步到位的理想主义，采用「%s稳盘 → %s增量切入」的双轨制务实路径\n\n"+
				"围绕「**%s**」，从一线组织落地与激励相容视角来看，最危险的是**方案超出当前团队的执行承接极限**。%s\n\n"+
				"#### 可落地的三步闭环（MVP）\n"+
				"1. **前 30 天（稳盘聚焦）**：依托【%s】确立基准稳定性/现金流，明确唯一直接负责人（DRI）。\n"+
				"2. **第 31–60 天（单点验证）**：选取单一高价值切口试水【%s】，通过 %s 获取真实反馈。\n"+
				"3. **第 61–90 天（门禁拍板）**：若核心指标提升超 `25%%` 则全面切换，否则果断回收资源。",
			optB, optA, topic, ctxNote, optB, optA, metrics[2],
		)
	default:
		return fmt.Sprintf(
			"### 核心主张：非对称赔率组合（杠铃策略）——80%% 仓位锁死确定性，20%% 高赔率期权押注终局\n\n"+
				"从期望值（EV）与二阶博弈视角分析「**%s**」，须严格区分**单向门（不可逆）**与**双向门（可回滚）**决策。%s\n\n"+
				"| 维度 | 全力押注【%s】 | 保守固守【%s】 | 杠铃期权组合（推荐） |\n"+
				"| :--- | :---: | :---: | :---: |\n"+
				"| 成功上限（Upside） | 极高 (`9.0/10`) | 中等 (`5.5/10`) | 高 (`8.5/10`) |\n"+
				"| 尾部失控风险 | 高 (`42%%`) | 低 (`12%%`) | 极低 (`<10%%`) |\n\n"+
				"- **最优解结构**：用【%s】锁定确定性生存下限，同步将增量实验锚定在【%s】博取长期上限。",
			topic, ctxNote, optA, optB, optB, optA,
		)
	}
}

func GenerateDemoPeerReview(seat SeatConfig, reviewerAlias string, allAliases []string, seedKey string) string {
	sum := sha256.Sum256([]byte(seedKey + ":" + seat.SeatID))
	h := int(binary.BigEndian.Uint32(sum[:4]))

	var others []string
	for _, a := range allAliases {
		if a != reviewerAlias {
			others = append(others, a)
		}
	}
	if h%3 == 1 && len(others) >= 2 {
		others[0], others[1] = others[1], others[0]
	}
	insertPos := 0
	if h%2 == 0 && len(others) >= 1 {
		insertPos = 1
	}
	ranking := append([]string{}, others[:insertPos]...)
	ranking = append(ranking, reviewerAlias)
	ranking = append(ranking, others[insertPos:]...)

	pool := [][2]string{
		{"底层变量拆解犀利，抓住了长期上限与核心杠杆。", "对早期执行摩擦估算偏乐观，缺少极端承压下的降级预案。"},
		{"风险边界意识极强，事前验尸精准刺破了幸存者偏差。", "防御姿态偏保守，若长期停留在安全区可能错失战略窗口。"},
		{"分阶段里程碑与最小闭环（MVP）设计具备极强的即刻可执行性。", "双轨并行期间可能出现团队注意力撕裂，需补充物理资源隔离规则。"},
		{"单向门/双向门区分与杠铃赔率框架严谨，兼顾下限安全与上限期权。", "定量门禁指标的采集口径需进一步具象化，避免执行层各自解读。"},
	}

	n := len(ranking)
	var evals []map[string]any
	for idx, alias := range allAliases {
		rankPos := 0
		for ri, ra := range ranking {
			if ra == alias {
				rankPos = ri
				break
			}
		}
		base := 9.0 - (float64(rankPos)/float64(maxInt(1, n-1)))*1.6
		pair := pool[(idx+h)%len(pool)]
		evals = append(evals, map[string]any{
			"alias": alias,
			"scores": map[string]float64{
				"logic":        round1(base + 0.2),
				"feasibility":  round1(base - 0.1),
				"risk_control": round1(base + 0.1),
				"insight":      round1(base),
			},
			"merit": pair[0],
			"flaw":  pair[1],
		})
	}
	b, _ := json.MarshalIndent(map[string]any{"evaluations": evals, "ranking": ranking}, "", "  ")
	return "```json\n" + string(b) + "\n```"
}

func GenerateDemoRebuttal(question, ctx string, seat SeatConfig, alias string, roundNum int) string {
	topic, optA, optB, _ := ExtractTopicAndOptions(question, ctx)
	action := "INTEGRATE"
	rebuttal := "回应『双轨制可能分散精力』的质疑：只要明确 80% 存量稳盘与 20% 创新突击组物理隔离考核，即可消除摇摆。"
	concessions := "融合量化赔率阈值与红队熔断红线，将阶段跃迁条件锁定为第 45 天硬指标门禁。"
	conf := 89

	if roundNum == 1 && (seat.StanceID == "devils_advocate" || seat.StanceID == "red_prosecutor") {
		action = "DEFEND"
		rebuttal = fmt.Sprintf("反驳激进派关于『踏空焦虑』的假设：过早重仓【%s】导致的失血远多于慢半拍；但同意不能永久固守【%s】。", optA, optB)
		concessions = fmt.Sprintf("同意设立独立小规模特遣单元验证【%s】，但预算硬顶不得突破 20%%。", optA)
		conf = 85
	} else if roundNum >= 2 {
		conf = 93
	}

	refined := fmt.Sprintf(
		"**【方案 %s · 第 %d 轮演进升级版】针对「%s」的融合协议：**\n\n"+
			"1. **底线隔离（80%% 资源）**：依托【%s】确保基本盘零抖动，严禁核心主干团队分心双线作战。\n"+
			"2. **高赔率突击（20%% 封顶资源）**：独立小闭环攻坚【%s】最高价值切口，采用可逆双向门设计。\n"+
			"3. **硬性升舱门禁（Stage-Gate）**：设定 45 天验证期——指标优于基线 `≥25%%` 方可切换主航道，跌破红线立即熔断回退。",
		alias, roundNum, topic, optB, optA,
	)

	b, _ := json.MarshalIndent(map[string]any{
		"stance_action":    action,
		"key_rebuttal":     rebuttal,
		"concessions":      concessions,
		"refined_proposal": refined,
		"confidence":       conf,
	}, "", "  ")
	return "```json\n" + string(b) + "\n```"
}

func GenerateDemoFinalVote(preferredOrder []string) string {
	scores := map[string]any{}
	for idx, a := range preferredOrder {
		sb := round1(9.3 - float64(idx)*0.45)
		scores[a] = map[string]float64{
			"logic": round1(sb + 0.2), "feasibility": round1(sb + 0.1), "risk_control": sb, "insight": round1(sb - 0.1),
		}
	}
	b, _ := json.MarshalIndent(map[string]any{
		"ranking":        preferredOrder,
		"scores":         scores,
		"endorsed_alias": preferredOrder[0],
		"rationale":      fmt.Sprintf("方案 %s 最完整地融合了底层杠杆突破、分阶段验证闭环与尾部风险硬熔断，风险调整后期望收益最高。", preferredOrder[0]),
		"caveat":         "执行中须严防『80/20 双轨』演变为职责不清的五五开内耗，必须指定单一直接负责人（DRI）。",
	}, "", "  ")
	return "```json\n" + string(b) + "\n```"
}

func GenerateDemoSynthesis(question, ctx string, sb Scoreboard) string {
	_, optA, optB, _ := ExtractTopicAndOptions(question, ctx)
	winAlias, winName := "Alpha", "首席胜出方案"
	if len(sb.Leaderboard) > 0 {
		winAlias = sb.Leaderboard[0].Alias
		winName = sb.Leaderboard[0].DisplayName
	}
	return fmt.Sprintf(
		"### 一、核心裁决结论（Executive Verdict）\n\n"+
			"经过多席位独立盲评立论、匿名交叉质询与多轮对抗演进，枢机院以 **%d%% 共识度（Kendall's W = `%.3f`）** 裁定：\n\n"+
			"> **拒绝在「裸奔激进切换【%s】」与「被动固守【%s】」之间做静态二选一。共同最优解是采用『80/20 物理隔离杠铃策略 + 45 天硬性门禁跃迁协议』（以胜出的方案 %s / %s 演进版为蓝本，并嵌入红队熔断条款）。**\n\n"+
			"---\n\n"+
			"### 二、共同最优解完整架构\n\n"+
			"1. **基本盘护城河（80%% 资源锁定【%s】）**：保障确定性现金流/系统鲁棒性，将不可逆的『单向门风险』挡在主干之外。\n"+
			"2. **高赔率看涨期权（20%% 封顶资源攻坚【%s】）**：独立闭环小组针对收益密度最高的单一核心场景构建 MVP。\n"+
			"3. **第 45 天客观跃迁门禁**：试点核心回报率超越基线 **`≥ 25%%`** 方可扩容升舱，否则立即止损归档。\n\n"+
			"---\n\n"+
			"### 三、思想碰撞如何修正了单一 AI 盲区？\n\n"+
			"| 争论焦点 | 初始单视角偏差 | 交叉质询与交锋后的升级共识 |\n"+
			"| :--- | :--- | :--- |\n"+
			"| **时机与节奏** | 激进席位倾向一步到位切入【%s】 | 引入 **双向门灰度验证**，拆解为低成本期权试错 |\n"+
			"| **机会成本** | 红队席位早期倾向长期固守【%s】 | 承认中长期天花板，开辟 **20%% 封顶特遣试验田** |\n"+
			"| **组织执行** | 双轨并行易引发团队注意力撕裂 | 增补 **物理职责隔离 + 单一直接负责人（DRI）** 刚性纪律 |\n\n"+
			"---\n\n"+
			"### 四、风险矩阵与红队熔断预案\n\n"+
			"- **试点范围蔓延吞噬主业带宽**：严格执行 20%% 资源硬顶；主干关键指标下滑超 `5%%` 无条件熔断回防。\n"+
			"- **验证指标口径失真**：由红队审计视角预先书面锁定验收指标，拒绝虚荣数据。\n\n"+
			"---\n\n"+
			"### 五、少数派保留意见与结论反转条件\n\n"+
			"1. **立即全仓转向【%s】**：外部范式突变导致【%s】在 6 个月内确定性失效，且具备 ≥12 个月安全缓冲储备。\n"+
			"2. **100%% 收缩回防【%s】**：核心容错生存周期（Runway）不足 3 个月。\n\n"+
			"---\n\n"+
			"### 六、即刻行动路线图\n\n"+
			"- **第 1–7 天**：书面冻结【%s】基本盘目标与【%s】20%% 试点边界，任命试点唯一 DRI 并敲定 3 项硬指标。\n"+
			"- **第 8–35 天**：在隔离局部场景运行【%s】最小闭环，按周审计边际成本。\n"+
			"- **第 36–45 天**：对照预设阈值执行终审拍板（扩容升舱或止损归档）。",
		sb.ConsensusIndex, sb.KendallsW, optA, optB, winAlias, winName,
		optB, optA, optA, optB, optA, optB, optB, optB, optA, optA,
	)
}

func round1(f float64) float64 {
	if f > 9.8 {
		f = 9.8
	}
	if f < 5.0 {
		f = 5.0
	}
	return float64(int(f*10+0.5)) / 10.0
}
