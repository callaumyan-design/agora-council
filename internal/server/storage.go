package server

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

type StoredSettings struct {
	Keys                  map[string]string   `json:"keys"`
	DisconnectedProviders map[string]bool     `json:"disconnected_providers"`
	CLIPaths              map[string]string   `json:"cli_paths"`
	EnabledModels         map[string][]string `json:"enabled_models"`
	FetchedModels         map[string][]string `json:"fetched_models"`
	ModelLabels           map[string]string   `json:"model_labels"`
	CustomBaseURL         string              `json:"custom_base_url"`
	CustomModelHint       string              `json:"custom_model_hint"`
	OllamaBaseURL         string              `json:"ollama_base_url"`
	OllamaEnabled         bool                `json:"ollama_enabled"`
	ForceDemoMode         bool                `json:"force_demo_mode"`
	DefaultSeats          []SeatConfig        `json:"default_seats"`
	ArbiterProvider       string              `json:"arbiter_provider"`
	ArbiterModel          string              `json:"arbiter_model"`
	BridgeToken           string              `json:"bridge_token"`
	ToolsConfig           ToolsConfig         `json:"tools_config"`
	ExternalAPIToken      string              `json:"external_api_token"`
}

type Storage struct {
	mu          sync.RWMutex
	dataDir     string
	settings    StoredSettings
	sessionsDir string
}

func randomHex(nBytes int) string {
	b := make([]byte, nBytes)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func maskSecret(s string) string {
	s = strings.TrimSpace(s)
	if s == "" {
		return ""
	}
	if len(s) <= 8 {
		return strings.Repeat("*", len(s))
	}
	return s[:4] + "..." + s[len(s)-4:]
}

func DefaultDataDir() string {
	if envDir := os.Getenv("AGORA_DATA_DIR"); envDir != "" {
		return envDir
	}
	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		return "agora_data"
	}
	return filepath.Join(home, ".agora-council")
}

func NewStorage(dataDir string) (*Storage, error) {
	if dataDir == "" {
		dataDir = DefaultDataDir()
	}
	sessDir := filepath.Join(dataDir, "sessions")
	if err := os.MkdirAll(sessDir, 0o700); err != nil {
		return nil, err
	}
	st := &Storage{
		dataDir:     dataDir,
		sessionsDir: sessDir,
		settings: StoredSettings{
			Keys:                  map[string]string{},
			DisconnectedProviders: map[string]bool{},
			CLIPaths:              map[string]string{},
			EnabledModels:         map[string][]string{},
			FetchedModels:         map[string][]string{},
			ModelLabels:           map[string]string{},
			CustomBaseURL:         os.Getenv("CUSTOM_OPENAI_BASE_URL"),
			CustomModelHint:       "",
			OllamaBaseURL:         firstNonEmpty(os.Getenv("OLLAMA_BASE_URL"), "http://localhost:11434/v1"),
			DefaultSeats:          DefaultSeats(),
			ArbiterProvider:       "auto",
			ArbiterModel:          "auto",
			BridgeToken:           "agb_" + randomHex(12),
			ToolsConfig:           DefaultToolsConfig(),
			ExternalAPIToken:      strings.TrimSpace(os.Getenv("AGORA_EXTERNAL_API_TOKEN")),
		},
	}
	st.loadSettingsFromDisk()
	st.saveSettingsToDisk()
	return st, nil
}

func (s *Storage) DataDir() string {
	return s.dataDir
}

func (s *Storage) settingsFile() string {
	return filepath.Join(s.dataDir, "settings.json")
}

