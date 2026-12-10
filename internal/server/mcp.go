package server

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"
)

func MCPToolSchemas() []map[string]any {
	return []map[string]any{
		{
			"name":        "agora_consult",
			"description": "快速召集多位主流 AI（自动使用本机已登录的 ChatGPT/Claude/Antigravity 订阅与已激活的 API 模型）开展 3 阶段匿名盲评与综合，快速返回共识结论、主要分歧与行动建议。",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"question":      map[string]any{"type": "string", "description": "需要多模型共同评估的问题、方案或取舍"},
					"context":       map[string]any{"type": "string", "description": "可选背景、约束条件或备选方案"},
					"models":        map[string]any{"type": "array", "items": map[string]any{"type": "string"}, "description": "可选参会模型如 ['openai:gpt-4o', 'claude_sub:sonnet']"},
					"enable_tools":  map[string]any{"type": "boolean", "description": "是否允许参会 AI 调用联网搜索、计算器、外部 MCP 等核验工具"},
					"output_format": map[string]any{"type": "string", "enum": []string{"summary", "full_markdown", "json"}, "default": "summary"},
				},
				"required": []string{"question"},
			},
		},
		{
			"name":        "agora_deliberate",
			"description": "召集多个主流 AI 开展完整的深度思辨博弈（deep_debate 5 阶段多轮交锋）或红蓝对抗压测（red_blue），返回权威《共同最优决策白皮书》。",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"question":                map[string]any{"type": "string"},
					"context":                 map[string]any{"type": "string"},
					"mode":                    map[string]any{"type": "string", "enum": []string{"deep_debate", "fast_council", "red_blue"}, "default": "deep_debate"},
					"rebuttal_rounds":         map[string]any{"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
					"models":                  map[string]any{"type": "array", "items": map[string]any{"type": "string"}},
					"auto_assign_roles":       map[string]any{"type": "boolean", "default": true},
					"use_local_subscriptions": map[string]any{"type": "boolean"},
					"enable_tools":            map[string]any{"type": "boolean"},
					"allowed_tools":           map[string]any{"type": "array", "items": map[string]any{"type": "string"}},
					"output_format":           map[string]any{"type": "string", "enum": []string{"markdown", "json"}, "default": "markdown"},
				},
				"required": []string{"question"},
			},
		},
		{
			"name":        "agora_followup",
			"description": "基于某次已有决策会话（session_id），注入新的约束条件或反例，发起增量再博弈并更新最优建议。",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"session_id":      map[string]any{"type": "string"},
					"constraint":      map[string]any{"type": "string"},
					"mode":            map[string]any{"type": "string", "enum": []string{"fast_council", "deep_debate", "red_blue"}, "default": "fast_council"},
					"rebuttal_rounds": map[string]any{"type": "integer", "default": 1},
					"enable_tools":    map[string]any{"type": "boolean"},
				},
				"required": []string{"session_id", "constraint"},
			},
		},
		{
			"name":        "agora_status",
			"description": "检测枢机当前运行状态：本机 ChatGPT/Claude/Antigravity 订阅 CLI、已配置 API 服务商、已激活模型与可用外部工具。",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{}},
		},
		{
			"name":        "agora_list_tools",
			"description": "列出当前可供议事厅内参会 AI 调用的全部工具（内置查证工具、自定义 HTTP 工具、外部已接入 MCP 工具）。",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{}},
		},
		{
			"name":        "agora_list_sessions",
			"description": "列出本地历史多模型决策档案、共识度与 Token 消耗摘要。",
			"inputSchema": map[string]any{
				"type":       "object",
				"properties": map[string]any{"limit": map[string]any{"type": "integer", "default": 15}},
			},
		},
		{
			"name":        "agora_get_dossier",
			"description": "获取某次历史决策会话的完整 Markdown 决策白皮书或结构化 JSON 审计包。",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"session_id": map[string]any{"type": "string"},
					"format":     map[string]any{"type": "string", "enum": []string{"markdown", "json"}, "default": "markdown"},
				},
				"required": []string{"session_id"},
			},
		},
	}
}

func MCPPromptSchemas() []map[string]any {
	return []map[string]any{
		{
			"name":        "consult_council",
			"description": "引导当前 AI 整理决策背景与约束后，调用 agora_consult 获取多模型交叉评估与共识结论。",
			"arguments": []map[string]any{
				{"name": "topic", "description": "需要评估的决策问题或方案", "required": true},
				{"name": "constraints", "description": "预算、周期、技术或现实约束", "required": false},
			},
		},
		{
			"name":        "red_blue_stress_test",
			"description": "调用 agora_deliberate (mode=red_blue) 对一项重要计划或技术架构做极限红蓝对抗压力测试。",
			"arguments": []map[string]any{
				{"name": "proposal", "description": "拟推进的方案或架构设计", "required": true},
			},
		},
	}
}

