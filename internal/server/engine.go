package server

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"sort"
	"strings"
	"sync"
	"time"
)

var coreAutoStances = []string{
	"first_principles",
	"devils_advocate",
	"pragmatic_operator",
	"long_term_strategist",
	"quant_risk",
	"user_humanist",
}

func domainStanceOrder(question, ctxText string) ([]string, string) {
	blob := strings.ToLower(question + " " + ctxText)
	score := func(kws ...string) int {
		n := 0
		for _, kw := range kws {
			if strings.Contains(blob, kw) {
				n++
			}
		}
		return n
	}
	tech := score("架构", "数据库", "微服务", "性能", "系统", "技术", "代码", "部署", "ai", "模型", "开源", "rust", "go", "postgres", "tidb", "api")
	biz := score("战略", "商业", "saas", "客户", "增长", "市场", "定价", "融资", "营收", "plg", "私有化", "商业化", "竞争")
	fin := score("预算", "投资", "现金流", "成本", "赔率", "风险", "回报", "估值", "资本", "算力")
	people := score("产品", "用户", "offer", "职业", "团队", "组织", "体验", "创业", "家庭", "合伙")

	best := "biz"
	bestVal := biz
	if tech > bestVal {
		best = "tech"
		bestVal = tech
	}
	if fin > bestVal {
		best = "fin"
		bestVal = fin
	}
	if people > bestVal {
		best = "people"
		bestVal = people
	}

	switch best {
	case "tech":
		return []string{"first_principles", "pragmatic_operator", "devils_advocate", "quant_risk", "long_term_strategist", "user_humanist"}, "技术与架构议题"
	case "fin":
		return []string{"quant_risk", "devils_advocate", "first_principles", "long_term_strategist", "pragmatic_operator", "user_humanist"}, "预算与风险赔率议题"
	case "people":
		return []string{"user_humanist", "first_principles", "devils_advocate", "pragmatic_operator", "long_term_strategist", "quant_risk"}, "产品、组织与个人抉择议题"
	default:
		return []string{"long_term_strategist", "devils_advocate", "pragmatic_operator", "quant_risk", "user_humanist", "first_principles"}, "商业战略与路径抉择议题"
	}
}

func modelPreferredStances(s SeatConfig) []string {
	m := strings.ToLower(s.Model + " " + s.Provider + " " + s.DisplayName)
	switch {
	case strings.Contains(m, "deepseek-reasoner") || strings.Contains(m, "deepseek-r1") || strings.Contains(m, "o1") || strings.Contains(m, "o3"):
		return []string{"quant_risk", "first_principles"}
	case strings.Contains(m, "claude") || strings.Contains(m, "anthropic"):
		return []string{"devils_advocate", "user_humanist"}
	case strings.Contains(m, "gemini") || strings.Contains(m, "antigravity"):
		return []string{"long_term_strategist", "first_principles"}
	case strings.Contains(m, "codex") || strings.Contains(m, "chatgpt") || strings.Contains(m, "openai") || strings.Contains(m, "gpt"):
		return []string{"first_principles", "pragmatic_operator"}
	case strings.Contains(m, "qwen") || strings.Contains(m, "kimi") || strings.Contains(m, "glm") || strings.Contains(m, "ollama"):
		return []string{"pragmatic_operator", "quant_risk"}
	default:
		return nil
	}
}