func (s *Storage) loadSettingsFromDisk() {
	raw, err := os.ReadFile(s.settingsFile())
	if err != nil {
		return
	}
	var loaded StoredSettings
	loaded.ToolsConfig = DefaultToolsConfig()
	if err := json.Unmarshal(raw, &loaded); err != nil {
		return
	}
	if loaded.Keys == nil {
		loaded.Keys = map[string]string{}
	}
	if loaded.DisconnectedProviders == nil {
		loaded.DisconnectedProviders = map[string]bool{}
	}
	if loaded.CLIPaths == nil {
		loaded.CLIPaths = map[string]string{}
	}
	if loaded.EnabledModels == nil {
		loaded.EnabledModels = map[string][]string{}
	}
	if loaded.FetchedModels == nil {
		loaded.FetchedModels = map[string][]string{}
	}
	if loaded.ModelLabels == nil {
		loaded.ModelLabels = map[string]string{}
	}
	if len(loaded.DefaultSeats) < 2 {
		loaded.DefaultSeats = DefaultSeats()
	}
	if loaded.OllamaBaseURL == "" {
		loaded.OllamaBaseURL = "http://localhost:11434/v1"
	}
	if loaded.BridgeToken == "" {
		loaded.BridgeToken = "agb_" + randomHex(12)
	}
	loaded.ToolsConfig = NormalizeToolsConfig(loaded.ToolsConfig)
	if strings.TrimSpace(loaded.ExternalAPIToken) == "" {
		loaded.ExternalAPIToken = strings.TrimSpace(os.Getenv("AGORA_EXTERNAL_API_TOKEN"))
	}
	s.settings = loaded
}

func (s *Storage) saveSettingsToDisk() {
	b, err := json.MarshalIndent(s.settings, "", "  ")
	if err != nil {
		return
	}
	tmp := s.settingsFile() + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err == nil {
		_ = os.Rename(tmp, s.settingsFile())
	}
}

func (s *Storage) BridgeToken() string {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.settings.BridgeToken
}

func (s *Storage) EffectiveSettingsSnapshot() StoredSettings {
	s.mu.RLock()
	defer s.mu.RUnlock()

	effKeys := map[string]string{}
	for pid, meta := range ProviderCatalog {
		if v, ok := s.settings.Keys[pid]; ok && strings.TrimSpace(v) != "" {
			effKeys[pid] = strings.TrimSpace(v)
		} else if !s.settings.DisconnectedProviders[pid] && meta.EnvVar != "" {
			if ev := strings.TrimSpace(os.Getenv(meta.EnvVar)); ev != "" {
				effKeys[pid] = ev
			}
		}
	}
	cliPaths := map[string]string{}
	for k, v := range s.settings.CLIPaths {
		cliPaths[k] = v
	}
	enabledModels := map[string][]string{}
	for k, list := range s.settings.EnabledModels {
		dup := make([]string, len(list))
		copy(dup, list)
		enabledModels[k] = dup
	}
	fetchedModels := map[string][]string{}
	for k, list := range s.settings.FetchedModels {
		dup := make([]string, len(list))
		copy(dup, list)
		fetchedModels[k] = dup
	}
	modelLabels := map[string]string{}
	for k, v := range s.settings.ModelLabels {
		modelLabels[k] = v
	}
	seats := make([]SeatConfig, len(s.settings.DefaultSeats))
	copy(seats, s.settings.DefaultSeats)

	cp := s.settings
	cp.Keys = effKeys
	cp.CLIPaths = cliPaths
	cp.EnabledModels = enabledModels
	cp.FetchedModels = fetchedModels
	cp.ModelLabels = modelLabels
	cp.DefaultSeats = seats
	cp.ToolsConfig = NormalizeToolsConfig(s.settings.ToolsConfig)
	return cp
}

