package server

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

const plainStyleRule = "表达原则：用自然、平实、像资深同行面对面聊天一样的中文直说重点，紧扣用户给出的具体背景、数字与限制条件，给出明确判断和具体做法。禁止堆砌空洞的商学院或互联网黑话（如“杠铃策略、单向门/双向门、生态位锁定、DRI、赋能、抓手、MVP、Runway、二阶博弈”等，除非用户提问本身就是企业经营或投资话题）。"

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
	fin := score("预算", "投资", "现金流", "成本", "赔率", "风险", "回报", "估值", "资本", "算力", "存款", "国债", "基金", "定投", "买房", "首付", "理财")
	people := score("产品", "用户", "offer", "职业", "团队", "组织", "体验", "创业", "家庭", "合伙", "硕士", "博士", "读博", "毕业", "工作", "留学", "转行", "考研", "结婚", "生活", "孩子", "教育", "学习", "跳槽", "定居")

	best := "people"
	bestVal := people
	if tech > bestVal {
		best = "tech"
		bestVal = tech
	}
	if fin > bestVal {
		best = "fin"
		bestVal = fin
	}
	if biz > bestVal {
		best = "biz"
		bestVal = biz
	}

	switch best {
	case "tech":
		return []string{"first_principles", "pragmatic_operator", "devils_advocate", "quant_risk", "long_term_strategist", "user_humanist"}, "技术与架构议题"
	case "fin":
		return []string{"quant_risk", "devils_advocate", "pragmatic_operator", "long_term_strategist", "first_principles", "user_humanist"}, "资金与风险权衡议题"
	case "biz":
		return []string{"long_term_strategist", "devils_advocate", "pragmatic_operator", "quant_risk", "first_principles", "user_humanist"}, "商业与业务抉择议题"
	default:
		return []string{"first_principles", "pragmatic_operator", "devils_advocate", "long_term_strategist", "user_humanist", "quant_risk"}, "个人发展与现实抉择议题"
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
		return []string{"pragmatic_operator", "long_term_strategist"}
	case strings.Contains(m, "codex") || strings.Contains(m, "chatgpt") || strings.Contains(m, "openai") || strings.Contains(m, "gpt"):
		return []string{"first_principles", "pragmatic_operator"}
	case strings.Contains(m, "qwen") || strings.Contains(m, "kimi") || strings.Contains(m, "glm") || strings.Contains(m, "ollama"):
		return []string{"long_term_strategist", "quant_risk"}
	default:
		return nil
	}
}

func applyRuleBasedSeatRoles(seats []SeatConfig, question, ctxText, mode string, forceAll bool) ([]SeatConfig, bool) {
	if mode == "red_blue" {
		rbOrder := []string{"blue_proponent", "red_prosecutor", "pragmatic_operator", "quant_risk"}
		for i := range seats {
			rk := rbOrder[i%len(rbOrder)]
			st := CognitiveStances[rk]
			seats[i].StanceID = rk
			seats[i].StanceName = st.Name
			seats[i].StancePrompt = st.Prompt
			seats[i].RoleReason = "正反对抗自动分派：" + st.Short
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
	return seats, true
}

func pickCoordinatorEndpoint(seats []SeatConfig, endpoints map[string]ResolvedEndpoint) *ResolvedEndpoint {
	// Prefer a fast HTTP API provider over slower local subscription CLIs when available.
	for _, s := range seats {
		ep, ok := endpoints[s.SeatID]
		if !ok || ep.Provider == "demo" || ep.Provider == "manual_relay" {
			continue
		}
		if ProviderCatalog[ep.Provider].Protocol != "subscription_cli" {
			cp := ep
			return &cp
		}
	}
	for _, s := range seats {
		ep, ok := endpoints[s.SeatID]
		if ok && ep.Provider != "demo" && ep.Provider != "manual_relay" {
			cp := ep
			return &cp
		}
	}
	return nil
}

func refineSeatRolesWithCoordinator(
	ctx context.Context,
	seats []SeatConfig,
	question, ctxText string,
	endpoints map[string]ResolvedEndpoint,
	bridge *BridgeHub,
) ([]SeatConfig, *UsageCallRecord) {
	if ctx.Err() != nil {
		return seats, nil
	}
	coordEP := pickCoordinatorEndpoint(seats, endpoints)
	if coordEP == nil {
		return seats, nil
	}

	cctx, cancel := context.WithTimeout(ctx, 18*time.Second)
	defer cancel()

	var seatDesc []string
	for _, s := range seats {
		seatDesc = append(seatDesc, fmt.Sprintf("- %s: %s (%s)", s.SeatID, s.DisplayName, s.Model))
	}
	sysP := "你是多 AI 讨论的分工协调员。请严格围绕用户提出的具体问题和背景，为每位参会 AI 分配互不重叠、接地气的分析角度。不要使用空洞的商学院或互联网黑话，仅输出严格 JSON 对象，不要附加解释。"
	usrP := fmt.Sprintf(
		"【用户问题】%s\n【补充背景】%s\n【参会 AI】\n%s\n\n可选 stance_id 仅限：%s\n请输出 JSON，格式如下：\n{\"seat_1\":{\"stance_id\":\"first_principles\",\"role_title\":\"4-10字平实具体的角度名\",\"focus\":\"用一句大白话写清该 AI 专门负责分析哪一块问题\"}}",
		question, ctxText, strings.Join(seatDesc, "\n"), strings.Join(coreAutoStances, ", "),
	)
	res := CallLiveModel(cctx, *coordEP, sysP, usrP, 0.2, 2048, nil, bridge)
	var coordUsage *UsageCallRecord
	if res.Tokens > 0 || res.InputTokens > 0 || res.OutputTokens > 0 {
		tot := res.InputTokens + res.OutputTokens + res.CacheReadTokens + res.CacheWriteTokens
		if tot == 0 {
			tot = res.Tokens
		}
		coordUsage = &UsageCallRecord{
			TsMs:        time.Now().UnixMilli(),
			Phase:       "assign_roles",
			SeatID:      "coordinator",
			Provider:    coordEP.Provider,
			Model:       coordEP.Model,
			BillingMode: ClassifyBillingMode(coordEP.Provider),
			Input:       res.InputTokens,
			Output:      res.OutputTokens,
			CacheRead:   res.CacheReadTokens,
			CacheWrite:  res.CacheWriteTokens,
			Reasoning:   res.ReasoningTokens,
			Total:       tot,
			Exact:       res.ExactUsage,
		}
	}
	if res.Error != "" || strings.TrimSpace(res.Content) == "" {
		return seats, coordUsage
	}
	parsed := parseRoleAssignmentJSON(res.Content)
	if len(parsed) == 0 {
		return seats, coordUsage
	}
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
			// Keep the custom question-specific focus clean without appending generic boilerplate.
			seats[i].StancePrompt = "【你的负责角度】" + focus
		} else {
			seats[i].StancePrompt = stMeta.Prompt
		}
	}
	return seats, coordUsage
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
	seats, assigned := applyRuleBasedSeatRoles(seats, question, ctxText, mode, forceAll)
	if !assigned || mode == "red_blue" {
		return seats, assigned
	}
	seats, _ = refineSeatRolesWithCoordinator(ctx, seats, question, ctxText, endpoints, bridge)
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
		} else if seats[i].StanceID != "auto" {
			st := CognitiveStances["first_principles"]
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
			st := CognitiveStances[rk]
			seats[i].StanceID = rk
			seats[i].StanceName = st.Name
			seats[i].StancePrompt = st.Prompt
		}
	}
	return seats
}

