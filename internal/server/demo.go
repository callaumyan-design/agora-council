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
	abSplitRe     = regexp.MustCompile(`(.+?)(?:还是|或者|\s+vs\.?\s+|\s+VS\s+)(.+)`)
	clauseSplitRe = regexp.MustCompile(`[，,：:；;]`)
	optAPrefixRe  = regexp.MustCompile(`^(是否应该|是否应|是否|应该优先|应优先|应该|应|优先|选择|采用|继续|整体|是)`)
	optBPrefixRe  = regexp.MustCompile(`^(应该|应|优先|选择|采用|整体|继续)`)
	optBSuffixRe  = regexp.MustCompile(`(呢|吗|更优|更好|合适|该如何抉择).*$`)
)

func ExtractTopicAndOptions(question, contextStr string) (topic, optA, optB, domain string) {
	firstLine := strings.Split(strings.TrimSpace(question), "\n")[0]
	cleanQ := strings.TrimRight(firstLine, "？?。!！ ")

	domain = "general"
	combined := strings.ToLower(question + " " + contextStr)
	switch {
	case containsAny(combined, "架构", "数据库", "微服务", "单体", "rust", "go", "postgres", "技术", "重构", "云", "模型", "saas", "api", "部署", "代码"):
		domain = "tech"
	case containsAny(combined, "offer", "跳槽", "职业", "转行", "读博", "博士", "硕士", "毕业", "工作", "留学", "考研", "定居", "买房", "生活"):
		domain = "career"
	case containsAny(combined, "投资", "并购", "融资", "预算", "定价", "出海", "商业", "扩张", "现金流", "to b", "tob", "plg", "创业"):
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
	return cleanQ, "更主动的方案", "更稳妥的方案", domain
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
		ctxNote = fmt.Sprintf("\n- **结合你给出的背景**：`%s`", string(r))
	}

	metrics := map[string][3]string{
		"tech":     {"长期维护成本、系统稳定性和团队上手难度", "迁移风险和中途返工成本", "小范围灰度验证"},
		"business": {"投入产出比、回款速度和客户留存", "现金流压力和精力分散", "小规模付费试点"},
		"career":   {"核心能力积累、经济压力和未来选择面", "时间沉没成本和信息差风险", "先做低成本的实地调研和试水"},
		"general":  {"核心目标匹配度、实际成本和容错空间", "前期乐观误判和隐性代价", "分阶段验证再拍板"},
	}[domain]

	switch seat.StanceID {
	case "first_principles", "blue_proponent":
		return fmt.Sprintf(
			"### 核心判断：不要停留在表面二选一，有条件优先考虑【%s】\n\n"+
				"回到「**%s**」这个问题的本质，真正决定结果好坏的，是 **%s**。%s\n\n"+
				"#### 1. 关键分析\n"+
				"- **为什么不能只图眼下省心**：如果只选【%s】而忽略长期瓶颈，半年到一年后往往还是得回头面对同样的问题。\n"+
				"- **关键前提**：选择【%s】前，先把最核心的门槛和必备条件拆出来核实清楚，不要靠直觉硬上。\n\n"+
				"#### 2. 建议做法\n"+
				"1. **第一步（1–2 周内）**：围绕【%s】列出最硬的 3 个现实门槛，逐项拿真实信息核验。\n"+
				"2. **第二步（1 个月内）**：通过%s确认真实反馈，达标再全力推进。",
			optA, topic, metrics[0], ctxNote, optB, optA, optA, metrics[2],
		)
	case "devils_advocate", "red_prosecutor":
		return fmt.Sprintf(
			"### 核心判断：警惕对【%s】的过度乐观，现阶段更建议先以【%s】托底\n\n"+
				"围绕「**%s**」，很多踩坑案例不是方向错了，而是低估了 **%s**。%s\n\n"+
				"#### 1. 最容易忽略的风险\n"+
				"- **精力与成本低估**：同时兼顾两边往往两边都做不深，真正遇到困难时容错空间很小。\n"+
				"- **反悔成本高**：如果【%s】需要长期锁定时间或资金，一旦中途发现不合适，回头代价很大。\n\n"+
				"#### 2. 更稳妥的替代思路\n"+
				"- 先以 **【%s】稳住基本盘**，确保最坏情况也能兜住底线。\n"+
				"- 在投入可控的前提下，先花少量时间精力对【%s】做真实试水，拿到硬证据再决定是否切换。",
			optA, optB, topic, metrics[1], ctxNote, optA, optB, optA,
		)
	case "pragmatic_operator", "user_humanist":
		return fmt.Sprintf(
			"### 核心判断：优先走「先用【%s】稳住，再低成本验证【%s】」的务实路线\n\n"+
				"看「**%s**」不能只看纸面最优，更要看现阶段的精力、心理承受力和现实门槛能不能接住。%s\n\n"+
				"#### 眼下可落地的三步\n"+
				"1. **先把底盘稳住**：围绕【%s】把近期最确定的收益或退路落袋，减少焦虑感。\n"+
				"2. **定一个小验证动作**：利用空余精力通过%s，亲自测试【%s】到底适不适合自己。\n"+
				"3. **设一个明确截止点**：到节点根据真实结果拍板，避免一直纠结内耗。",
			optB, optA, topic, ctxNote, optB, metrics[2], optA,
		)
	default:
		return fmt.Sprintf(
			"### 核心判断：分清可逆与不可逆，优先保底线、再留【%s】的后手\n\n"+
				"针对「**%s**」，算清时间账、经济账和退路，比赌单一结果更重要。%s\n\n"+
				"| 维度 | 直接选【%s】 | 直接选【%s】 | 先稳盘再验证（推荐） |\n"+
				"| :--- | :---: | :---: | :---: |\n"+
				"| 长期上限 | 较高 | 中等 | 较高 |\n"+
				"| 踩坑代价 | 较高 | 较低 | 较低 |\n\n"+
				"- **综合建议**：先用【%s】守住最坏情况下的底线，同时留出明确窗口去核实【%s】的真实机会。",
			optA, topic, ctxNote, optA, optB, optB, optA,
		)
	}
}