func (s *Storage) GetPublicSettings(bridge *BridgeHub) map[string]any {
	snap := s.EffectiveSettingsSnapshot()
	provStatus := map[string]any{}
	anyLive := false

	for _, pid := range ProviderOrder {
		meta := ProviderCatalog[pid]
		configured := false
		masked := ""

		switch {
		case pid == "chatgpt_sub" || pid == "claude_sub" || pid == "antigravity_sub":
			bin := FindSubscriptionBinary(pid, snap.CLIPaths[pid])
			bridged := bridge != nil && bridge.HasCapability(pid)
			configured = bin != "" || bridged
			if bin != "" {
				masked = fmt.Sprintf("本机直连 (%s)", filepath.Base(bin))
			} else if bridged {
				masked = "远程本机桥接已就绪"
			}
		case pid == "manual_relay":
			configured = true
			masked = "复制粘贴接力就绪"
		case pid == "ollama":
			configured = snap.OllamaEnabled
			if configured {
				masked = snap.OllamaBaseURL
			}
		case pid == "custom":
			configured = strings.TrimSpace(snap.CustomBaseURL) != ""
			if snap.Keys["custom"] != "" {
				masked = maskSecret(snap.Keys["custom"])
			} else if configured {
				masked = "免密端点"
			}
		default:
			if snap.Keys[pid] != "" {
				configured = true
				masked = maskSecret(snap.Keys[pid])
			}
		}

		if configured && pid != "manual_relay" {
			anyLive = true
		}

		enList := snap.EnabledModels[pid]
		if enList == nil {
			enList = []string{}
		}
		ftList := snap.FetchedModels[pid]
		if ftList == nil {
			ftList = []string{}
		}
		provStatus[pid] = map[string]any{
			"configured":         configured,
			"masked_key":         masked,
			"protocol":           meta.Protocol,
			"name":               meta.Name,
			"badge":              meta.Badge,
			"recommended_models": meta.RecommendedModels,
			"enabled_models":     enList,
			"fetched_models":     ftList,
		}
	}

	usesManual := false
	for _, seat := range snap.DefaultSeats {
		if seat.Provider == "manual_relay" {
			usesManual = true
		}
	}

	return map[string]any{
		"providers":                 provStatus,
		"any_live_provider":         anyLive || usesManual,
		"effective_live_mode":       (anyLive || usesManual) && !snap.ForceDemoMode,
		"force_demo_mode":           snap.ForceDemoMode,
		"cli_paths":                 snap.CLIPaths,
		"enabled_models":            snap.EnabledModels,
		"fetched_models":            snap.FetchedModels,
		"model_labels":              snap.ModelLabels,
		"custom_base_url":           snap.CustomBaseURL,
		"custom_model_hint":         snap.CustomModelHint,
		"ollama_base_url":           snap.OllamaBaseURL,
		"ollama_enabled":            snap.OllamaEnabled,
		"default_seats":             snap.DefaultSeats,
		"arbiter_provider":          snap.ArbiterProvider,
		"arbiter_model":             snap.ArbiterModel,
		"tools_config":              snap.ToolsConfig,
		"has_external_api_token":    strings.TrimSpace(snap.ExternalAPIToken) != "",
		"external_api_token_masked": maskSecret(snap.ExternalAPIToken),
	}
}