// AutoAssignSeatRoles assigns distinct, complementary, domain-aware roles to seats when auto-assignment is requested.
func AutoAssignSeatRoles(
	ctx context.Context,
	seats []SeatConfig,
	question, ctxText, mode string,
	endpoints map[string]ResolvedEndpoint,
	bridge *BridgeHub,
	forceAll bool,
) ([]SeatConfig, bool) {
	if mode == "red_blue" {
		rbOrder := []string{"blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"}
		for i := range seats {
			rk := rbOrder[i%len(rbOrder)]
			st := CognitiveStances[rk]
			seats[i].StanceID = rk
			seats[i].StanceName = st.Name
			seats[i].StancePrompt = st.Prompt
			seats[i].RoleReason = "红蓝军对抗协议自动分派：" + st.Short
		}
		return seats, true
	}

	needAssign := forceAll
	for _, s := range seats {
		if s.StanceID == "" || s.StanceID == "auto" {
			needAssign = true
			break
		}
	}
	if !needAssign {
		return seats, false
	}

	domainOrder, domainLabel := domainStanceOrder(question, ctxText)
	used := map[string]bool{}
	if !forceAll {
		for _, s := range seats {
			if s.StanceID != "" && s.StanceID != "auto" {
				used[s.StanceID] = true
			}
		}
	}

	pickNext := func(prefs []string) string {
		for _, p := range prefs {
			if !used[p] {
				used[p] = true
				return p
			}
		}
		for _, d := range domainOrder {
			if !used[d] {
				used[d] = true
				return d
			}
		}
		for _, c := range coreAutoStances {
			if !used[c] {
				used[c] = true
				return c
			}
		}
		return domainOrder[0]
	}

	for i := range seats {
		if !forceAll && seats[i].StanceID != "" && seats[i].StanceID != "auto" {
			continue
		}
		picked := pickNext(modelPreferredStances(seats[i]))
		st := CognitiveStances[picked]
		seats[i].StanceID = picked
		seats[i].StanceName = st.Name
		seats[i].StancePrompt = st.Prompt
		seats[i].RoleReason = fmt.Sprintf("针对%s自动匹配：%s", domainLabel, st.Short)
	}

	// Optional fast live LLM coordinator upgrade (never blocks on manual_relay, strict 15s timeout)
	var coordEP *ResolvedEndpoint
	for _, s := range seats {
		ep, ok := endpoints[s.SeatID]
		if ok && ep.Provider != "demo" && ep.Provider != "manual_relay" {
			cp := ep
			coordEP = &cp
			break
		}
	}
	if coordEP != nil {
		cctx, cancel := context.WithTimeout(ctx, 15*time.Second)
		defer cancel()

		var seatDesc []string
		for _, s := range seats {
			seatDesc = append(seatDesc, fmt.Sprintf("- %s: %s (%s)", s.SeatID, s.DisplayName, s.Model))
		}
		sysP := "你是多模型决策议事厅的职责协调官。请根据用户的具体议题，为每位参会 AI 分配互不重叠、互补的核心思辨职责。必须仅输出严格 JSON 对象，不要附加解释。"
		usrP := fmt.Sprintf(
			"【用户议题】%s\n【背景约束】%s\n【参会席位】\n%s\n\n可选 stance_id 仅限：%s\n请输出 JSON，格式如下：\n{\"seat_1\":{\"stance_id\":\"first_principles\",\"role_title\":\"4-10字针对本议题的职责名\",\"focus\":\"一句话具体负责什么\"}}",
			question, ctxText, strings.Join(seatDesc, "\n"), strings.Join(coreAutoStances, ", "),
		)
		res := CallLiveModel(cctx, *coordEP, sysP, usrP, 0.2, 450, nil, bridge)
		if res.Error == "" && strings.TrimSpace(res.Content) != "" {
			if parsed := parseRoleAssignmentJSON(res.Content); len(parsed) > 0 {
				usedLive := map[string]bool{}
				for i := range seats {
					entry, ok := parsed[seats[i].SeatID]
					if !ok {
						continue
					}
					stID := strings.TrimSpace(entry.StanceID)
					stMeta, valid := CognitiveStances[stID]
					if !valid || usedLive[stID] {
						continue
					}
					usedLive[stID] = true
					seats[i].StanceID = stID
					title := strings.TrimSpace(entry.RoleTitle)
					if title != "" && len([]rune(title)) <= 18 {
						seats[i].StanceName = title
					} else {
						seats[i].StanceName = stMeta.Name
					}
					focus := strings.TrimSpace(entry.Focus)
					if focus != "" {
						seats[i].RoleReason = focus
						seats[i].StancePrompt = fmt.Sprintf("【本议题专属职责】%s\n%s", focus, stMeta.Prompt)
					} else {
						seats[i].StancePrompt = stMeta.Prompt
					}
				}
			}
		}
	}

	return seats, true
}

type roleAssignEntry struct {
	StanceID  string `json:"stance_id"`
	RoleTitle string `json:"role_title"`
	Focus     string `json:"focus"`
}

func parseRoleAssignmentJSON(raw string) map[string]roleAssignEntry {
	cleaned, _ := StripReasoningBlocks(raw)
	if cleaned == "" {
		cleaned = raw
	}
	start := strings.Index(cleaned, "{")
	end := strings.LastIndex(cleaned, "}")
	if start == -1 || end <= start {
		return nil
	}
	var out map[string]roleAssignEntry
	if err := json.Unmarshal([]byte(cleaned[start:end+1]), &out); err != nil {
		return nil
	}
	return out
}