func CheckRecursionGuard(incomingHTTPDepth int) error {
	eff := maxInt(CurrentCallDepth(), maxInt(0, incomingHTTPDepth))
	limit := MaxRecursionDepth()
	if eff >= limit {
		return fmt.Errorf("检测到递归调用环路（当前嵌套深度 %d >= 上限 %d）：枢机内部参会 AI 不允许再次反向调用枢机自身，以避免无限循环。", eff, limit)
	}
	return nil
}

func isProviderLiveReady(pid string, snap StoredSettings, bridge *BridgeHub) bool {
	if pid == "manual_relay" {
		return false
	}
	if _, isSub := SubscriptionSpecs[pid]; isSub {
		if FindSubscriptionBinary(pid, snap.CLIPaths[pid]) != "" {
			return true
		}
		return bridge != nil && bridge.HasCapability(pid)
	}
	if pid == "ollama" {
		return snap.OllamaEnabled
	}
	if pid == "custom" {
		return strings.TrimSpace(snap.CustomBaseURL) != ""
	}
	return strings.TrimSpace(snap.Keys[pid]) != ""
}

func ResolveExternalSeats(storage *Storage, models []string, explicitSeats []SeatConfig, useLocalSubs *bool, bridge *BridgeHub) []SeatConfig {
	if len(explicitSeats) >= 2 {
		return explicitSeats
	}
	snap := storage.EffectiveSettingsSnapshot()
	if len(models) > 0 {
		var built []SeatConfig
		for idx, raw := range models {
			if idx >= 6 {
				break
			}
			txt := strings.TrimSpace(raw)
			if txt == "" {
				continue
			}
			pid := "openai"
			mid := txt
			if strings.Contains(txt, ":") {
				parts := strings.SplitN(txt, ":", 2)
				pid = strings.TrimSpace(parts[0])
				mid = firstNonEmpty(strings.TrimSpace(parts[1]), "default")
			} else {
				if strings.Contains(mid, "/") {
					pid = "openrouter"
				}
				for candPID, list := range snap.EnabledModels {
					for _, em := range list {
						if em == mid {
							pid = candPID
							break
						}
					}
				}
			}
			disp := snap.ModelLabels[mid]
			if disp == "" {
				if mid == "default" {
					disp = strings.TrimSpace(strings.Split(ProviderCatalog[pid].Name, "(")[0])
				} else {
					disp = mid
				}
			}
			built = append(built, SeatConfig{
				SeatID:      fmt.Sprintf("seat_%d", idx+1),
				DisplayName: truncateRunes(firstNonEmpty(disp, mid), 40),
				Provider:    pid,
				Model:       mid,
				StanceID:    "auto",
				Temperature: 0.6,
			})
		}
		if len(built) >= 2 {
			return built
		}
	}

	if useLocalSubs != nil && *useLocalSubs {
		return SubscriptionTrioSeats()
	}
	if snap.ForceDemoMode {
		return nil
	}

	type pool struct {
		pid    string
		models []string
	}
	var pools []pool
	for _, pid := range ProviderOrder {
		if !isProviderLiveReady(pid, snap, bridge) {
			continue
		}
		if en := snap.EnabledModels[pid]; len(en) > 0 {
			pools = append(pools, pool{pid: pid, models: en})
		} else if _, isSub := SubscriptionSpecs[pid]; isSub {
			pools = append(pools, pool{pid: pid, models: []string{"default"}})
		} else if pid == "custom" && strings.TrimSpace(snap.CustomModelHint) != "" {
			pools = append(pools, pool{pid: pid, models: []string{strings.TrimSpace(snap.CustomModelHint)}})
		} else if rec := ProviderCatalog[pid].RecommendedModels; len(rec) > 0 {
			pools = append(pools, pool{pid: pid, models: []string{rec[0]}})
		}
	}
	if len(pools) == 0 {
		return nil
	}

	type pair struct{ pid, mid string }
	var picked []pair
	for r := 0; r < 4 && len(picked) < 4; r++ {
		added := false
		for _, pl := range pools {
			if r < len(pl.models) {
				picked = append(picked, pair{pl.pid, pl.models[r]})
				added = true
				if len(picked) >= 4 {
					break
				}
			}
		}
		if !added {
			break
		}
	}
	if len(picked) == 1 {
		picked = append(picked, picked[0])
	}

	var out []SeatConfig
	for idx, p := range picked {
		pShort := strings.TrimSpace(strings.Split(ProviderCatalog[p.pid].Name, "(")[0])
		disp := snap.ModelLabels[p.mid]
		if disp == "" {
			if p.mid == "default" {
				disp = pShort
			} else {
				disp = p.mid
			}
		}
		if len(picked) == 2 && picked[0] == picked[1] {
			disp = fmt.Sprintf("%s · 视角 %d", disp, idx+1)
		}
		out = append(out, SeatConfig{
			SeatID:      fmt.Sprintf("seat_%d", idx+1),
			DisplayName: truncateRunes(firstNonEmpty(disp, p.mid), 44),
			Provider:    p.pid,
			Model:       p.mid,
			StanceID:    "auto",
			Temperature: 0.6,
		})
	}
	return out
}