func GenerateDemoPeerReview(seat SeatConfig, reviewerAlias string, allAliases []string, seedKey string) string {
	sum := sha256.Sum256([]byte(seedKey + ":" + seat.SeatID))
	h := int(binary.BigEndian.Uint32(sum[:4]))

	hasSelf := false
	var others []string
	for _, a := range allAliases {
		if a == reviewerAlias {
			hasSelf = true
		} else {
			others = append(others, a)
		}
	}
	if h%3 == 1 && len(others) >= 2 {
		others[0], others[1] = others[1], others[0]
	}
	var ranking []string
	if hasSelf {
		insertPos := 0
		if h%2 == 0 && len(others) >= 1 {
			insertPos = 1
		}
		ranking = append(ranking, others[:insertPos]...)
		ranking = append(ranking, reviewerAlias)
		ranking = append(ranking, others[insertPos:]...)
	} else {
		ranking = append(ranking, others...)
	}

	pool := [][2]string{
		{"抓住了核心目标和长期利弊，方向判断很清楚。", "对前期执行难度和现实门槛估计偏乐观，缺少保底退路。"},
		{"风险意识很强，点出了最容易踩的隐性坑。", "整体偏保守，如果一直停留在安全区可能会错过合适窗口。"},
		{"步骤具体、节奏务实，眼下就能照着验证推进。", "两边兼顾时容易分散精力，需要定清主次和截止节点。"},
		{"兼顾了底线安全与长期机会，权衡比较平衡。", "还缺少具体的判断标准，容易在犹豫中拖延拍板。"},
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
		base := 8.8 - (float64(rankPos)/float64(maxInt(1, n-1)))*1.5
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
	rebuttal := fmt.Sprintf("回应『同时兼顾容易分散精力』的批评：并不是五五开摇摆，而是以【%s】为主线，只用有限时间核实【%s】的关键前提。", optB, optA)
	concessions := "采纳其他视角的提醒：必须提前定好明确的判断标准和截止时间，到期不达标就果断止步。"
	conf := 86

	if roundNum == 1 && (seat.StanceID == "devils_advocate" || seat.StanceID == "red_prosecutor") {
		action = "DEFEND"
		rebuttal = fmt.Sprintf("坚持风险提醒：在关键前提未核实前直接全押【%s】，反悔成本太高；但同意不能无限期停留在【%s】。", optA, optB)
		concessions = fmt.Sprintf("同意给【%s】留出一个有明确上限的验证窗口，只要拿到真实反馈就支持推进。", optA)
		conf = 84
	} else if roundNum >= 2 {
		conf = 90
	}

	refined := fmt.Sprintf(
		"**【方案 %s · 修正版】关于「%s」的建议：**\n\n"+
			"1. **明确主线**：现阶段先把【%s】作为主要抓手，确保最坏情况也有稳妥退路。\n"+
			"2. **限时验证**：设定 1–2 个月的核验窗口，重点验证【%s】最关键的现实门槛与真实意愿。\n"+
			"3. **按证据拍板**：到期只看实际拿到的反馈和条件——达标就果断转向，不达标就踏实走主线，不再内耗。",
		alias, topic, optB, optA,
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
		sb := round1(9.0 - float64(idx)*0.45)
		scores[a] = map[string]float64{
			"logic": round1(sb + 0.2), "feasibility": round1(sb + 0.1), "risk_control": sb, "insight": round1(sb - 0.1),
		}
	}
	b, _ := json.MarshalIndent(map[string]any{
		"ranking":        preferredOrder,
		"scores":         scores,
		"endorsed_alias": preferredOrder[0],
		"rationale":      fmt.Sprintf("方案 %s 兼顾了现实底线、长期空间和清晰的时间节点，最容易落地执行。", preferredOrder[0]),
		"caveat":         "执行时一定要定清主次和截止日期，避免长时间在两个方向间摇摆内耗。",
	}, "", "  ")
	return "```json\n" + string(b) + "\n```"
}

func GenerateDemoSynthesis(question, ctx string, sb Scoreboard) string {
	_, optA, optB, _ := ExtractTopicAndOptions(question, ctx)
	winAlias, winName := "Alpha", "胜出方案"
	if len(sb.Leaderboard) > 0 {
		winAlias = sb.Leaderboard[0].Alias
		winName = sb.Leaderboard[0].DisplayName
	}
	return fmt.Sprintf(
		"> *（当前为离线演示沙盒生成的模拟结论；连接真实模型后将由真实 AI 结合你的具体情况深度讨论。）*\n\n"+
			"### 一、直接结论\n\n"+
			"综合多方讨论（共识度 **%d%%**，参考方案 %s / %s）：建议**先以【%s】稳住眼下的基本盘，同时在明确时间期限内，针对【%s】做一次低成本的真实核验**，拿到硬反馈后再决定是否切换。\n\n"+
			"### 二、核心理由与权衡\n\n"+
			"- **先稳住底线**：直接押注【%s】在前提未充分核实时容错率较低；先做好【%s】的准备，能避免被动陷入进退两难。\n"+
			"- **保留上升空间**：彻底放弃【%s】可能留下遗憾，用有限精力做前置验证，既不耽误主线，也能看清真实门槛。\n\n"+
			"### 三、几位 AI 的主要分歧与互相纠偏\n\n"+
			"- **看重长期机会的一方**担心只选【%s】会受限于天花板，提醒不要因为怕麻烦直接关掉【%s】的大门。\n"+
			"- **看重风险和现实条件的一方**指出【%s】隐性成本和失败代价更高，最终双方收敛到「明确主次 + 设定截止节点按证据拍板」。\n\n"+
			"### 四、最大风险与结论反转条件\n\n"+
			"- **最大风险**：两边都想抓却没有时间边界，最后两头落空。\n"+
			"- **什么时候直接选【%s】**：当你已经拿到了明确的硬条件支持、资源充足且亲自验证过自己确实想走这条路。\n"+
			"- **什么时候果断只选【%s】**：如果现实时间或经济缓冲非常紧张，应立刻停止分心，全力稳住主线。\n\n"+
			"### 五、接下来可以立刻做的事\n\n"+
			"1. 写下【%s】最核心的 3 个现实门槛，本周内找真实信息或过来人逐项核实。\n"+
			"2. 同时按【%s】的标准推进核心准备，不把所有希望押在单一假设上。\n"+
			"3. 给自己定一个明确的截止日期，届时只凭真实结果拍板。",
		sb.ConsensusIndex, winAlias, winName, optB, optA,
		optA, optB, optA,
		optB, optA, optA,
		optA, optB,
		optA, optB,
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