func (s *Storage) UpdateSettings(payload map[string]any, bridge *BridgeHub) map[string]any {
	s.mu.Lock()
	if keysMap, ok := payload["keys"].(map[string]any); ok {
		for pid, rawVal := range keysMap {
			if rawVal == nil {
				continue
			}
			val := strings.TrimSpace(asString(rawVal))
			if val == "" {
				delete(s.settings.Keys, pid)
				s.settings.DisconnectedProviders[pid] = true
			} else {
				s.settings.Keys[pid] = val
				delete(s.settings.DisconnectedProviders, pid)
			}
		}
	}
	if pathsMap, ok := payload["cli_paths"].(map[string]any); ok {
		for sid, rawVal := range pathsMap {
			if rawVal == nil {
				continue
			}
			val := strings.TrimSpace(asString(rawVal))
			if val == "" {
				delete(s.settings.CLIPaths, sid)
			} else {
				s.settings.CLIPaths[sid] = val
			}
		}
	}
	mergeModelListMap := func(field string, dst map[string][]string) {
		if mMap, ok := payload[field].(map[string]any); ok {
			for pid, rawList := range mMap {
				arr, ok := rawList.([]any)
				if !ok {
					continue
				}
				seen := map[string]bool{}
				clean := []string{}
				for _, item := range arr {
					mid := strings.TrimSpace(asString(item))
					if mid != "" && !seen[mid] {
						seen[mid] = true
						clean = append(clean, mid)
					}
				}
				dst[pid] = clean
			}
		}
	}
	mergeModelListMap("enabled_models", s.settings.EnabledModels)
	mergeModelListMap("fetched_models", s.settings.FetchedModels)
	if lblMap, ok := payload["model_labels"].(map[string]any); ok {
		for mid, rawVal := range lblMap {
			k := strings.TrimSpace(mid)
			v := strings.TrimSpace(asString(rawVal))
			if k != "" && v != "" {
				s.settings.ModelLabels[k] = v
			}
		}
	}
	if rawTC, ok := payload["tools_config"]; ok && rawTC != nil {
		if b, err := json.Marshal(rawTC); err == nil {
			parsed := DefaultToolsConfig()
			if json.Unmarshal(b, &parsed) == nil {
				s.settings.ToolsConfig = NormalizeToolsConfig(parsed)
			}
		}
	}
	if v, ok := payload["external_api_token"].(string); ok {
		s.settings.ExternalAPIToken = strings.TrimSpace(v)
	}
	if v, ok := payload["custom_base_url"].(string); ok {
		s.settings.CustomBaseURL = strings.TrimSpace(v)
	}
	if v, ok := payload["custom_model_hint"].(string); ok && v != "" {
		s.settings.CustomModelHint = strings.TrimSpace(v)
	}
	if v, ok := payload["ollama_base_url"].(string); ok && v != "" {
		s.settings.OllamaBaseURL = strings.TrimSpace(v)
	}
	if v, ok := payload["ollama_enabled"].(bool); ok {
		s.settings.OllamaEnabled = v
	}
	if v, ok := payload["force_demo_mode"].(bool); ok {
		s.settings.ForceDemoMode = v
	}
	if v, ok := payload["arbiter_provider"].(string); ok && v != "" {
		s.settings.ArbiterProvider = v
	}
	if v, ok := payload["arbiter_model"].(string); ok && v != "" {
		s.settings.ArbiterModel = v
	}
	if rawSeats, ok := payload["default_seats"]; ok && rawSeats != nil {
		b, err := json.Marshal(rawSeats)
		if err == nil {
			var parsed []SeatConfig
			if json.Unmarshal(b, &parsed) == nil && len(parsed) >= 2 {
				s.settings.DefaultSeats = parsed
			}
		}
	}
	s.saveSettingsToDisk()
	s.mu.Unlock()
	return s.GetPublicSettings(bridge)
}

func utcISO() string {
	return time.Now().UTC().Format("2006-01-02T15:04:05Z")
}

func (s *Storage) CreateSession(question, ctx, mode string, liveMode bool, seats []SeatConfig, parentID string) map[string]any {
	sid := fmt.Sprintf("dec_%d_%s", time.Now().Unix(), randomHex(3))
	now := utcISO()
	firstLine := strings.Split(strings.TrimSpace(question), "\n")[0]
	runes := []rune(firstLine)
	if len(runes) > 56 {
		runes = runes[:56]
	}

	payload := map[string]any{
		"session_id":         sid,
		"title":              string(runes),
		"question":           question,
		"context":            ctx,
		"mode":               mode,
		"status":             "running",
		"live_mode":          liveMode,
		"parent_session_id":  parentID,
		"seats":              seats,
		"aliases":            map[string]string{},
		"proposals":          []any{},
		"peer_reviews":       []any{},
		"initial_scoreboard": nil,
		"rebuttal_rounds":    []any{},
		"final_votes":        []any{},
		"final_scoreboard":   nil,
		"synthesis":          nil,
		"tool_calls":         []any{},
		"metrics": map[string]any{
			"total_tokens":       0,
			"input_tokens":       0,
			"output_tokens":      0,
			"cache_read_tokens":  0,
			"cache_write_tokens": 0,
			"reasoning_tokens":   0,
			"total_calls":        0,
			"estimated_cost_usd": 0.0,
			"estimated_cost_cny": 0.0,
			"api_cost_usd":       0.0,
			"sub_cost_usd":       0.0,
			"duration_sec":       0.0,
			"convergence_curve":  []any{},
		},
		"usage_calls": []any{},
		"created_at": now,
		"updated_at": now,
	}
	s.SaveSession(payload)
	return payload
}