type ExternalConsultParams struct {
	Question              string       `json:"question"`
	Context               string       `json:"context"`
	Mode                  string       `json:"mode"`
	RebuttalRounds        int          `json:"rebuttal_rounds"`
	Models                []string     `json:"models"`
	Seats                 []SeatConfig `json:"seats"`
	UseLocalSubscriptions *bool        `json:"use_local_subscriptions"`
	AutoAssignRoles       *bool        `json:"auto_assign_roles"`
	EnableTools           *bool        `json:"enable_tools"`
	AllowedTools          []string     `json:"allowed_tools"`
	MaxToolSteps          int          `json:"max_tool_steps"`
	ParentSessionID       string       `json:"parent_session_id"`
	IncludeFullMarkdown   bool         `json:"include_full_markdown"`
}

func ExecuteExternalDeliberation(ctx context.Context, p ExternalConsultParams, storage *Storage, bridge *BridgeHub, incomingDepth int) (map[string]any, error) {
	if err := CheckRecursionGuard(incomingDepth); err != nil {
		return nil, err
	}
	if strings.TrimSpace(p.Question) == "" {
		return nil, fmt.Errorf("question 不能为空")
	}
	snap := storage.EffectiveSettingsSnapshot()
	enableTools := snap.ToolsConfig.Enabled && snap.ToolsConfig.DefaultOnCompose
	if p.EnableTools != nil {
		enableTools = *p.EnableTools
	}
	autoRoles := true
	if p.AutoAssignRoles != nil {
		autoRoles = *p.AutoAssignRoles
	}
	var prior map[string]any
	if p.ParentSessionID != "" {
		prior = storage.GetSession(p.ParentSessionID)
	}
	seats := ResolveExternalSeats(storage, p.Models, p.Seats, p.UseLocalSubscriptions, bridge)
	if prior != nil && len(seats) == 0 {
		if rawSeats, ok := prior["seats"]; ok {
			b, _ := json.Marshal(rawSeats)
			_ = json.Unmarshal(b, &seats)
		}
	}
	effCtx := p.Context
	if effCtx == "" && prior != nil {
		effCtx = asString(prior["context"])
	}
	req := DeliberationRequest{
		Question:        p.Question,
		Context:         effCtx,
		Mode:            firstNonEmpty(p.Mode, "fast_council"),
		RebuttalRounds:  maxInt(1, p.RebuttalRounds),
		AutoAssignRoles: autoRoles,
		Seats:           seats,
		ParentSessionID: p.ParentSessionID,
		EnableTools:     &enableTools,
		AllowedTools:    p.AllowedTools,
		MaxToolSteps:    p.MaxToolSteps,
	}
	sid := RunDeliberation(ctx, req, storage, prior, bridge, nil, func(map[string]any) {})
	sess := storage.GetSession(sid)
	if sess == nil {
		return nil, fmt.Errorf("未能生成决策会话结果")
	}
	return sess, nil
}

