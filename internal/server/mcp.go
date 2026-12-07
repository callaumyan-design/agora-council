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

func RunMCPStdio(storage *Storage) error {
	tools := []map[string]any{
		{
			"name":        "agora_status",
			"description": "检测本机 ChatGPT(codex) / Claude(claude) / Antigravity(agy/gemini) 订阅 CLI 状态与已配置的 API 模型源。",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{}},
		},
		{
			"name":        "agora_deliberate",
			"description": "召集多个主流 AI（支持本机 ChatGPT/Claude/Antigravity 订阅与 API）开展独立盲评、交叉质询、多轮辩论与 Borda 投票，返回《共同最优决策白皮书》。",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"question":                map[string]any{"type": "string"},
					"context":                 map[string]any{"type": "string"},
					"mode":                    map[string]any{"type": "string", "enum": []string{"deep_debate", "fast_council", "red_blue"}},
					"rebuttal_rounds":         map[string]any{"type": "integer"},
					"use_local_subscriptions": map[string]any{"type": "boolean"},
				},
				"required": []string{"question"},
			},
		},
		{
			"name":        "agora_list_sessions",
			"description": "列出本地历史多模型决策档案与共识度。",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{}},
		},
		{
			"name":        "agora_get_dossier",
			"description": "获取某次历史决策会话的完整 Markdown 决策白皮书。",
			"inputSchema": map[string]any{
				"type":       "object",
				"properties": map[string]any{"session_id": map[string]any{"type": "string"}},
				"required":   []string{"session_id"},
			},
		},
	}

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
		reqID, hasID := msg["id"]
		if !hasID || reqID == nil {
			continue
		}
		method := asString(msg["method"])
		params, _ := msg["params"].(map[string]any)

		writeResp := func(res any, errMsg string) {
			pkt := map[string]any{"jsonrpc": "2.0", "id": reqID}
			if errMsg != "" {
				pkt["error"] = map[string]any{"code": -32603, "message": errMsg}
			} else {
				pkt["result"] = res
			}
			b, _ := json.Marshal(pkt)
			_, _ = io.WriteString(os.Stdout, string(b)+"\n")
		}

		switch method {
		case "initialize":
			writeResp(map[string]any{
				"protocolVersion": "2024-11-05",
				"capabilities":    map[string]any{"tools": map[string]any{}},
				"serverInfo":      map[string]any{"name": "agora-council-exe", "version": Version},
			}, "")
		case "tools/list":
			writeResp(map[string]any{"tools": tools}, "")
		case "ping":
			writeResp(map[string]any{}, "")
		case "tools/call":
			tName := asString(params["name"])
			args, _ := params["arguments"].(map[string]any)
			outText, err := execMCPTool(tName, args, storage)
			if err != nil {
				writeResp(nil, err.Error())
			} else {
				writeResp(map[string]any{"content": []map[string]any{{"type": "text", "text": outText}}}, "")
			}
		default:
			writeResp(nil, "Method not found: "+method)
		}
	}
	return scanner.Err()
}

func execMCPTool(name string, args map[string]any, storage *Storage) (string, error) {
	switch name {
	case "agora_status":
		snap := storage.EffectiveSettingsSnapshot()
		subs := DetectLocalSubscriptions(snap.CLIPaths)
		b, _ := json.MarshalIndent(map[string]any{"version": Version, "local_subscriptions": subs}, "", "  ")
		return string(b), nil
	case "agora_deliberate":
		useSubs := true
		if v, ok := args["use_local_subscriptions"].(bool); ok {
			useSubs = v
		}
		rounds := 2
		if f, ok := args["rebuttal_rounds"].(float64); ok && f >= 1 {
			rounds = int(f)
		}
		var seats []SeatConfig
		if useSubs {
			seats = SubscriptionTrioSeats()
		}
		req := DeliberationRequest{
			Question:       asString(args["question"]),
			Context:        asString(args["context"]),
			Mode:           firstNonEmpty(asString(args["mode"]), "deep_debate"),
			RebuttalRounds: rounds,
			Seats:          seats,
		}
		sid := RunDeliberation(context.Background(), req, storage, nil, nil, nil, func(map[string]any) {})
		sess := storage.GetSession(sid)
		if sess == nil {
			return "未能生成结果", nil
		}
		return ExportSessionMarkdown(sess), nil
	case "agora_list_sessions":
		b, _ := json.MarshalIndent(storage.ListSessions(15), "", "  ")
		return string(b), nil
	case "agora_get_dossier":
		sess := storage.GetSession(asString(args["session_id"]))
		if sess == nil {
			return "", fmt.Errorf("未找到会话")
		}
		return ExportSessionMarkdown(sess), nil
	default:
		return "", fmt.Errorf("unknown tool: %s", name)
	}
}