func prepareSeats(req DeliberationRequest, snap StoredSettings) []SeatConfig {
	var seats []SeatConfig
	if len(req.Seats) >= 2 {
		seats = make([]SeatConfig, len(req.Seats))
		copy(seats, req.Seats)
	} else if len(snap.DefaultSeats) >= 2 {
		seats = make([]SeatConfig, len(snap.DefaultSeats))
		copy(seats, snap.DefaultSeats)
	} else {
		seats = DefaultSeats()
	}

	for i := range seats {
		if seats[i].SeatID == "" {
			seats[i].SeatID = fmt.Sprintf("seat_%d", i+1)
		}
		if st, ok := CognitiveStances[seats[i].StanceID]; ok {
			if seats[i].StanceName == "" {
				seats[i].StanceName = st.Name
			}
			if seats[i].StancePrompt == "" {
				seats[i].StancePrompt = st.Prompt
			}
		}
		if seats[i].Temperature <= 0 {
			seats[i].Temperature = 0.6
		}
	}

	if req.Mode == "red_blue" {
		rbOrder := []string{"blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"}
		for i := range seats {
			rk := rbOrder[i%len(rbOrder)]
			seats[i].StanceID = rk
			seats[i].StanceName = CognitiveStances[rk].Name
			seats[i].StancePrompt = CognitiveStances[rk].Prompt
		}
	}
	return seats
}

func simulateStreaming(txt string, onChunk func(string)) {
	if onChunk == nil {
		return
	}
	runes := []rune(txt)
	step := 26
	for i := 0; i < len(runes); i += step {
		end := i + step
		if end > len(runes) {
			end = len(runes)
		}
		onChunk(string(runes[i:end]))
		time.Sleep(10 * time.Millisecond)
	}
}

func executeTurn(
	ctx context.Context,
	ep ResolvedEndpoint,
	seatID, seatName, phaseLabel, sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	demoFn func() string,
	emit func(map[string]any),
	onChunk func(string),
	staggerIdx int,
	bridge *BridgeHub,
	relay *ManualRelayBroker,
	annotateFallback bool,
) LLMResult {
	if ep.Provider == "demo" {
		t0 := time.Now()
		demoTxt := demoFn()
		time.Sleep(time.Duration(70*staggerIdx) * time.Millisecond)
		simulateStreaming(demoTxt, onChunk)
		return LLMResult{
			Content:   demoTxt,
			LatencyMs: int(time.Since(t0).Milliseconds()),
			Tokens:    maxInt(1, len(demoTxt)/3),
		}
	}

	if ep.Provider == "manual_relay" {
		t0 := time.Now()
		if relay == nil {
			dt := demoFn()
			return LLMResult{Content: dt, Tokens: len(dt) / 3}
		}
		combined := usrPrompt
		if sysPrompt != "" {
			combined = "【系统角色与规则】\n" + sysPrompt + "\n\n" + usrPrompt
		}
		rid, meta := relay.Create(phaseLabel, seatID, seatName, firstNonEmpty(ep.Model, seatName), combined)
		emit(map[string]any{"type": "manual_relay_needed", "relay": meta})
		pasted, useFallback := relay.Wait(ctx, rid)
		emit(map[string]any{"type": "manual_relay_done", "relay_id": rid})

		finalTxt := pasted
		if useFallback || strings.TrimSpace(finalTxt) == "" {
			finalTxt = demoFn()
		}
		simulateStreaming(finalTxt, onChunk)
		return LLMResult{
			Content:   finalTxt,
			LatencyMs: int(time.Since(t0).Milliseconds()),
			Tokens:    maxInt(1, len(finalTxt)/3),
		}
	}

	res := CallLiveModel(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, onChunk, bridge)
	if res.Error != "" || strings.TrimSpace(res.Content) == "" {
		fb := demoFn()
		if annotateFallback {
			fb = fmt.Sprintf("> *(注：`%s` 调用返回异常 `%s`，已启用本地应急推演兜底)*\n\n%s", ep.Provider, res.Error, fb)
		}
		if onChunk != nil {
			onChunk(fb)
		}
		res.Content = fb
	}
	return res
}