func BuildStructuredVerdict(sess map[string]any, includeFullMD bool) map[string]any {
	sb, _ := sess["final_scoreboard"].(map[string]any)
	if sb == nil {
		sb, _ = sess["initial_scoreboard"].(map[string]any)
	}
	syn, _ := sess["synthesis"].(map[string]any)
	var lb []any
	if sb != nil {
		lb, _ = sb["leaderboard"].([]any)
	}
	var winner any
	var rankings []map[string]any
	for idx, item := range lb {
		row, ok := item.(map[string]any)
		if !ok {
			continue
		}
		if idx == 0 {
			winner = map[string]any{
				"alias":           row["alias"],
				"display_name":    row["display_name"],
				"model":           row["model"],
				"stance_name":     row["stance_name"],
				"composite_score": row["composite_score"],
				"borda_points":    row["borda_points"],
			}
		}
		rankings = append(rankings, map[string]any{
			"rank":            idx + 1,
			"alias":           row["alias"],
			"display_name":    row["display_name"],
			"model":           row["model"],
			"composite_score": row["composite_score"],
			"borda_points":    row["borda_points"],
		})
	}
	var proposals []map[string]any
	if rawProps, ok := sess["proposals"].([]any); ok {
		for _, it := range rawProps {
			if p, ok := it.(map[string]any); ok {
				tcCnt := 0
				if tcs, ok := p["tool_calls"].([]any); ok {
					tcCnt = len(tcs)
				}
				proposals = append(proposals, map[string]any{
					"seat_id":          p["seat_id"],
					"display_name":     p["display_name"],
					"provider":         p["provider"],
					"model":            p["model"],
					"stance_name":      p["stance_name"],
					"alias":            p["alias"],
					"failed":           p["failed"],
					"excerpt":          truncateRunes(asString(p["content"]), 450),
					"tool_calls_count": tcCnt,
				})
			}
		}
	}
	var toolEv []map[string]any
	if rawTCs, ok := sess["tool_calls"].([]any); ok {
		for _, it := range rawTCs {
			if tc, ok := it.(map[string]any); ok {
				toolEv = append(toolEv, map[string]any{
					"phase":      tc["phase"],
					"seat_name":  tc["seat_name"],
					"tool_name":  tc["tool_name"],
					"arguments":  tc["arguments"],
					"ok":         tc["ok"],
					"output":     truncateRunes(asString(tc["output"]), 500),
					"latency_ms": tc["latency_ms"],
				})
			}
		}
	}
	consensusIdx := 0
	consensusLbl := ""
	kendallW := 0.0
	if sb != nil {
		consensusIdx = asIntUsage(sb["consensus_index"])
		consensusLbl = asString(sb["consensus_label"])
		kendallW = parseFloatLoose(sb["kendalls_w"])
	}
	sid := asString(sess["session_id"])
	out := map[string]any{
		"session_id":       sid,
		"status":           sess["status"],
		"mode":             sess["mode"],
		"live_mode":        sess["live_mode"],
		"question":         sess["question"],
		"consensus_index":  consensusIdx,
		"consensus_label":  consensusLbl,
		"kendalls_w":       kendallW,
		"winner":           winner,
		"rankings":         rankings,
		"verdict_markdown": asString(syn["content"]),
		"arbiter": map[string]any{
			"name":     syn["arbiter_name"],
			"provider": syn["provider"],
			"model":    syn["model"],
		},
		"proposals":      proposals,
		"tool_evidence":  toolEv,
		"metrics":        sess["metrics"],
		"dossier_md_url": fmt.Sprintf("/api/sessions/%s/export.md", sid),
	}
	if includeFullMD {
		out["full_markdown"] = ExportSessionMarkdown(sess)
	}
	return out
}

func FormatConciseConsultMarkdown(sess map[string]any) string {
	sb, _ := sess["final_scoreboard"].(map[string]any)
	if sb == nil {
		sb, _ = sess["initial_scoreboard"].(map[string]any)
	}
	syn, _ := sess["synthesis"].(map[string]any)
	var seatLabels []string
	if props, ok := sess["proposals"].([]any); ok {
		for _, it := range props {
			if p, ok := it.(map[string]any); ok {
				if f, _ := p["failed"].(bool); !f {
					seatLabels = append(seatLabels, fmt.Sprintf("%s(%s)", asString(p["display_name"]), asString(p["stance_name"])))
				}
			}
		}
	}
	liveLabel := "离线推演沙盒"
	if lm, _ := sess["live_mode"].(bool); lm {
		liveLabel = "真实模型联席"
	}
	lines := []string{
		fmt.Sprintf("## 枢机多 AI 协同结论（会话 `%s`）", asString(sess["session_id"])),
		"- **参会阵容**：" + firstNonEmpty(strings.Join(seatLabels, " / "), "暂无"),
		fmt.Sprintf("- **共识一致度**：**%d%%**（%s · Kendall's W = `%.2f`）", asIntUsage(sb["consensus_index"]), asString(sb["consensus_label"]), parseFloatLoose(sb["kendalls_w"])),
		"- **运行模式**：" + liveLabel,
	}
	if tcs, ok := sess["tool_calls"].([]any); ok && len(tcs) > 0 {
		okCnt := 0
		for _, it := range tcs {
			if tc, ok := it.(map[string]any); ok {
				if b, _ := tc["ok"].(bool); b {
					okCnt++
				}
			}
		}
		lines = append(lines, fmt.Sprintf("- **工具核验**：共执行 `%d` 次查证（成功 `%d` 次）", len(tcs), okCnt))
	}
	lines = append(lines, "", strings.TrimSpace(asString(syn["content"])))
	return strings.TrimSpace(strings.Join(lines, "\n"))
}