func simulateStream(text string, onChunk func(string)) {
	if onChunk == nil {
		return
	}
	runes := []rune(text)
	for i := 0; i < len(runes); i += 32 {
		end := min(len(runes), i+32)
		onChunk(string(runes[i:end]))
		time.Sleep(10 * time.Millisecond)
	}
}

func executeTurn(
	ctx context.Context,
	ep ResolvedEndpoint,
	seatID, seatName, phaseLabel string,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	demoFn func() string,
	emit func(map[string]any),
	onChunk func(string),
	staggerIdx int,
	bridge *BridgeHub,
	relay *ManualRelayBroker,
) LLMResult {
	// 1. Explicit offline Sandbox Demo mode
	if ep.Provider == "demo" {
		t0 := time.Now()
		txt := demoFn()
		time.Sleep(time.Duration(60*staggerIdx) * time.Millisecond)
		simulateStream(txt, onChunk)
		return LLMResult{
			Content:   txt,
			LatencyMs: int(time.Since(t0).Milliseconds()),
			Tokens:    maxInt(1, len(txt)/2),
		}
	}

	// 2. Interactive manual clipboard relay mode
	if ep.Provider == "manual_relay" {
		t0 := time.Now()
		if relay == nil {
			txt := demoFn()
			return LLMResult{Content: txt, Tokens: maxInt(1, len(txt)/2)}
		}
		combined := usrPrompt
		if sysPrompt != "" {
			combined = "【角色与要求】\n" + sysPrompt + "\n\n" + usrPrompt
		}
		rid, meta := relay.Create(phaseLabel, seatID, seatName, firstNonEmpty(ep.Model, seatName), combined)
		emit(map[string]any{"type": "manual_relay_needed", "relay": meta})
		pasted, useFb := relay.Wait(ctx, rid)
		emit(map[string]any{"type": "manual_relay_done", "relay_id": rid})
		if ctx.Err() != nil {
			return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: ctx.Err().Error()}
		}
		finalTxt := pasted
		if useFb || strings.TrimSpace(finalTxt) == "" {
			finalTxt = demoFn()
		}
		simulateStream(finalTxt, onChunk)
		inTok := EstimateTextTokens(combined)
		outTok := EstimateTextTokens(finalTxt)
		return LLMResult{
			Content:      finalTxt,
			LatencyMs:    int(time.Since(t0).Milliseconds()),
			Tokens:       maxInt(1, inTok+outTok),
			InputTokens:  inTok,
			OutputTokens: outTok,
			ExactUsage:   false,
		}
	}

	// 3. LIVE model execution — NEVER substitute fake demo simulator text on error or cancel!
	if ctx.Err() != nil {
		return LLMResult{Error: ctx.Err().Error()}
	}
	res := CallLiveModel(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, onChunk, bridge)
	if (res.Error != "" || strings.TrimSpace(res.Content) == "") && ctx.Err() == nil && res.LatencyMs < 60000 {
		// One clean transient retry if the failure was quick and context is still active.
		retryRes := CallLiveModel(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, onChunk, bridge)
		retryRes.LatencyMs += res.LatencyMs
		res = retryRes
	}
	if ctx.Err() != nil {
		res.Error = ctx.Err().Error()
		res.Content = ""
		return res
	}
	if res.Error == "" && strings.TrimSpace(res.Content) == "" {
		res.Error = "模型返回为空，未生成有效内容"
	}
	return res
}

var demoNumHintRe = regexp.MustCompile(`\d+(?:\.\d+)?`)