func RunDeliberation(
	ctx context.Context,
	req DeliberationRequest,
	storage *Storage,
	priorSession map[string]any,
	bridge *BridgeHub,
	relay *ManualRelayBroker,
	emit func(map[string]any),
) string {
	tStart := time.Now()
	if req.Mode == "" {
		req.Mode = "deep_debate"
	}
	if req.RebuttalRounds < 1 || req.RebuttalRounds > 3 {
		req.RebuttalRounds = 2
	}

	snap := storage.EffectiveSettingsSnapshot()
	seats := prepareSeats(req, snap)

	endpoints := map[string]ResolvedEndpoint{}
	anyLive := false
	for i := range seats {
		ep := ResolveEffectiveEndpoint(seats[i].Provider, seats[i].Model, snap, i, bridge)
		endpoints[seats[i].SeatID] = ep
		seats[i].EffectiveProvider = ep.Provider
		seats[i].EffectiveModel = ep.Model
		seats[i].RoutedNote = ep.RoutedNote
		if ep.Provider != "demo" {
			anyLive = true
		}
	}

	effCtx := strings.TrimSpace(req.Context)
	if priorSession != nil {
		prevSyn := ""
		if syn, ok := priorSession["synthesis"].(map[string]any); ok {
			prevSyn = asString(syn["content"])
		}
		if r := []rune(prevSyn); len(r) > 1500 {
			prevSyn = string(r[:1500])
		}
		lineage := fmt.Sprintf("【前序决策背景】原命题：%s\n前序最优裁决摘要：\n%s\n\n【本轮新增约束】：%s",
			asString(priorSession["question"]), prevSyn, req.Question)
		effCtx = strings.TrimSpace(lineage + "\n" + effCtx)
	}

	seats, rolesAutoAssigned := AutoAssignSeatRoles(ctx, seats, req.Question, effCtx, req.Mode, endpoints, bridge, req.AutoAssignRoles)

	sess := storage.CreateSession(req.Question, effCtx, req.Mode, anyLive, seats, req.ParentSessionID)
	sessionID := asString(sess["session_id"])

	var seatIDs []string
	for _, s := range seats {
		seatIDs = append(seatIDs, s.SeatID)
	}
	seatToAlias := AssignBlindAliases(seatIDs, sessionID)
	aliasToSeat := map[string]SeatConfig{}
	var orderedAliases []string
	for i := range seats {
		a := seatToAlias[seats[i].SeatID]
		seats[i].Alias = a
		aliasToSeat[a] = seats[i]
		orderedAliases = append(orderedAliases, a)
	}
	sort.Strings(orderedAliases)
	sess["aliases"] = seatToAlias
	sess["seats"] = seats

	phases := []string{"propose", "critique", "rebuttal", "vote", "synthesize"}
	rebRounds := req.RebuttalRounds
	if req.Mode == "fast_council" {
		phases = []string{"propose", "critique", "synthesize"}
		rebRounds = 0
	}

	var emitMu sync.Mutex
	safeEmit := func(ev map[string]any) {
		emitMu.Lock()
		defer emitMu.Unlock()
		emit(ev)
	}

	safeEmit(map[string]any{
		"type": "session_init", "session_id": sessionID, "live_mode": anyLive,
		"mode": req.Mode, "rebuttal_rounds": rebRounds, "phases": phases, "seats": seats,
		"roles_auto_assigned": rolesAutoAssigned,
	})
	if rolesAutoAssigned {
		safeEmit(map[string]any{
			"type":  "roles_assigned",
			"seats": seats,
		})
	}

	totalTokens := 0
	totalCalls := 0
	var convergenceCurve []map[string]any

	// PHASE 1: INDEPENDENT PROPOSALS
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "propose",
		"title":    "阶段一 · 独立盲评立论",
		"subtitle": "各席位模型在互不可见的隔离状态下并行推导初始方案，杜绝锚定偏见。",
	})

	proposalsMap := map[string]map[string]any{}
	var p1Mu sync.Mutex
	var wg1 sync.WaitGroup
	for i, seat := range seats {
		wg1.Add(1)
		go func(idx int, st SeatConfig) {
			defer wg1.Done()
			sysP := fmt.Sprintf("你是枢机多模型决策议事厅的席位成员。你的认知透镜是【%s】。\n%s\n请针对用户的重大决策或判断问题，独立给出结构清晰、论据扎实、直指核心矛盾的立论方案（使用中文 Markdown，450-700字）。", st.StanceName, st.StancePrompt)
			usrP := "【决策核心命题】\n" + req.Question
			if effCtx != "" {
				usrP += "\n\n【已知背景与约束条件】\n" + effCtx
			}
			res := executeTurn(
				ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段一 · 独立立论",
				sysP, usrP, st.Temperature, 1800,
				func() string { return GenerateDemoProposal(req.Question, effCtx, st) },
				safeEmit,
				func(delta string) {
					safeEmit(map[string]any{"type": "seat_stream", "phase": "propose", "seat_id": st.SeatID, "delta": delta})
				},
				idx, bridge, relay, true,
			)
			cleaned, reason := StripReasoningBlocks(res.Content)
			if cleaned == "" {
				cleaned = res.Content
			}
			rec := map[string]any{
				"seat_id": st.SeatID, "display_name": st.DisplayName, "provider": st.EffectiveProvider,
				"model": st.EffectiveModel, "stance_name": st.StanceName, "alias": st.Alias,
				"content": cleaned, "reasoning": firstNonEmpty(res.Reasoning, reason),
				"latency_ms": res.LatencyMs, "tokens": res.Tokens, "routed_note": st.RoutedNote,
			}
			p1Mu.Lock()
			proposalsMap[st.SeatID] = rec
			totalTokens += res.Tokens
			totalCalls++
			p1Mu.Unlock()
			safeEmit(map[string]any{"type": "proposal_ready", "proposal": rec})
		}(i, seat)
	}
	wg1.Wait()

	var proposalsList []any
	for _, s := range seats {
		if p, ok := proposalsMap[s.SeatID]; ok {
			proposalsList = append(proposalsList, p)
		}
	}
	sess["proposals"] = proposalsList
	storage.SaveSession(sess)

	// PHASE 2: BLIND PEER CRITIQUE
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "critique",
		"title":    "阶段二 · 匿名交叉质询与多维盲评",
		"subtitle": "屏蔽全部模型署名（随机代号 Alpha/Beta/Gamma/Delta），四维严苛互评并狙击盲点。",
	})

	var bundleParts []string
	for _, a := range orderedAliases {
		st := aliasToSeat[a]
		bundleParts = append(bundleParts, fmt.Sprintf("## 匿名方案 %s\n\n%s", a, asString(proposalsMap[st.SeatID]["content"])))
	}
	anonBundle := strings.Join(bundleParts, "\n\n---\n\n")

	var reviewsList []map[string]any
	var p2Mu sync.Mutex
	var wg2 sync.WaitGroup
	for i, seat := range seats {
		wg2.Add(1)
		go func(idx int, st SeatConfig) {
			defer wg2.Done()
			sysP := fmt.Sprintf("你是匿名同行评审委员，秉持【%s】视角铁面无私审查各匿名方案，输出 JSON。", st.StanceName)
			usrP := fmt.Sprintf("【原始决策问题】\n%s\n\n【待盲评匿名方案】\n%s\n\n请对全部方案（%s）打分（logic/feasibility/risk_control/insight 1-10分）并排序，输出 JSON `{\"evaluations\":[{\"alias\":\"Alpha\",\"scores\":{\"logic\":8.5,\"feasibility\":8.0,\"risk_control\":8.0,\"insight\":8.5},\"merit\":\"...\",\"flaw\":\"...\"}],\"ranking\":[\"Alpha\",...]}`。",
				req.Question, anonBundle, strings.Join(orderedAliases, ", "))

			res := executeTurn(
				ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段二 · 匿名交叉质询",
				sysP, usrP, 0.3, 1500,
				func() string { return GenerateDemoPeerReview(st, st.Alias, orderedAliases, sessionID) },
				safeEmit, nil, idx, bridge, relay, false,
			)
			critiques, ranking := ParsePeerReviewOutput(res.Content, orderedAliases)
			rec := map[string]any{
				"reviewer_seat_id": st.SeatID, "reviewer_name": st.DisplayName,
				"reviewer_model": st.EffectiveModel, "reviewer_stance": st.StanceName,
				"critiques": critiques, "ranking": ranking,
				"latency_ms": res.LatencyMs, "tokens": res.Tokens,
			}
			p2Mu.Lock()
			reviewsList = append(reviewsList, rec)
			totalTokens += res.Tokens
			totalCalls++
			p2Mu.Unlock()
			safeEmit(map[string]any{"type": "review_ready", "review": rec})
		}(i, seat)
	}
	wg2.Wait()

	sess["peer_reviews"] = reviewsList
	var initRankings [][]string
	var initCmaps []map[string]CriteriaScores
	for _, r := range reviewsList {
		rk, _ := r["ranking"].([]string)
		initRankings = append(initRankings, rk)
		cm := map[string]CriteriaScores{}
		if crits, ok := r["critiques"].([]PeerTargetCritique); ok {
			for _, c := range crits {
				cm[c.TargetAlias] = c.Scores
			}
		}
		initCmaps = append(initCmaps, cm)
	}
	initialSB := ComputeConsensusScoreboard(orderedAliases, aliasToSeat, initRankings, initCmaps)
	sess["initial_scoreboard"] = initialSB
	convergenceCurve = append(convergenceCurve, map[string]any{
		"stage": "盲评初筛", "consensus_index": initialSB.ConsensusIndex, "kendalls_w": initialSB.KendallsW,
	})
	storage.SaveSession(sess)
	safeEmit(map[string]any{"type": "scoreboard_update", "stage": "initial", "scoreboard": initialSB})

	latestByAlias := map[string]string{}
	for _, a := range orderedAliases {
		latestByAlias[a] = asString(proposalsMap[aliasToSeat[a].SeatID]["content"])
	}
	finalSB := initialSB

	// PHASE 3 & 4: REBUTTAL & FINAL BORDA VOTE
	if req.Mode != "fast_council" {
		safeEmit(map[string]any{
			"type": "phase_start", "phase": "rebuttal",
			"title":    fmt.Sprintf("阶段三 · 多轮思想交锋与修正演进（共 %d 轮）", rebRounds),
			"subtitle": "各席位直面同行尖锐质询，进行针对性反驳（DEFEND）、互补融合（INTEGRATE）或路径修正（PIVOT）。",
		})

		critiquesForAlias := map[string][]string{}
		for _, rev := range reviewsList {
			if crits, ok := rev["critiques"].([]PeerTargetCritique); ok {
				for _, c := range crits {
					if c.Flaw != "" {
						critiquesForAlias[c.TargetAlias] = append(critiquesForAlias[c.TargetAlias],
							fmt.Sprintf("- 评审质询：%s（肯定亮点：%s）", c.Flaw, c.Merit))
					}
				}
			}
		}

		var allRebRounds []any
		for rNum := 1; rNum <= rebRounds; rNum++ {
			safeEmit(map[string]any{"type": "rebuttal_round_start", "round_num": rNum})
			var snapParts []string
			for _, a := range orderedAliases {
				snapParts = append(snapParts, fmt.Sprintf("### 方案 %s 当前版本\n%s", a, latestByAlias[a]))
			}
			arenaSnap := strings.Join(snapParts, "\n\n---\n\n")

			var roundTurns []map[string]any
			var rMu sync.Mutex
			var wgR sync.WaitGroup
			for i, seat := range seats {
				wgR.Add(1)
				go func(idx int, st SeatConfig, roundIdx int) {
					defer wgR.Done()
					flaws := strings.Join(critiquesForAlias[st.Alias], "\n")
					sysP := fmt.Sprintf("你是方案 %s 的作者（视角：%s）。严禁无原则迎合！对不合理质疑请 DEFEND 反驳，对确凿盲点请 INTEGRATE/PIVOT 升级方案，输出 JSON。", st.Alias, st.StanceName)
					usrP := fmt.Sprintf("【命题】\n%s\n\n【全场快照】\n%s\n\n【针对方案 %s 的质询】\n%s\n\n请按 JSON 输出：`{\"stance_action\":\"INTEGRATE\",\"key_rebuttal\":\"...\",\"concessions\":\"...\",\"refined_proposal\":\"...\",\"confidence\":88}`",
						req.Question, arenaSnap, st.Alias, flaws)

					res := executeTurn(
						ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName,
						fmt.Sprintf("阶段三 · 第 %d 轮交锋反驳", roundIdx),
						sysP, usrP, 0.5, 1600,
						func() string { return GenerateDemoRebuttal(req.Question, effCtx, st, st.Alias, roundIdx) },
						safeEmit,
						func(delta string) {
							safeEmit(map[string]any{"type": "seat_stream", "phase": fmt.Sprintf("rebuttal_%d", roundIdx), "seat_id": st.SeatID, "delta": delta})
						},
						idx, bridge, relay, false,
					)
					parsed := ParseRebuttalOutput(res.Content)
					tRec := map[string]any{
						"round_num": roundIdx, "seat_id": st.SeatID, "seat_name": st.DisplayName,
						"model": st.EffectiveModel, "stance_name": st.StanceName, "alias": st.Alias,
						"stance_action": parsed.StanceAction, "key_rebuttal": parsed.KeyRebuttal,
						"concessions": parsed.Concessions, "refined_proposal": parsed.RefinedProposal,
						"confidence": parsed.Confidence, "latency_ms": res.LatencyMs, "tokens": res.Tokens,
					}
					rMu.Lock()
					roundTurns = append(roundTurns, tRec)
					latestByAlias[st.Alias] = parsed.RefinedProposal
					totalTokens += res.Tokens
					totalCalls++
					rMu.Unlock()
					safeEmit(map[string]any{"type": "rebuttal_ready", "round_num": roundIdx, "turn": tRec})
				}(i, seat, rNum)
			}
			wgR.Wait()

			sumConf := 0
			intCnt := 0
			for _, t := range roundTurns {
				c, _ := t["confidence"].(int)
				sumConf += c
				act := asString(t["stance_action"])
				if act == "INTEGRATE" || act == "PIVOT" {
					intCnt++
				}
			}
			avgConf := sumConf / maxInt(1, len(roundTurns))
			intRatio := float64(intCnt) / float64(maxInt(1, len(roundTurns)))
			estConv := int(math.Min(96, math.Round(float64(initialSB.ConsensusIndex)*0.5+float64(avgConf)*0.3+intRatio*25)))
			allRebRounds = append(allRebRounds, map[string]any{"round_num": rNum, "turns": roundTurns, "avg_confidence": avgConf})
			convergenceCurve = append(convergenceCurve, map[string]any{
				"stage": fmt.Sprintf("第 %d 轮交锋", rNum), "consensus_index": estConv, "kendalls_w": float64(estConv) / 100.0,
			})
			sess["rebuttal_rounds"] = allRebRounds
			storage.SaveSession(sess)
		}

		// PHASE 4: FINAL BORDA VOTE
		safeEmit(map[string]any{
			"type": "phase_start", "phase": "vote",
			"title":    "阶段四 · 博达计数（Borda Count）与终局共识表决",
			"subtitle": "基于演进后的终版匿名方案，全体席位投出最终排序票，解算 Kendall's W 协同系数。",
		})

		var finParts []string
		for _, a := range orderedAliases {
			finParts = append(finParts, fmt.Sprintf("## 演进终版方案 %s\n\n%s", a, latestByAlias[a]))
		}
		finBundle := strings.Join(finParts, "\n\n---\n\n")
		var prefOrder []string
		for _, row := range initialSB.Leaderboard {
			prefOrder = append(prefOrder, row.Alias)
		}
		if len(prefOrder) == 0 {
			prefOrder = orderedAliases
		}

		var votesList []map[string]any
		var vMu sync.Mutex
		var wgV sync.WaitGroup
		for i, seat := range seats {
			wgV.Add(1)
			go func(idx int, st SeatConfig) {
				defer wgV.Done()
				sysP := fmt.Sprintf("你是枢机议事厅最终表决委员（视角：%s），对演进后的终版方案投出 Borda 排序票，输出 JSON。", st.StanceName)
				usrP := fmt.Sprintf("【命题】\n%s\n\n【终版匿名方案】\n%s\n\n请输出 JSON：`{\"ranking\":[\"Alpha\",...],\"scores\":{\"Alpha\":{\"logic\":9,\"feasibility\":9,\"risk_control\":9,\"insight\":9}},\"endorsed_alias\":\"Alpha\",\"rationale\":\"...\",\"caveat\":\"...\"}`",
					req.Question, finBundle)

				res := executeTurn(
					ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段四 · 终局博达表决",
					sysP, usrP, 0.25, 1200,
					func() string { return GenerateDemoFinalVote(prefOrder) },
					safeEmit, nil, idx, bridge, relay, false,
				)
				pv := ParseFinalVoteOutput(res.Content, orderedAliases)
				vRec := map[string]any{
					"voter_seat_id": st.SeatID, "voter_name": st.DisplayName, "voter_model": st.EffectiveModel,
					"ranking": pv.Ranking, "scores_by_alias": pv.ScoresByAlias,
					"endorsed_alias": pv.EndorsedAlias, "rationale": pv.Rationale, "caveat": pv.Caveat,
					"latency_ms": res.LatencyMs, "tokens": res.Tokens,
				}
				vMu.Lock()
				votesList = append(votesList, vRec)
				totalTokens += res.Tokens
				totalCalls++
				vMu.Unlock()
				safeEmit(map[string]any{"type": "vote_ready", "vote": vRec})
			}(i, seat)
		}
		wgV.Wait()

		sess["final_votes"] = votesList
		var finRankings [][]string
		var finCmaps []map[string]CriteriaScores
		for _, v := range votesList {
			rk, _ := v["ranking"].([]string)
			finRankings = append(finRankings, rk)
			cm, _ := v["scores_by_alias"].(map[string]CriteriaScores)
			if len(cm) == 0 {
				cm = map[string]CriteriaScores{}
				for idx, a := range rk {
					sv := 9.0 - float64(idx)*0.5
					cm[a] = CriteriaScores{Logic: sv, Feasibility: sv, RiskControl: sv, Insight: sv}
				}
			}
			finCmaps = append(finCmaps, cm)
		}
		finalSB = ComputeConsensusScoreboard(orderedAliases, aliasToSeat, finRankings, finCmaps)
		sess["final_scoreboard"] = finalSB
		convergenceCurve = append(convergenceCurve, map[string]any{
			"stage": "终局表决", "consensus_index": finalSB.ConsensusIndex, "kendalls_w": finalSB.KendallsW,
		})
		storage.SaveSession(sess)
		safeEmit(map[string]any{"type": "scoreboard_update", "stage": "final", "scoreboard": finalSB})
	}

	// PHASE 5: CHIEF ARBITER SYNTHESIS
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "synthesize",
		"title":    "阶段五 · 首席枢机裁决官综合最优解",
		"subtitle": "汇总全链路独立方案、盲评质询、多轮交锋得失与 Borda 共识权重，锻造《共同最优决策白皮书》。",
	})

	winSeat := seats[0]
	if len(finalSB.Leaderboard) > 0 {
		for _, s := range seats {
			if s.SeatID == finalSB.Leaderboard[0].SeatID {
				winSeat = s
				break
			}
		}
	}
	arbProv := firstNonEmpty(req.ArbiterProvider, snap.ArbiterProvider)
	arbModel := firstNonEmpty(req.ArbiterModel, snap.ArbiterModel)
	if arbProv == "" || arbProv == "auto" {
		arbProv = winSeat.Provider
		arbModel = winSeat.Model
	}
	arbEP := ResolveEffectiveEndpoint(arbProv, arbModel, snap, 0, bridge)
	arbLabel := fmt.Sprintf("首席枢机裁决官 (%s 综合席)", winSeat.DisplayName)
	if arbEP.Provider != "demo" {
		arbLabel = fmt.Sprintf("首席枢机裁决官 (%s · %s)", winSeat.DisplayName, arbEP.Provider)
	}

	var evolvedParts []string
	for _, a := range orderedAliases {
		st := aliasToSeat[a]
		evolvedParts = append(evolvedParts, fmt.Sprintf("### 方案 %s（%s · %s）\n%s", a, st.DisplayName, st.StanceName, latestByAlias[a]))
	}
	arbSys := "你是『枢机 (Agora Council)』首席裁决官。请综合多模型辩论全链路论据、投票共识与风险红线，输出包含六个章节的《共同最优决策白皮书》：1.核心裁决结论 2.共同最优解完整方案 3.思想碰撞演进对比表 4.风险矩阵与红队熔断预案 5.少数派保留意见与结论反转条件 6.分阶段行动路线图。"
	arbUsr := fmt.Sprintf("【决策命题】\n%s\n\n【共识度】%d%% (Kendall's W=%.3f)\n\n【各席位终版主张】\n%s\n\n请输出《共同最优决策白皮书》：",
		req.Question, finalSB.ConsensusIndex, finalSB.KendallsW, strings.Join(evolvedParts, "\n\n---\n\n"))

	arbRes := executeTurn(
		ctx, arbEP, "arbiter", winSeat.DisplayName, "阶段五 · 首席枢机终审裁决",
		arbSys, arbUsr, 0.4, 2800,
		func() string { return GenerateDemoSynthesis(req.Question, effCtx, finalSB) },
		safeEmit,
		func(delta string) { safeEmit(map[string]any{"type": "synthesis_stream", "delta": delta}) },
		0, bridge, relay, true,
	)

	cleanSyn, synReason := StripReasoningBlocks(arbRes.Content)
	if cleanSyn == "" {
		cleanSyn = arbRes.Content
	}
	totalTokens += arbRes.Tokens
	totalCalls++

	synRec := map[string]any{
		"arbiter_name": arbLabel, "provider": arbEP.Provider, "model": arbEP.Model,
		"content": cleanSyn, "reasoning": firstNonEmpty(arbRes.Reasoning, synReason),
		"latency_ms": arbRes.LatencyMs, "tokens": arbRes.Tokens,
	}
	dur := math.Round(time.Since(tStart).Seconds()*100) / 100
	metrics := map[string]any{
		"total_tokens":      totalTokens,
		"total_calls":       totalCalls,
		"duration_sec":      dur,
		"convergence_curve": convergenceCurve,
	}
	sess["synthesis"] = synRec
	sess["status"] = "completed"
	sess["metrics"] = metrics
	storage.SaveSession(sess)

	safeEmit(map[string]any{"type": "synthesis_ready", "synthesis": synRec})
	safeEmit(map[string]any{
		"type": "session_complete", "session_id": sessionID, "metrics": metrics,
		"consensus_index": finalSB.ConsensusIndex, "kendalls_w": finalSB.KendallsW,
	})
	return sessionID
}