func (s *Storage) sessionPath(sid string) string {
	safe := filepath.Base(sid)
	return filepath.Join(s.sessionsDir, safe+".json")
}

func (s *Storage) SaveSession(payload map[string]any) {
	s.mu.Lock()
	defer s.mu.Unlock()
	sid := asString(payload["session_id"])
	if sid == "" {
		return
	}
	payload["updated_at"] = utcISO()
	b, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		return
	}
	fp := s.sessionPath(sid)
	tmp := fp + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err == nil {
		_ = os.Rename(tmp, fp)
	}
}

func (s *Storage) GetSession(sid string) map[string]any {
	s.mu.RLock()
	defer s.mu.RUnlock()
	raw, err := os.ReadFile(s.sessionPath(sid))
	if err != nil {
		return nil
	}
	var obj map[string]any
	if json.Unmarshal(raw, &obj) != nil {
		return nil
	}
	return obj
}

func (s *Storage) ListSessions(limit int) []map[string]any {
	s.mu.RLock()
	defer s.mu.RUnlock()
	entries, err := os.ReadDir(s.sessionsDir)
	if err != nil {
		return []map[string]any{}
	}
	var list []map[string]any
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".json") {
			continue
		}
		raw, err := os.ReadFile(filepath.Join(s.sessionsDir, e.Name()))
		if err != nil {
			continue
		}
		var obj map[string]any
		if json.Unmarshal(raw, &obj) != nil {
			continue
		}
		cIdx := 0
		kw := 0.0
		if sb, ok := obj["final_scoreboard"].(map[string]any); ok && sb != nil {
			if f, ok := sb["consensus_index"].(float64); ok {
				cIdx = int(f)
			}
			if f, ok := sb["kendalls_w"].(float64); ok {
				kw = f
			}
		} else if sb, ok := obj["initial_scoreboard"].(map[string]any); ok && sb != nil {
			if f, ok := sb["consensus_index"].(float64); ok {
				cIdx = int(f)
			}
			if f, ok := sb["kendalls_w"].(float64); ok {
				kw = f
			}
		}
		var totTokens int
		var estCostUsd, estCostCny float64
		if m, ok := obj["metrics"].(map[string]any); ok && m != nil {
			totTokens = asIntUsage(m["total_tokens"])
			estCostUsd = parseFloatLoose(m["estimated_cost_usd"])
			estCostCny = parseFloatLoose(m["estimated_cost_cny"])
		}
		if estCostUsd == 0 {
			if live, _ := obj["live_mode"].(bool); live {
				calls := ExtractSessionUsageCalls(obj)
				if len(calls) > 0 {
					sum := ComputeSessionCostSummary(calls, FallbackUsdCny)
					if totTokens == 0 {
						totTokens = asIntUsage(sum["total_tokens"])
					}
					estCostUsd = parseFloatLoose(sum["estimated_cost_usd"])
					estCostCny = parseFloatLoose(sum["estimated_cost_cny"])
				}
			}
		}
		list = append(list, map[string]any{
			"session_id":         obj["session_id"],
			"title":              obj["title"],
			"question":           obj["question"],
			"mode":               obj["mode"],
			"status":             obj["status"],
			"live_mode":          obj["live_mode"],
			"consensus_index":    cIdx,
			"kendalls_w":         kw,
			"total_tokens":       totTokens,
			"estimated_cost_usd": estCostUsd,
			"estimated_cost_cny": estCostCny,
			"parent_session_id":  obj["parent_session_id"],
			"created_at":         obj["created_at"],
			"updated_at":         obj["updated_at"],
		})
	}
	sort.Slice(list, func(i, j int) bool {
		return asString(list[i]["created_at"]) > asString(list[j]["created_at"])
	})
	if limit > 0 && len(list) > limit {
		list = list[:limit]
	}
	return list
}