func BuildSkillMarkdown(serverURL string) string {
	base := strings.TrimRight(firstNonEmpty(serverURL, "http://127.0.0.1:8000"), "/")
	return fmt.Sprintf(`---
name: agora-council
description: 当面临高权重决策、技术架构选型、复杂方案评审或不确定判断时，调用「枢机 · Agora Council」召集多位主流 AI 开展匿名盲评、对抗辩论与共识裁决，为当前 AI 提供多视角客观意见支持。
---

# 枢机 · Agora Council（多 AI 协同决策外脑）

当用户提出重要取舍、架构方案对比、投资/职业权衡，或者你自己对关键结论不够有把握、想听听不同模型（GPT / Claude / Gemini / DeepSeek 等）的独立批判与盲评时，调用本工具。

## 何时调用
- **快速征求多模型第二意见（推荐默认）**：调用 `+"`agora_consult`"+`（或 `+"`POST %s/api/v1/consult`"+`），3 阶段匿名盲评 + 综合结论。
- **重大决策深度辩论**：调用 `+"`agora_deliberate`"+`（`+"`mode: \"deep_debate\"`"+`），5 阶段多轮反驳演进 + Borda 投票。
- **方案极限压测（找漏洞/防踩坑）**：调用 `+"`agora_deliberate`"+`（`+"`mode: \"red_blue\"`"+`），红蓝军对抗审计。
- **追问新约束**：基于前序 `+"`session_id`"+` 调用 `+"`agora_followup`"+`。

## 快速 HTTP 调用示例
`+"```bash"+`
curl -sS -X POST "%s/api/v1/consult" \
  -H "Content-Type: application/json" \
  -d '{"question":"重构单体为微服务还是模块化单体？","context":"6人研发团队，QPS 300，交付周期 2 个月","enable_tools":true}'
`+"```"+`
`, base, base)
}

func BuildIntegrationSchemas(serverURL, exePath string, hasToken bool) map[string]any {
	base := strings.TrimRight(firstNonEmpty(serverURL, "http://127.0.0.1:8000"), "/")
	mcpHTTP := base + "/mcp"
	cmd := firstNonEmpty(exePath, "AgoraCouncil.exe")
	args := []string{"--mcp"}

	allTools := MCPToolSchemas()
	var openaiTools, anthropicTools []map[string]any
	for _, t := range allTools {
		nm := asString(t["name"])
		if nm == "agora_consult" || nm == "agora_deliberate" || nm == "agora_followup" || nm == "agora_status" {
			openaiTools = append(openaiTools, map[string]any{
				"type": "function",
				"function": map[string]any{
					"name":        nm,
					"description": t["description"],
					"parameters":  t["inputSchema"],
				},
			})
			anthropicTools = append(anthropicTools, map[string]any{
				"name":         nm,
				"description":  t["description"],
				"input_schema": t["inputSchema"],
			})
		}
	}

	httpEntry := map[string]any{"url": mcpHTTP}
	if hasToken {
		httpEntry["headers"] = map[string]any{"Authorization": "Bearer <你的AGORA_API_TOKEN>"}
	}
	cmdJSON, _ := json.Marshal(cmd)
	mcpHTTPJSON, _ := json.Marshal(mcpHTTP)
	codexToml := fmt.Sprintf("[mcp_servers.agora_council]\ncommand = %s\nargs = [\"--mcp\"]\n\n# 或直连运行中的枢机桌面端 HTTP MCP：\n# [mcp_servers.agora_council_http]\n# url = %s\n", string(cmdJSON), string(mcpHTTPJSON))

	claudeStdio := fmt.Sprintf("claude mcp add agora-council -- %q --mcp", cmd)
	claudeHTTP := fmt.Sprintf("claude mcp add --transport http agora-council %s", mcpHTTP)
	if hasToken {
		claudeHTTP += ` --header "Authorization: Bearer <你的TOKEN>"`
	}

	return map[string]any{
		"version": Version,
		"endpoints": map[string]any{
			"mcp_http":   mcpHTTP,
			"consult":    base + "/api/v1/consult",
			"deliberate": base + "/api/v1/deliberate",
			"schema":     base + "/api/v1/tools/schema",
			"skill_md":   base + "/api/v1/integrations/skill.md",
		},
		"mcp_tools":       allTools,
		"openai_tools":    openaiTools,
		"anthropic_tools": anthropicTools,
		"mcp_configs": map[string]any{
			"antigravity_and_claude": map[string]any{
				"mcpServers": map[string]any{
					"agora-council": map[string]any{"command": cmd, "args": args},
				},
			},
			"http_mcp_json":              map[string]any{"mcpServers": map[string]any{"agora-council": httpEntry}},
			"cursor_mcp_json":            map[string]any{"mcpServers": map[string]any{"agora-council": httpEntry}},
			"codex_toml":                 codexToml,
			"claude_cli_stdio":           claudeStdio,
			"claude_cli_http":            claudeHTTP,
			"claude_cli_cmd":             claudeStdio,
			"antigravity_config_path":    "~/.gemini/config/mcp_config.json",
			"claude_desktop_config_path": "~/Library/Application Support/Claude/claude_desktop_config.json",
			"cursor_config_path":         "~/.cursor/mcp.json",
			"codex_config_path":          "~/.codex/config.toml",
		},
		"skill_markdown": BuildSkillMarkdown(base),
	}
}