func executeTurnWithTools(
	ctx context.Context,
	ep ResolvedEndpoint,
	seatID, seatName, phaseLabel, phaseKey string,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	demoFn func() string,
	emit func(map[string]any),
	onChunk func(string),
	staggerIdx int,
	bridge *BridgeHub,
	relay *ManualRelayBroker,
	reg *ToolRegistry,
	maxToolSteps int,
	questionHint string,
) LLMResult {
	if reg == nil || len(reg.List()) == 0 {
		return executeTurn(ctx, ep, seatID, seatName, phaseLabel, sysPrompt, usrPrompt, temp, maxTokens, demoFn, emit, onChunk, staggerIdx, bridge, relay)
	}

	forwardToolEv := func(kind string, tr ToolTrace) {
		pkt := map[string]any{
			"type":      kind,
			"phase":     firstNonEmpty(phaseKey, phaseLabel),
			"seat_id":   seatID,
			"seat_name": seatName,
			"call_id":   tr.CallID,
			"tool_name": tr.ToolName,
			"arguments": tr.Arguments,
		}
		if kind == "tool_result" {
			pkt["ok"] = tr.OK
			pkt["output"] = tr.Output
			pkt["latency_ms"] = tr.LatencyMs
		}
		emit(pkt)
	}

	if ep.Provider == "demo" {
		t0 := time.Now()
		var demoTraces []ToolTrace
		evidenceNote := ""
		if phaseKey == "propose" && staggerIdx < 2 {
			tName := ""
			tArgs := map[string]any{}
			if staggerIdx == 0 {
				if _, ok := reg.Specs["calculate"]; ok {
					nums := demoNumHintRe.FindAllString(questionHint, 2)
					if len(nums) >= 2 {
						tName = "calculate"
						tArgs = map[string]any{"expression": nums[0] + " * " + nums[1]}
					} else if _, okT := reg.Specs["current_time"]; okT {
						tName = "current_time"
						tArgs = map[string]any{"utc_offset_hours": 8.0}
					} else {
						tName = "calculate"
						tArgs = map[string]any{"expression": "compound(100, 0.08, 3)"}
					}
				} else if _, okT := reg.Specs["current_time"]; okT {
					tName = "current_time"
					tArgs = map[string]any{"utc_offset_hours": 8.0}
				}
			} else if staggerIdx == 1 {
				if _, okQ := reg.Specs["query_past_decisions"]; okQ {
					tName = "query_past_decisions"
					tArgs = map[string]any{"query": truncateRunes(questionHint, 12), "limit": 3.0}
				}
			}
			if tName != "" {
				cid := fmt.Sprintf("demo_%s_0", seatID)
				forwardToolEv("tool_call", ToolTrace{CallID: cid, ToolName: tName, Arguments: tArgs})
				tr := reg.Execute(ctx, tName, tArgs)
				tr.CallID = cid
				tr.Phase = phaseKey
				tr.SeatID = seatID
				tr.SeatName = seatName
				demoTraces = append(demoTraces, tr)
				forwardToolEv("tool_result", tr)
				lines := strings.Split(strings.TrimSpace(tr.Output), "\n")
				if len(lines) > 0 && lines[0] != "" {
					evidenceNote = fmt.Sprintf("> **工具核验（`%s`）**：%s\n\n", tName, lines[0])
				}
			}
		}
		txt := evidenceNote + demoFn()
		time.Sleep(time.Duration(60*staggerIdx) * time.Millisecond)
		simulateStream(txt, onChunk)
		return LLMResult{
			Content:    txt,
			LatencyMs:  int(time.Since(t0).Milliseconds()),
			Tokens:     maxInt(1, len(txt)/2),
			ToolTraces: demoTraces,
		}
	}

	if ep.Provider == "manual_relay" {
		return executeTurn(ctx, ep, seatID, seatName, phaseLabel, sysPrompt, usrPrompt, temp, maxTokens, demoFn, emit, onChunk, staggerIdx, bridge, relay)
	}

	if ctx.Err() != nil {
		return LLMResult{Error: ctx.Err().Error()}
	}
	res, rawTraces := CallLiveModelWithTools(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, reg, maxToolSteps, onChunk, forwardToolEv, bridge)
	for i := range rawTraces {
		rawTraces[i].Phase = firstNonEmpty(phaseKey, phaseLabel)
		rawTraces[i].SeatID = seatID
		rawTraces[i].SeatName = seatName
	}
	res.ToolTraces = rawTraces
	if ctx.Err() != nil {
		res.Error = ctx.Err().Error()
		res.Content = ""
		return res
	}
	if res.Error == "" && strings.TrimSpace(res.Content) == "" {
		res.Error = "模型返回为空，未生成有效内容"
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
		req.RebuttalRounds = 1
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
		lineage := fmt.Sprintf("【前序讨论背景】原问题：%s\n前序结论摘要：\n%s\n\n【本轮新增条件/追问】：%s",
			asString(priorSession["question"]), prevSyn, req.Question)
		effCtx = strings.TrimSpace(lineage + "\n" + effCtx)
	}

	// Apply fast rule-based roles immediately so session_init can stream right away with zero blank wait.
	seats, rolesAutoAssigned := applyRuleBasedSeatRoles(seats, req.Question, effCtx, req.Mode, req.AutoAssignRoles)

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

	var usageMu sync.Mutex
	var usageCalls []UsageCallRecord
	activeUsdCny := NewTokenCostService(storage.DataDir()).GetCachedOrFallbackRate().UsdToCny
	var convergenceCurve []map[string]any

	buildMetrics := func() map[string]any {
		usageMu.Lock()
		cp := make([]UsageCallRecord, len(usageCalls))
		copy(cp, usageCalls)
		usageMu.Unlock()
		m := ComputeSessionCostSummary(cp, activeUsdCny)
		m["duration_sec"] = math.Round(time.Since(tStart).Seconds()*100) / 100
		m["convergence_curve"] = convergenceCurve
		return m
	}

	syncUsageIntoSession := func() map[string]any {
		usageMu.Lock()
		cp := make([]UsageCallRecord, len(usageCalls))
		copy(cp, usageCalls)
		usageMu.Unlock()
		raw := make([]any, len(cp))
		for i, c := range cp {
			raw[i] = c
		}
		sess["usage_calls"] = raw
		m := buildMetrics()
		sess["metrics"] = m
		return m
	}

	recordUsage := func(phase, seatID, provider, model string, res LLMResult) {
		bm := ClassifyBillingMode(provider)
		if bm == "demo" {
			return
		}
		inT := res.InputTokens
		outT := res.OutputTokens
		crT := res.CacheReadTokens
		cwT := res.CacheWriteTokens
		rT := res.ReasoningTokens
		tot := inT + outT + crT + cwT
		if tot == 0 && res.Tokens > 0 {
			outT = maxInt(1, res.Tokens/2)
			inT = maxInt(0, res.Tokens-outT)
			tot = inT + outT
		}
		if tot <= 0 {
			return
		}
		rec := UsageCallRecord{
			TsMs:        time.Now().UnixMilli(),
			Phase:       phase,
			SeatID:      seatID,
			Provider:    provider,
			Model:       model,
			BillingMode: bm,
			Input:       inT,
			Output:      outT,
			CacheRead:   crT,
			CacheWrite:  cwT,
			Reasoning:   rT,
			Total:       tot,
			Exact:       res.ExactUsage,
		}
		usageMu.Lock()
		usageCalls = append(usageCalls, rec)
		usageMu.Unlock()
		safeEmit(map[string]any{"type": "usage_update", "metrics": buildMetrics()})
	}

	abortIfCanceled := func() bool {
		if ctx.Err() == nil {
			return false
		}
		sess["status"] = "cancelled"
		syncUsageIntoSession()
		storage.SaveSession(sess)
		safeEmit(map[string]any{
			"type":       "session_aborted",
			"session_id": sessionID,
			"reason":     "讨论已手动停止或连接中断",
		})
		return true
	}

	var toolReg *ToolRegistry
	var availToolNames []string
	maxToolSteps := snap.ToolsConfig.MaxSteps
	if req.MaxToolSteps >= 1 && req.MaxToolSteps <= 6 {
		maxToolSteps = req.MaxToolSteps
	}
	if req.EnableTools != nil && *req.EnableTools && snap.ToolsConfig.Enabled {
		reg := NewToolRegistry(snap.ToolsConfig, storage)
		reg.LoadMCPTools(ctx, false)
		if len(req.AllowedTools) > 0 {
			reg.FilterAllowed(req.AllowedTools)
		}
		if specs := reg.List(); len(specs) > 0 {
			toolReg = reg
			for _, sp := range specs {
				availToolNames = append(availToolNames, sp.Name)
			}
		}
	}

	var toolCallsMu sync.Mutex
	var sessionToolCalls []ToolTrace
	appendToolTraces := func(traces []ToolTrace) {
		if len(traces) == 0 {
			return
		}
		toolCallsMu.Lock()
		sessionToolCalls = append(sessionToolCalls, traces...)
		toolCallsMu.Unlock()
	}
	verifiedEvidenceBlock := func() string {
		toolCallsMu.Lock()
		cp := make([]ToolTrace, len(sessionToolCalls))
		copy(cp, sessionToolCalls)
		toolCallsMu.Unlock()
		var lines []string
		for _, tc := range cp {
			if !tc.OK || strings.TrimSpace(tc.Output) == "" {
				continue
			}
			argsB, _ := json.Marshal(tc.Arguments)
			outS := strings.ReplaceAll(truncateRunes(strings.TrimSpace(tc.Output), 320), "\n", " ")
			lines = append(lines, fmt.Sprintf("%d. [%s] `%s(%s)` → %s", len(lines)+1, tc.SeatName, tc.ToolName, string(argsB), outS))
			if len(lines) >= 12 {
				break
			}
		}
		return strings.Join(lines, "\n")
	}

	safeEmit(map[string]any{
		"type": "session_init", "session_id": sessionID, "live_mode": anyLive,
		"mode": req.Mode, "rebuttal_rounds": rebRounds, "phases": phases, "seats": seats,
		"roles_auto_assigned": rolesAutoAssigned,
		"tools_enabled":       toolReg != nil,
		"available_tools":     availToolNames,
	})

	// Optional fast live coordinator upgrade AFTER session_init so UI responds instantaneously.
	if rolesAutoAssigned && req.Mode != "red_blue" && anyLive && pickCoordinatorEndpoint(seats, endpoints) != nil {
		safeEmit(map[string]any{
			"type":     "phase_start",
			"phase":    "assign_roles",
			"title":    "准备中 · 自动分配讨论视角",
			"subtitle": "正在根据你的具体问题，为每位参会 AI 分配互不重叠的分析角度…",
		})
		var coordUsage *UsageCallRecord
		seats, coordUsage = refineSeatRolesWithCoordinator(ctx, seats, req.Question, effCtx, endpoints, bridge)
		if coordUsage != nil && coordUsage.BillingMode != "demo" && coordUsage.Total > 0 {
			usageMu.Lock()
			usageCalls = append(usageCalls, *coordUsage)
			usageMu.Unlock()
			safeEmit(map[string]any{"type": "usage_update", "metrics": buildMetrics()})
		}
		for i := range seats {
			aliasToSeat[seats[i].Alias] = seats[i]
		}
		sess["seats"] = seats
		syncUsageIntoSession()
		storage.SaveSession(sess)
	}
	if rolesAutoAssigned {
		safeEmit(map[string]any{"type": "roles_assigned", "seats": seats})
	}
	if abortIfCanceled() {
		return sessionID
	}

	totalTokens := 0
	totalCalls := 0

	// PHASE 1: INDEPENDENT PROPOSALS
	p1Sub := "各位 AI 互不可见、独立作答，避免互相跟风。"
	if toolReg != nil {
		p1Sub = fmt.Sprintf("各位 AI 互不可见、独立作答（已装备 %d 项查证工具，可自主检索与验算）。", len(availToolNames))
	}
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "propose",
		"title":    "阶段一 · 独立发表观点",
		"subtitle": p1Sub,
	})

	proposalsMap := map[string]map[string]any{}
	var p1Mu sync.Mutex
	var wg1 sync.WaitGroup
	for i, seat := range seats {
		wg1.Add(1)
		go func(idx int, st SeatConfig) {
			defer wg1.Done()
			sysP := fmt.Sprintf(
				"你是一位参与多 AI 讨论的顾问，本次你负责从【%s】的角度帮用户分析问题。\n%s\n%s\n请用中文 Markdown 输出 350–600 字的独立建议：先一句话亮明你的核心判断，再结合用户给出的具体条件讲清理由、关键风险和眼下能做的事。不要客套，不要照搬题目废话。",
				st.StanceName, st.StancePrompt, plainStyleRule,
			)
			usrP := "【用户的问题】\n" + req.Question
			if effCtx != "" {
				usrP += "\n\n【用户的具体背景与限制条件】\n" + effCtx
			}
			res := executeTurnWithTools(
				ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段一 · 独立观点", "propose",
				sysP, usrP, st.Temperature, 4096,
				func() string { return GenerateDemoProposal(req.Question, effCtx, st) },
				safeEmit,
				func(delta string) {
					safeEmit(map[string]any{"type": "seat_stream", "phase": "propose", "seat_id": st.SeatID, "delta": delta})
				},
				idx, bridge, relay, toolReg, maxToolSteps, req.Question+" "+effCtx,
			)
			appendToolTraces(res.ToolTraces)
			failed := res.Error != "" || strings.TrimSpace(res.Content) == ""
			cleaned, reason := StripReasoningBlocks(res.Content)
			if cleaned == "" {
				cleaned = res.Content
			}
			rec := map[string]any{
				"seat_id": st.SeatID, "display_name": st.DisplayName, "provider": st.EffectiveProvider,
				"model": st.EffectiveModel, "stance_name": st.StanceName, "alias": st.Alias,
				"content": cleaned, "reasoning": firstNonEmpty(res.Reasoning, reason),
				"latency_ms": res.LatencyMs, "tokens": res.Tokens, "routed_note": st.RoutedNote,
				"tool_calls": res.ToolTraces,
				"failed": failed, "error": res.Error,
			}
			p1Mu.Lock()
			proposalsMap[st.SeatID] = rec
			totalTokens += res.Tokens
			totalCalls++
			p1Mu.Unlock()
			recordUsage("propose", st.SeatID, st.EffectiveProvider, st.EffectiveModel, res)
			safeEmit(map[string]any{"type": "proposal_ready", "proposal": rec})
		}(i, seat)
	}
	wg1.Wait()

	var proposalsList []any
	var healthySeats []SeatConfig
	var healthyAliases []string
	var failedNotes []string
	for _, s := range seats {
		if p, ok := proposalsMap[s.SeatID]; ok {
			proposalsList = append(proposalsList, p)
			isFailed, _ := p["failed"].(bool)
			if !isFailed && strings.TrimSpace(asString(p["content"])) != "" {
				healthySeats = append(healthySeats, s)
				healthyAliases = append(healthyAliases, s.Alias)
			} else {
				failedNotes = append(failedNotes, fmt.Sprintf("- **%s**（%s）：`%s`", s.DisplayName, s.EffectiveModel, firstNonEmpty(asString(p["error"]), "未返回内容")))
			}
		}
	}
	sort.Strings(healthyAliases)
	sess["proposals"] = proposalsList
	toolCallsMu.Lock()
	sess["tool_calls"] = append([]ToolTrace{}, sessionToolCalls...)
	toolCallsMu.Unlock()
	syncUsageIntoSession()
	storage.SaveSession(sess)

	if abortIfCanceled() {
		return sessionID
	}

	// Graceful handling if fewer than 2 seats succeeded in Phase 1 (never inject fake demo prose in live mode!)
	if len(healthyAliases) == 0 {
		errBody := "### 本次讨论未能完成\n\n所有参会模型在第一阶段均调用失败，系统已停止后续步骤（不会用模拟内容冒充真实回答）：\n\n" +
			strings.Join(failedNotes, "\n") +
			"\n\n请前往「模型与连接设置」点击对应模型旁的「测试」排查登录状态、路径或 API 配额后重试。"
		synRec := map[string]any{
			"arbiter_name": "系统诊断提示", "provider": "error", "model": "",
			"content": errBody, "latency_ms": 0, "tokens": 0, "failed": true,
		}
		sess["synthesis"] = synRec
		sess["status"] = "error"
		metrics := syncUsageIntoSession()
		if !anyLive {
			metrics["total_tokens"] = totalTokens
			metrics["total_calls"] = totalCalls
		}
		storage.SaveSession(sess)
		safeEmit(map[string]any{"type": "synthesis_ready", "synthesis": synRec})
		safeEmit(map[string]any{"type": "session_complete", "session_id": sessionID, "metrics": metrics, "consensus_index": 0, "kendalls_w": 0})
		return sessionID
	}

	if len(healthyAliases) == 1 {
		onlySeat := healthySeats[0]
		onlyProp := asString(proposalsMap[onlySeat.SeatID]["content"])
		note := fmt.Sprintf(
			"> **提示**：本次仅有 **%s** 成功返回有效观点，其余席位调用失败，因此跳过了互相挑刺与投票阶段，直接呈现该模型的真实建议：\n>\n%s\n\n---\n\n%s",
			onlySeat.DisplayName, strings.Join(failedNotes, "\n"), onlyProp,
		)
		synRec := map[string]any{
			"arbiter_name": fmt.Sprintf("单席真实结论（%s）", onlySeat.DisplayName),
			"provider":     onlySeat.EffectiveProvider, "model": onlySeat.EffectiveModel,
			"content": note, "latency_ms": 0, "tokens": 0,
		}
		sess["synthesis"] = synRec
		sess["status"] = "completed"
		metrics := syncUsageIntoSession()
		if !anyLive {
			metrics["total_tokens"] = totalTokens
			metrics["total_calls"] = totalCalls
		}
		storage.SaveSession(sess)
		safeEmit(map[string]any{"type": "synthesis_ready", "synthesis": synRec})
		safeEmit(map[string]any{"type": "session_complete", "session_id": sessionID, "metrics": metrics, "consensus_index": 100, "kendalls_w": 1.0})
		return sessionID
	}

	// PHASE 2: BLIND PEER CRITIQUE (only over healthy seats)
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "critique",
		"title":    "阶段二 · 匿名互评与挑刺",
		"subtitle": "隐去模型名字（代号 Alpha/Beta/Gamma），互相找出盲点、不现实的前提并打分排序。",
		"seats":    healthySeats,
	})

	var bundleParts []string
	for _, a := range healthyAliases {
		st := aliasToSeat[a]
		bundleParts = append(bundleParts, fmt.Sprintf("## 方案 %s\n\n%s", a, asString(proposalsMap[st.SeatID]["content"])))
	}
	anonBundle := strings.Join(bundleParts, "\n\n---\n\n")

	var reviewsList []map[string]any
	var p2Mu sync.Mutex
	var wg2 sync.WaitGroup
	for i, seat := range healthySeats {
		wg2.Add(1)
		go func(idx int, st SeatConfig) {
			defer wg2.Done()
			sysP := fmt.Sprintf(
				"你是一位实话实说的匿名评审，从【%s】角度审阅所有方案。\n%s\n请用大白话直指每个方案最实在的优点和最要命的漏洞或盲区，并客观打分排序（不要因为某个方案像你刚才的写法就偏心排第一，如果其他方案整体更扎实或更切中要害，请大方排在前面），仅输出严格 JSON。",
				st.StanceName, plainStyleRule,
			)
			usrP := fmt.Sprintf(
				"【用户问题】\n%s\n%s【待评审的匿名方案】\n%s\n\n请对全部方案（%s）按 1-10 分打分（logic 逻辑、feasibility 可行性、risk_control 风险把控、insight 洞察）并从高到低排序，输出严格 JSON：\n```json\n{\"evaluations\":[{\"alias\":\"Alpha\",\"scores\":{\"logic\":8.5,\"feasibility\":8.0,\"risk_control\":8.0,\"insight\":8.5},\"merit\":\"用一两句大白话说清最实在的优点\",\"flaw\":\"用一两句大白话直指最关键的盲点或脱离实际之处\"}],\"ranking\":[\"%s\"]}\n```",
				req.Question,
				func() string {
					if effCtx != "" {
						return "\n【用户背景】\n" + effCtx + "\n\n"
					}
					return "\n"
				}(),
				anonBundle, strings.Join(healthyAliases, ", "), strings.Join(healthyAliases, "\",\""),
			)

			res := executeTurn(
				ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段二 · 匿名互评",
				sysP, usrP, 0.3, 4096,
				func() string { return GenerateDemoPeerReview(st, st.Alias, healthyAliases, sessionID) },
				safeEmit, nil, idx, bridge, relay,
			)
			failed := res.Error != "" || strings.TrimSpace(res.Content) == ""
			var critiques []PeerTargetCritique
			var ranking []string
			if !failed {
				critiques, ranking = ParsePeerReviewOutput(res.Content, healthyAliases)
			}
			rec := map[string]any{
				"reviewer_seat_id": st.SeatID, "reviewer_name": st.DisplayName,
				"reviewer_model": st.EffectiveModel, "reviewer_stance": st.StanceName,
				"critiques": critiques, "ranking": ranking,
				"latency_ms": res.LatencyMs, "tokens": res.Tokens,
				"failed": failed, "error": res.Error,
			}
			p2Mu.Lock()
			reviewsList = append(reviewsList, rec)
			totalTokens += res.Tokens
			totalCalls++
			p2Mu.Unlock()
			recordUsage("critique", st.SeatID, st.EffectiveProvider, st.EffectiveModel, res)
			safeEmit(map[string]any{"type": "review_ready", "review": rec})
		}(i, seat)
	}
	wg2.Wait()

	sess["peer_reviews"] = reviewsList
	var initRankings [][]string
	var initCmaps []map[string]CriteriaScores
	for _, r := range reviewsList {
		if isFailed, _ := r["failed"].(bool); isFailed {
			continue
		}
		rk, _ := r["ranking"].([]string)
		if len(rk) == 0 {
			continue
		}
		initRankings = append(initRankings, rk)
		cm := map[string]CriteriaScores{}
		if crits, ok := r["critiques"].([]PeerTargetCritique); ok {
			for _, c := range crits {
				cm[c.TargetAlias] = c.Scores
			}
		}
		initCmaps = append(initCmaps, cm)
	}
	initialSB := ComputeConsensusScoreboard(healthyAliases, aliasToSeat, initRankings, initCmaps)
	sess["initial_scoreboard"] = initialSB
	convergenceCurve = append(convergenceCurve, map[string]any{
		"stage": "盲评初筛", "consensus_index": initialSB.ConsensusIndex, "kendalls_w": initialSB.KendallsW,
	})
	storage.SaveSession(sess)
	safeEmit(map[string]any{"type": "scoreboard_update", "stage": "initial", "scoreboard": initialSB})

	if abortIfCanceled() {
		return sessionID
	}

	latestByAlias := map[string]string{}
	for _, a := range healthyAliases {
		latestByAlias[a] = asString(proposalsMap[aliasToSeat[a].SeatID]["content"])
	}
	finalSB := initialSB
	var rebuttalHighlights []string

	// PHASE 3 & 4: REBUTTAL & FINAL VOTE
	if req.Mode != "fast_council" {
		safeEmit(map[string]any{
			"type": "phase_start", "phase": "rebuttal",
			"title":    fmt.Sprintf("阶段三 · 正面回应与观点修正（共 %d 轮）", rebRounds),
			"subtitle": "各位 AI 直面其他人的批评：不同意的直接反驳，对方说中要害的坦诚吸收并完善自己的建议。",
			"seats":    healthySeats,
		})

		critiquesForAlias := map[string][]string{}
		for _, rev := range reviewsList {
			if isFailed, _ := rev["failed"].(bool); isFailed {
				continue
			}
			if crits, ok := rev["critiques"].([]PeerTargetCritique); ok {
				for _, c := range crits {
					if c.Flaw != "" {
						critiquesForAlias[c.TargetAlias] = append(critiquesForAlias[c.TargetAlias],
							fmt.Sprintf("- 批评：%s（认可优点：%s）", c.Flaw, c.Merit))
					}
				}
			}
		}

		var allRebRounds []any
		for rNum := 1; rNum <= rebRounds; rNum++ {
			if abortIfCanceled() {
				return sessionID
			}
			safeEmit(map[string]any{"type": "rebuttal_round_start", "round_num": rNum, "seats": healthySeats})
			var snapParts []string
			for _, a := range healthyAliases {
				snapParts = append(snapParts, fmt.Sprintf("### 方案 %s 当前观点\n%s", a, latestByAlias[a]))
			}
			arenaSnap := strings.Join(snapParts, "\n\n---\n\n")

			var roundTurns []map[string]any
			var rMu sync.Mutex
			var wgR sync.WaitGroup
			for i, seat := range healthySeats {
				wgR.Add(1)
				go func(idx int, st SeatConfig, roundIdx int) {
					defer wgR.Done()
					flaws := strings.Join(critiquesForAlias[st.Alias], "\n")
					if flaws == "" {
						flaws = "- 暂无特定质疑，请结合其他方案补充完善你的建议。"
					}
					sysP := fmt.Sprintf(
						"你是方案 %s 的作者（负责角度：%s）。不要盲目附和别人！对方没看懂或说得不对的地方请直接反驳（DEFEND）；如果别人确实指出了你的盲区或有更好的思路，请坦诚吸收并修改你的建议（INTEGRATE 或 PIVOT）。\n%s\n请输出严格 JSON。",
						st.Alias, st.StanceName, plainStyleRule,
					)
					usrP := fmt.Sprintf(
						"【用户问题】\n%s\n%s【当前各方观点】\n%s\n\n【其他人对你（方案 %s）的批评】\n%s\n\n请按严格 JSON 输出你的回应与修正版建议（stance_action 仅限 DEFEND / INTEGRATE / PIVOT，refined_proposal 用平实中文写 250–400 字）：\n```json\n{\"stance_action\":\"INTEGRATE\",\"key_rebuttal\":\"你坚持的核心判断或对不合理质疑的反驳（60-120字）\",\"concessions\":\"你认同并吸收的其他人观点（60-120字）\",\"refined_proposal\":\"修正后的完整核心建议（Markdown）\",\"confidence\":85}\n```",
						req.Question,
						func() string {
							if effCtx != "" {
								return "\n【用户背景】\n" + effCtx + "\n\n"
							}
							return "\n"
						}(),
						arenaSnap, st.Alias, flaws,
					)

					res := executeTurnWithTools(
						ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName,
						fmt.Sprintf("阶段三 · 第 %d 轮交锋", roundIdx),
						fmt.Sprintf("rebuttal_%d", roundIdx),
						sysP, usrP, 0.5, 4096,
						func() string { return GenerateDemoRebuttal(req.Question, effCtx, st, st.Alias, roundIdx) },
						safeEmit,
						func(delta string) {
							safeEmit(map[string]any{"type": "seat_stream", "phase": fmt.Sprintf("rebuttal_%d", roundIdx), "seat_id": st.SeatID, "delta": delta})
						},
						idx, bridge, relay, toolReg, min(2, maxToolSteps), req.Question,
					)
					appendToolTraces(res.ToolTraces)
					failed := res.Error != "" || strings.TrimSpace(res.Content) == ""
					var tRec map[string]any
					if failed {
						tRec = map[string]any{
							"round_num": roundIdx, "seat_id": st.SeatID, "seat_name": st.DisplayName,
							"model": st.EffectiveModel, "stance_name": st.StanceName, "alias": st.Alias,
							"stance_action": "ERROR", "key_rebuttal": "", "concessions": "",
							"refined_proposal": "", "confidence": 0,
							"latency_ms": res.LatencyMs, "tokens": res.Tokens, "tool_calls": res.ToolTraces,
							"failed": true, "error": res.Error,
						}
					} else {
						parsed := ParseRebuttalOutput(res.Content)
						tRec = map[string]any{
							"round_num": roundIdx, "seat_id": st.SeatID, "seat_name": st.DisplayName,
							"model": st.EffectiveModel, "stance_name": st.StanceName, "alias": st.Alias,
							"stance_action": parsed.StanceAction, "key_rebuttal": parsed.KeyRebuttal,
							"concessions": parsed.Concessions, "refined_proposal": parsed.RefinedProposal,
							"confidence": parsed.Confidence, "latency_ms": res.LatencyMs, "tokens": res.Tokens,
							"tool_calls": res.ToolTraces,
							"failed": false, "error": "",
						}
					}
					rMu.Lock()
					roundTurns = append(roundTurns, tRec)
					if !failed && strings.TrimSpace(asString(tRec["refined_proposal"])) != "" {
						latestByAlias[st.Alias] = asString(tRec["refined_proposal"])
						if kr := asString(tRec["key_rebuttal"]); kr != "" {
							rebuttalHighlights = append(rebuttalHighlights, fmt.Sprintf("- %s（%s·%s）：反驳/坚持「%s」；吸收「%s」", st.DisplayName, st.Alias, asString(tRec["stance_action"]), kr, asString(tRec["concessions"])))
						}
					}
					totalTokens += res.Tokens
					totalCalls++
					rMu.Unlock()
					recordUsage("rebuttal", st.SeatID, st.EffectiveProvider, st.EffectiveModel, res)
					safeEmit(map[string]any{"type": "rebuttal_ready", "round_num": roundIdx, "turn": tRec})
				}(i, seat, rNum)
			}
			wgR.Wait()

			sumConf := 0
			validCnt := 0
			intCnt := 0
			for _, t := range roundTurns {
				if isFailed, _ := t["failed"].(bool); isFailed {
					continue
				}
				validCnt++
				c, _ := t["confidence"].(int)
				sumConf += c
				act := asString(t["stance_action"])
				if act == "INTEGRATE" || act == "PIVOT" {
					intCnt++
				}
			}
			avgConf := sumConf / maxInt(1, validCnt)
			intRatio := float64(intCnt) / float64(maxInt(1, validCnt))
			estConv := int(math.Min(96, math.Round(float64(initialSB.ConsensusIndex)*0.5+float64(avgConf)*0.3+intRatio*25)))
			allRebRounds = append(allRebRounds, map[string]any{"round_num": rNum, "turns": roundTurns, "avg_confidence": avgConf})
			convergenceCurve = append(convergenceCurve, map[string]any{
				"stage": fmt.Sprintf("第 %d 轮交锋", rNum), "consensus_index": estConv, "kendalls_w": float64(estConv) / 100.0,
			})
			sess["rebuttal_rounds"] = allRebRounds
			storage.SaveSession(sess)
		}

		if abortIfCanceled() {
			return sessionID
		}

		// PHASE 4: FINAL VOTE
		safeEmit(map[string]any{
			"type": "phase_start", "phase": "vote",
			"title":    "阶段四 · 终局排序投票",
			"subtitle": "看完修正后的最终方案，各位 AI 投出最终排序票并注明最需注意的前提。",
			"seats":    healthySeats,
		})

		var finParts []string
		for _, a := range healthyAliases {
			finParts = append(finParts, fmt.Sprintf("## 终版方案 %s\n\n%s", a, latestByAlias[a]))
		}
		finBundle := strings.Join(finParts, "\n\n---\n\n")
		var prefOrder []string
		for _, row := range initialSB.Leaderboard {
			prefOrder = append(prefOrder, row.Alias)
		}
		if len(prefOrder) == 0 {
			prefOrder = healthyAliases
		}

		var votesList []map[string]any
		var vMu sync.Mutex
		var wgV sync.WaitGroup
		for i, seat := range healthySeats {
			wgV.Add(1)
			go func(idx int, st SeatConfig) {
				defer wgV.Done()
				sysP := fmt.Sprintf("你是参与最终投票的评委（角度：%s）。抛开偏见，从最能帮到用户的角度对终版方案打分排序（不要因为某个方案像自己的写法就偏心排第一，谁最全面落地就推谁），输出严格 JSON。\n%s", st.StanceName, plainStyleRule)
				usrP := fmt.Sprintf(
					"【用户问题】\n%s\n\n【终版匿名方案】\n%s\n\n请输出严格 JSON：\n```json\n{\"ranking\":[\"%s\"],\"scores\":{\"%s\":{\"logic\":8.8,\"feasibility\":8.8,\"risk_control\":8.5,\"insight\":8.5}},\"endorsed_alias\":\"%s\",\"rationale\":\"用一句大白话说清为什么首推它\",\"caveat\":\"采用该方案最需要注意的一个前提或提醒\"}\n```",
					req.Question, finBundle, strings.Join(healthyAliases, "\",\""), healthyAliases[0], healthyAliases[0],
				)

				res := executeTurn(
					ctx, endpoints[st.SeatID], st.SeatID, st.DisplayName, "阶段四 · 终局投票",
					sysP, usrP, 0.25, 4096,
					func() string { return GenerateDemoFinalVote(prefOrder) },
					safeEmit, nil, idx, bridge, relay,
				)
				failed := res.Error != "" || strings.TrimSpace(res.Content) == ""
				var vRec map[string]any
				if failed {
					vRec = map[string]any{
						"voter_seat_id": st.SeatID, "voter_name": st.DisplayName, "voter_model": st.EffectiveModel,
						"ranking": []string{}, "scores_by_alias": map[string]CriteriaScores{},
						"endorsed_alias": "", "rationale": "", "caveat": "",
						"latency_ms": res.LatencyMs, "tokens": res.Tokens,
						"failed": true, "error": res.Error,
					}
				} else {
					pv := ParseFinalVoteOutput(res.Content, healthyAliases)
					vRec = map[string]any{
						"voter_seat_id": st.SeatID, "voter_name": st.DisplayName, "voter_model": st.EffectiveModel,
						"ranking": pv.Ranking, "scores_by_alias": pv.ScoresByAlias,
						"endorsed_alias": pv.EndorsedAlias, "rationale": pv.Rationale, "caveat": pv.Caveat,
						"latency_ms": res.LatencyMs, "tokens": res.Tokens,
						"failed": false, "error": "",
					}
				}
				vMu.Lock()
				votesList = append(votesList, vRec)
				totalTokens += res.Tokens
				totalCalls++
				vMu.Unlock()
				recordUsage("vote", st.SeatID, st.EffectiveProvider, st.EffectiveModel, res)
				safeEmit(map[string]any{"type": "vote_ready", "vote": vRec})
			}(i, seat)
		}
		wgV.Wait()

		sess["final_votes"] = votesList
		var finRankings [][]string
		var finCmaps []map[string]CriteriaScores
		for _, v := range votesList {
			if isFailed, _ := v["failed"].(bool); isFailed {
				continue
			}
			rk, _ := v["ranking"].([]string)
			if len(rk) == 0 {
				continue
			}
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
		if len(finRankings) > 0 {
			finalSB = ComputeConsensusScoreboard(healthyAliases, aliasToSeat, finRankings, finCmaps)
			sess["final_scoreboard"] = finalSB
			convergenceCurve = append(convergenceCurve, map[string]any{
				"stage": "终局表决", "consensus_index": finalSB.ConsensusIndex, "kendalls_w": finalSB.KendallsW,
			})
			storage.SaveSession(sess)
			safeEmit(map[string]any{"type": "scoreboard_update", "stage": "final", "scoreboard": finalSB})
		}
	}

	if abortIfCanceled() {
		return sessionID
	}

	// PHASE 5: FINAL SYNTHESIS
	safeEmit(map[string]any{
		"type": "phase_start", "phase": "synthesize",
		"title":    "阶段五 · 综合结论与行动建议",
		"subtitle": "汇总各位 AI 的核心判断、真实分歧与关键风险，生成直白好读的最终建议。",
	})

	winSeat := healthySeats[0]
	if len(finalSB.Leaderboard) > 0 {
		for _, s := range healthySeats {
			if s.SeatID == finalSB.Leaderboard[0].SeatID {
				winSeat = s
				break
			}
		}
	}

	// Build candidate arbiter list (requested/winning model first, then fallback to other healthy live models).
	type arbCandidate struct {
		ep    ResolvedEndpoint
		label string
	}
	var candidates []arbCandidate
	seenCand := map[string]bool{}
	addCand := func(ep ResolvedEndpoint, name string) {
		key := ep.Provider + "|" + ep.Model + "|" + ep.Transport
		if seenCand[key] {
			return
		}
		seenCand[key] = true
		lbl := fmt.Sprintf("综合总结（%s）", name)
		if ep.Provider != "demo" {
			lbl = fmt.Sprintf("综合总结（%s · %s）", name, ep.Provider)
		}
		candidates = append(candidates, arbCandidate{ep: ep, label: lbl})
	}

	arbProv := firstNonEmpty(req.ArbiterProvider, snap.ArbiterProvider)
	arbModel := firstNonEmpty(req.ArbiterModel, snap.ArbiterModel)
	if arbProv == "" || arbProv == "auto" {
		addCand(endpoints[winSeat.SeatID], winSeat.DisplayName)
	} else {
		addCand(ResolveEffectiveEndpoint(arbProv, arbModel, snap, 0, bridge), arbModel)
	}
	for _, s := range healthySeats {
		addCand(endpoints[s.SeatID], s.DisplayName)
	}

	var evolvedParts []string
	for _, a := range healthyAliases {
		st := aliasToSeat[a]
		evolvedParts = append(evolvedParts, fmt.Sprintf("### 方案 %s（%s · %s）\n%s", a, st.DisplayName, st.StanceName, latestByAlias[a]))
	}
	var critiqueLines []string
	for _, rev := range reviewsList {
		if isFailed, _ := rev["failed"].(bool); isFailed {
			continue
		}
		if crits, ok := rev["critiques"].([]PeerTargetCritique); ok {
			for _, c := range crits {
				if c.Flaw != "" {
					critiqueLines = append(critiqueLines, fmt.Sprintf("- 评方案 %s：优点「%s」；批评「%s」", c.TargetAlias, c.Merit, c.Flaw))
				}
			}
		}
	}
	var voteLines []string
	if vList, ok := sess["final_votes"].([]map[string]any); ok {
		for _, v := range vList {
			if isFailed, _ := v["failed"].(bool); isFailed {
				continue
			}
			if rat := asString(v["rationale"]); rat != "" {
				voteLines = append(voteLines, fmt.Sprintf("- %s 首推方案 %s：%s（提醒：%s）", asString(v["voter_name"]), asString(v["endorsed_alias"]), rat, asString(v["caveat"])))
			}
		}
	}

	arbSys := "你是一位清醒、靠谱、说人话的决策顾问。多位 AI 刚才围绕用户的问题各自发表了观点并互相挑刺修正。请你汇总整场讨论的真实精华，给用户写一份直接好读、马上能派上用场的最终建议。\n" +
		plainStyleRule + "\n" +
		"要求：\n" +
		"- 必须完全基于前面几位 AI 的真实讨论和用户给出的具体条件来写，严禁编造前面没提过的数据或套用空洞模板。\n" +
		"- 请严格用以下五个 Markdown 三级标题组织内容（全文控制在 700–1200 字，简洁有力）：\n" +
		"### 一、直接结论（先用 2–3 句话直接说清建议怎么选、前提是什么，不要绕弯子）\n" +
		"### 二、核心理由与权衡（紧扣用户的具体条件算清关键账，分点说明）\n" +
		"### 三、几位 AI 的主要分歧与互相纠偏（如实还原谁和谁观点不同、谁指出了谁的盲区）\n" +
		"### 四、最大风险与结论反转条件（说清最容易踩的坑，以及出现什么具体信号时应该反过来选）\n" +
		"### 五、接下来可以立刻做的事（给出 3–5 条贴合用户时间节点的具体行动清单）"

	var usrBuilder strings.Builder
	usrBuilder.WriteString("【用户的问题】\n" + req.Question + "\n\n")
	if effCtx != "" {
		usrBuilder.WriteString("【用户的具体背景与限制条件】\n" + effCtx + "\n\n")
	}
	usrBuilder.WriteString(fmt.Sprintf("【方案排序一致度】%d%%（仅反映各席对哪份草稿最完整的排序分歧，请结合各方实际结论判断真实共识）\n\n", finalSB.ConsensusIndex))
	usrBuilder.WriteString("【各位 AI 的终版观点】\n" + strings.Join(evolvedParts, "\n\n---\n\n") + "\n\n")
	if len(critiqueLines) > 0 {
		usrBuilder.WriteString("【匿名互评中的关键挑刺】\n" + strings.Join(critiqueLines, "\n") + "\n\n")
	}
	if len(rebuttalHighlights) > 0 {
		usrBuilder.WriteString("【交锋中各方的反驳与吸收】\n" + strings.Join(rebuttalHighlights, "\n") + "\n\n")
	}
	if len(voteLines) > 0 {
		usrBuilder.WriteString("【终局投票理由与提醒】\n" + strings.Join(voteLines, "\n") + "\n\n")
	}
	if evTxt := verifiedEvidenceBlock(); evTxt != "" {
		usrBuilder.WriteString("【讨论期间工具查证得到的客观证据（请在结论中优先采信并引用）】\n" + evTxt + "\n\n")
	}
	toolCallsMu.Lock()
	sess["tool_calls"] = append([]ToolTrace{}, sessionToolCalls...)
	toolCallsMu.Unlock()
	if len(failedNotes) > 0 {
		usrBuilder.WriteString("【注：以下模型本次调用失败未计入】\n" + strings.Join(failedNotes, "\n") + "\n\n")
	}
	usrBuilder.WriteString("请输出最终综合建议：")
	arbUsr := usrBuilder.String()

	var arbRes LLMResult
	chosen := candidates[0]
	for _, cand := range candidates {
		if ctx.Err() != nil {
			break
		}
		chosen = cand
		arbRes = executeTurn(
			ctx, cand.ep, "arbiter", winSeat.DisplayName, "阶段五 · 综合最终建议",
			arbSys, arbUsr, 0.4, 6144,
			func() string { return GenerateDemoSynthesis(req.Question, effCtx, finalSB) },
			safeEmit,
			func(delta string) { safeEmit(map[string]any{"type": "synthesis_stream", "delta": delta}) },
			0, bridge, relay,
		)
		recordUsage("synthesize", "arbiter", cand.ep.Provider, cand.ep.Model, arbRes)
		if arbRes.Error == "" && strings.TrimSpace(arbRes.Content) != "" {
			break
		}
	}

	if abortIfCanceled() {
		return sessionID
	}

	cleanSyn, synReason := StripReasoningBlocks(arbRes.Content)
	if cleanSyn == "" {
		cleanSyn = arbRes.Content
	}
	synFailed := arbRes.Error != "" || strings.TrimSpace(cleanSyn) == ""
	if synFailed {
		cleanSyn = fmt.Sprintf(
			"### 最终汇总阶段调用失败\n\n汇总模型均返回异常（最后一次错误：`%s`），系统未用模板内容冒充综合结论。你可以直接查看下方各位 AI 已生成的真实观点与互评记录，或稍后重试。",
			firstNonEmpty(arbRes.Error, "未知错误"),
		)
	}
	totalTokens += arbRes.Tokens
	totalCalls++

	synRec := map[string]any{
		"arbiter_name": chosen.label, "provider": chosen.ep.Provider, "model": chosen.ep.Model,
		"content": cleanSyn, "reasoning": firstNonEmpty(arbRes.Reasoning, synReason),
		"latency_ms": arbRes.LatencyMs, "tokens": arbRes.Tokens,
		"failed": synFailed, "error": arbRes.Error,
	}
	sess["synthesis"] = synRec
	if synFailed {
		sess["status"] = "partial_error"
	} else {
		sess["status"] = "completed"
	}
	metrics := syncUsageIntoSession()
	if !anyLive {
		metrics["total_tokens"] = totalTokens
		metrics["total_calls"] = totalCalls
	}
	sess["metrics"] = metrics
	storage.SaveSession(sess)

	safeEmit(map[string]any{"type": "synthesis_ready", "synthesis": synRec})
	safeEmit(map[string]any{
		"type": "session_complete", "session_id": sessionID, "metrics": metrics,
		"consensus_index": finalSB.ConsensusIndex, "kendalls_w": finalSB.KendallsW,
	})
	return sessionID
}