func (s *Storage) LoadAllSessionPayloads() []map[string]any {
	s.mu.RLock()
	defer s.mu.RUnlock()
	entries, err := os.ReadDir(s.sessionsDir)
	if err != nil {
		return []map[string]any{}
	}
	out := make([]map[string]any, 0, len(entries))
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".json") {
			continue
		}
		raw, err := os.ReadFile(filepath.Join(s.sessionsDir, e.Name()))
		if err != nil {
			continue
		}
		var obj map[string]any
		if json.Unmarshal(raw, &obj) == nil && obj != nil {
			out = append(out, obj)
		}
	}
	return out
}

func (s *Storage) DeleteSession(sid string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return os.Remove(s.sessionPath(sid)) == nil
}

func ExportSessionMarkdown(sess map[string]any) string {
	var sb strings.Builder
	title := asString(sess["title"])
	sb.WriteString("# 枢机决策白皮书：" + title + "\n\n")
	sb.WriteString("- **会话 ID**：`" + asString(sess["session_id"]) + "`\n")
	sb.WriteString("- **决策协议**：" + asString(sess["mode"]) + "\n")
	sb.WriteString("- **生成时间**：" + asString(sess["updated_at"]) + "\n")
	if m, ok := sess["metrics"].(map[string]any); ok && m != nil {
		if tok := asIntUsage(m["total_tokens"]); tok > 0 {
			cny := parseFloatLoose(m["estimated_cost_cny"])
			usd := parseFloatLoose(m["estimated_cost_usd"])
			sb.WriteString(fmt.Sprintf("- **Token 消耗与估算费用**：`%d` tokens（估算 ¥%.4f / $%.4f）\n", tok, cny, usd))
		}
	}
	sb.WriteString("\n")
	sb.WriteString("## 一、核心决策命题\n\n" + asString(sess["question"]) + "\n")
	if ctx := asString(sess["context"]); ctx != "" {
		sb.WriteString("\n### 补充背景与约束条件\n\n" + ctx + "\n")
	}
	if syn, ok := sess["synthesis"].(map[string]any); ok && syn != nil {
		sb.WriteString("\n---\n\n## 二、首席枢机裁决官 · 共同最优解（" + asString(syn["arbiter_name"]) + "）\n\n")
		sb.WriteString(asString(syn["content"]) + "\n")
	}
	if props, ok := sess["proposals"].([]any); ok && len(props) > 0 {
		sb.WriteString("\n---\n\n## 三、各席位独立盲评立论\n")
		for _, item := range props {
			if p, ok := item.(map[string]any); ok {
				sb.WriteString(fmt.Sprintf("\n### %s（方案 %s · %s）\n\n%s\n",
					asString(p["display_name"]), asString(p["alias"]), asString(p["stance_name"]), asString(p["content"])))
			}
		}
	}
	if tcs, ok := sess["tool_calls"].([]any); ok && len(tcs) > 0 {
		sb.WriteString("\n---\n\n## 四、工具查证与外部证据记录\n\n")
		for idx, item := range tcs {
			if tc, ok := item.(map[string]any); ok {
				okFlag, _ := tc["ok"].(bool)
				tag := "成功"
				if !okFlag {
					tag = "失败"
				}
				argsB, _ := json.Marshal(tc["arguments"])
				outPrev := strings.ReplaceAll(truncateRunes(asString(tc["output"]), 400), "\n", " ")
				sb.WriteString(fmt.Sprintf("%d. **%s**（%s）调用 `%s` — `%s` · `%vms`\n   - 参数：`%s`\n   - 返回：%s\n",
					idx+1, asString(tc["seat_name"]), asString(tc["phase"]), asString(tc["tool_name"]), tag, tc["latency_ms"], string(argsB), outPrev))
			}
		}
	}
	return sb.String()
}

func firstNonEmpty(vals ...string) string {
	for _, v := range vals {
		if strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
	}
	return ""
}