// HandleMCPJSONRPC handles one MCP JSON-RPC 2.0 request (shared by stdio and POST /mcp).
func HandleMCPJSONRPC(ctx context.Context, msg map[string]any, storage *Storage, bridge *BridgeHub, incomingDepth int) map[string]any {
	reqID, hasID := msg["id"]
	if !hasID || reqID == nil {
		return nil
	}
	method := asString(msg["method"])
	params, _ := msg["params"].(map[string]any)
	if params == nil {
		params = map[string]any{}
	}

	okResp := func(res any) map[string]any {
		return map[string]any{"jsonrpc": "2.0", "id": reqID, "result": res}
	}
	errResp := func(code int, message string) map[string]any {
		return map[string]any{"jsonrpc": "2.0", "id": reqID, "error": map[string]any{"code": code, "message": message}}
	}

	switch method {
	case "initialize":
		proto := asString(params["protocolVersion"])
		if proto != "2025-03-26" && proto != "2024-11-05" {
			proto = "2024-11-05"
		}
		return okResp(map[string]any{
			"protocolVersion": proto,
			"capabilities": map[string]any{
				"tools":     map[string]any{"listChanged": false},
				"prompts":   map[string]any{"listChanged": false},
				"resources": map[string]any{"subscribe": false, "listChanged": false},
			},
			"serverInfo":   map[string]any{"name": "agora-council", "version": Version},
			"instructions": "枢机 · Agora Council 是多 AI 协同思辨与决策工具。可调用 agora_consult（快速）或 agora_deliberate（深度/红蓝对抗）召集多模型讨论。",
		})
	case "tools/list":
		return okResp(map[string]any{"tools": MCPToolSchemas()})
	case "prompts/list":
		return okResp(map[string]any{"prompts": MCPPromptSchemas()})
	case "prompts/get":
		pName := asString(params["name"])
		pArgs, _ := params["arguments"].(map[string]any)
		var txt string
		switch pName {
		case "consult_council":
			txt = fmt.Sprintf("请调用 `agora_consult` 工具，就以下问题召集多模型进行匿名盲评与综合研判：\n- 问题：%s\n- 已知约束：%s",
				firstNonEmpty(asString(pArgs["topic"]), "待决策问题"), asString(pArgs["constraints"]))
		case "red_blue_stress_test":
			txt = fmt.Sprintf("请调用 `agora_deliberate`（`mode: 'red_blue'`）对以下方案做红蓝对抗极限压测：\n%s",
				firstNonEmpty(asString(pArgs["proposal"]), "待压测方案"))
		default:
			return errResp(-32602, "Prompt not found: "+pName)
		}
		return okResp(map[string]any{
			"description": "Agora prompt: " + pName,
			"messages":    []map[string]any{{"role": "user", "content": map[string]any{"type": "text", "text": txt}}},
		})
	case "resources/list":
		resources := []map[string]any{
			{"uri": "agora://status", "name": "Agora Council Live Status", "mimeType": "application/json"},
		}
		for _, r := range storage.ListSessions(10) {
			sid := asString(r["session_id"])
			resources = append(resources, map[string]any{
				"uri":      "agora://sessions/" + sid,
				"name":     "决策档案：" + asString(r["title"]),
				"mimeType": "text/markdown",
			})
		}
		return okResp(map[string]any{"resources": resources})
	case "resources/read":
		uri := asString(params["uri"])
		if uri == "agora://status" {
			out, _ := execMCPTool(ctx, "agora_status", map[string]any{}, storage, bridge, incomingDepth)
			return okResp(map[string]any{"contents": []map[string]any{{"uri": uri, "mimeType": "application/json", "text": out}}})
		}
		if strings.HasPrefix(uri, "agora://sessions/") {
			sid := strings.TrimPrefix(uri, "agora://sessions/")
			sess := storage.GetSession(sid)
			if sess == nil {
				return errResp(-32602, "Session not found: "+sid)
			}
			return okResp(map[string]any{"contents": []map[string]any{{"uri": uri, "mimeType": "text/markdown", "text": ExportSessionMarkdown(sess)}}})
		}
		return errResp(-32602, "Resource not found: "+uri)
	case "ping":
		return okResp(map[string]any{})
	case "tools/call":
		tName := asString(params["name"])
		args, _ := params["arguments"].(map[string]any)
		outText, err := execMCPTool(ctx, tName, args, storage, bridge, incomingDepth)
		if err != nil {
			return errResp(-32603, err.Error())
		}
		return okResp(map[string]any{
			"content": []map[string]any{{"type": "text", "text": outText}},
			"isError": false,
		})
	default:
		return errResp(-32601, "Method not found: "+method)
	}
}

func RunMCPStdio(storage *Storage) error {
	scanner := bufio.NewScanner(os.Stdin)
	scanner.Buffer(make([]byte, 64*1024), 4*1024*1024)
	for scanner.Scan() {
		raw := strings.TrimSpace(scanner.Text())
		if raw == "" {
			continue
		}
		var msg map[string]any
		if json.Unmarshal([]byte(raw), &msg) != nil {
			continue
		}
		resp := HandleMCPJSONRPC(context.Background(), msg, storage, nil, 0)
		if resp == nil {
			continue
		}
		b, _ := json.Marshal(resp)
		_, _ = io.WriteString(os.Stdout, string(b)+"\n")
	}
	return scanner.Err()
}

func toStringSlice(raw any) []string {
	arr, ok := raw.([]any)
	if !ok {
		return nil
	}
	var out []string
	for _, item := range arr {
		if s := strings.TrimSpace(asString(item)); s != "" {
			out = append(out, s)
		}
	}
	return out
}

func execMCPTool(ctx context.Context, name string, args map[string]any, storage *Storage, bridge *BridgeHub, incomingDepth int) (string, error) {
	if args == nil {
		args = map[string]any{}
	}
	switch name {
	case "agora_status":
		snap := storage.EffectiveSettingsSnapshot()
		subs := DetectLocalSubscriptions(snap.CLIPaths)
		pub := storage.GetPublicSettings(bridge)
		reg := NewToolRegistry(snap.ToolsConfig, storage)
		reg.LoadMCPTools(ctx, false)
		var toolNames []string
		for _, sp := range reg.List() {
			toolNames = append(toolNames, sp.Name)
		}
		var cfgProvs []string
		if provMap, ok := pub["providers"].(map[string]any); ok {
			for k, v := range provMap {
				if k == "manual_relay" {
					continue
				}
				if vm, ok := v.(map[string]any); ok {
					if c, _ := vm["configured"].(bool); c {
						cfgProvs = append(cfgProvs, k)
					}
				}
			}
		}
		b, _ := json.MarshalIndent(map[string]any{
			"version":                 Version,
			"effective_live_mode":     pub["effective_live_mode"],
			"local_subscriptions":     subs,
			"configured_providers":    cfgProvs,
			"enabled_models":          snap.EnabledModels,
			"available_council_tools": toolNames,
			"recursion_depth":         maxInt(CurrentCallDepth(), incomingDepth),
		}, "", "  ")
		return string(b), nil

	case "agora_list_tools":
		snap := storage.EffectiveSettingsSnapshot()
		reg := NewToolRegistry(snap.ToolsConfig, storage)
		reg.LoadMCPTools(ctx, false)
		specs := reg.List()
		b, _ := json.MarshalIndent(map[string]any{
			"tools_enabled_globally": snap.ToolsConfig.Enabled,
			"count":                  len(specs),
			"tools":                  specs,
		}, "", "  ")
		return string(b), nil

	case "agora_consult":
		var enPtr *bool
		if v, ok := args["enable_tools"].(bool); ok {
			enPtr = &v
		}
		sess, err := ExecuteExternalDeliberation(ctx, ExternalConsultParams{
			Question:       asString(args["question"]),
			Context:        asString(args["context"]),
			Mode:           "fast_council",
			RebuttalRounds: 1,
			Models:         toStringSlice(args["models"]),
			EnableTools:    enPtr,
		}, storage, bridge, incomingDepth)
		if err != nil {
			return "", err
		}
		switch strings.ToLower(asString(args["output_format"])) {
		case "json":
			b, _ := json.MarshalIndent(BuildStructuredVerdict(sess, false), "", "  ")
			return string(b), nil
		case "full_markdown":
			return ExportSessionMarkdown(sess), nil
		default:
			return FormatConciseConsultMarkdown(sess), nil
		}

	case "agora_deliberate":
		var useSubsPtr, autoPtr, enPtr *bool
		if v, ok := args["use_local_subscriptions"].(bool); ok {
			useSubsPtr = &v
		}
		if v, ok := args["auto_assign_roles"].(bool); ok {
			autoPtr = &v
		}
		if v, ok := args["enable_tools"].(bool); ok {
			enPtr = &v
		}
		rounds := 1
		if f, ok := args["rebuttal_rounds"].(float64); ok && f >= 1 {
			rounds = int(f)
		}
		sess, err := ExecuteExternalDeliberation(ctx, ExternalConsultParams{
			Question:              asString(args["question"]),
			Context:               asString(args["context"]),
			Mode:                  firstNonEmpty(asString(args["mode"]), "deep_debate"),
			RebuttalRounds:        rounds,
			Models:                toStringSlice(args["models"]),
			UseLocalSubscriptions: useSubsPtr,
			AutoAssignRoles:       autoPtr,
			EnableTools:           enPtr,
			AllowedTools:          toStringSlice(args["allowed_tools"]),
		}, storage, bridge, incomingDepth)
		if err != nil {
			return "", err
		}
		if strings.ToLower(asString(args["output_format"])) == "json" {
			b, _ := json.MarshalIndent(BuildStructuredVerdict(sess, true), "", "  ")
			return string(b), nil
		}
		return ExportSessionMarkdown(sess), nil

	case "agora_followup":
		sid := strings.TrimSpace(asString(args["session_id"]))
		if storage.GetSession(sid) == nil {
			return "", fmt.Errorf("未找到原决策会话: %s", sid)
		}
		var enPtr *bool
		if v, ok := args["enable_tools"].(bool); ok {
			enPtr = &v
		}
		rounds := 1
		if f, ok := args["rebuttal_rounds"].(float64); ok && f >= 1 {
			rounds = int(f)
		}
		sess, err := ExecuteExternalDeliberation(ctx, ExternalConsultParams{
			Question:        "【基于前序决策追加约束】" + asString(args["constraint"]),
			Mode:            firstNonEmpty(asString(args["mode"]), "fast_council"),
			RebuttalRounds:  rounds,
			ParentSessionID: sid,
			EnableTools:     enPtr,
		}, storage, bridge, incomingDepth)
		if err != nil {
			return "", err
		}
		return FormatConciseConsultMarkdown(sess), nil

	case "agora_list_sessions":
		lim := 15
		if f, ok := args["limit"].(float64); ok && f >= 1 && f <= 50 {
			lim = int(f)
		}
		b, _ := json.MarshalIndent(storage.ListSessions(lim), "", "  ")
		return string(b), nil

	case "agora_get_dossier":
		sess := storage.GetSession(asString(args["session_id"]))
		if sess == nil {
			return "", fmt.Errorf("未找到会话")
		}
		if strings.ToLower(asString(args["format"])) == "json" {
			b, _ := json.MarshalIndent(BuildStructuredVerdict(sess, true), "", "  ")
			return string(b), nil
		}
		return ExportSessionMarkdown(sess), nil

	default:
		return "", fmt.Errorf("unknown tool: %s", name)
	}
}
