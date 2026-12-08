package server

import (
	"context"
	"encoding/json"
	"fmt"
	"io/fs"
	"net/http"
	"os"
	"runtime"
	"strings"
	"sync"
	"time"
)

type AppOptions struct {
	DesktopApp bool
}

type AppServer struct {
	Storage      *Storage
	Bridge       *BridgeHub
	Relay        *ManualRelayBroker
	TokenCost    *TokenCostService
	StaticFS     fs.FS
	BridgeScript string
	DesktopApp   bool
}

func NewAppServer(storage *Storage, staticRoot fs.FS, bridgeScript string) http.Handler {
	return NewAppServerWithOptions(storage, staticRoot, bridgeScript, AppOptions{})
}

func NewAppServerWithOptions(storage *Storage, staticRoot fs.FS, bridgeScript string, opts AppOptions) http.Handler {
	subStatic, err := fs.Sub(staticRoot, "static")
	if err != nil {
		subStatic = staticRoot
	}
	srv := &AppServer{
		Storage:      storage,
		Bridge:       NewBridgeHub(storage.BridgeToken()),
		Relay:        NewManualRelayBroker(),
		TokenCost:    NewTokenCostService(storage.DataDir()),
		StaticFS:     subStatic,
		BridgeScript: bridgeScript,
		DesktopApp:   opts.DesktopApp,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/api/health", srv.handleHealth)
	mux.HandleFunc("/api/catalog", srv.handleCatalog)
	mux.HandleFunc("/api/settings", srv.handleSettings)
	mux.HandleFunc("/api/token-cost/report", srv.handleTokenCostReport)
	mux.HandleFunc("/api/system/pick-file", srv.handlePickFile)
	mux.HandleFunc("/api/subscription/status", srv.handleSubscriptionStatus)
	mux.HandleFunc("/api/subscription/test", srv.handleSubscriptionTest)
	mux.HandleFunc("/api/providers/models", srv.handleProviderModels)
	mux.HandleFunc("/api/providers/test", srv.handleProviderTest)
	mux.HandleFunc("/api/bridge/script", srv.handleBridgeScript)
	mux.HandleFunc("/api/bridge/heartbeat", srv.handleBridgeHeartbeat)
	mux.HandleFunc("/api/bridge/poll", srv.handleBridgePoll)
	mux.HandleFunc("/api/bridge/chunk", srv.handleBridgeChunk)
	mux.HandleFunc("/api/bridge/complete", srv.handleBridgeComplete)
	mux.HandleFunc("/api/deliberate/stream", srv.handleDeliberateStream)
	mux.HandleFunc("/api/relay/", srv.handleRelaySubmit)
	mux.HandleFunc("/api/sessions", srv.handleSessionsList)
	mux.HandleFunc("/api/sessions/", srv.handleSessionDetailOrAction)
	mux.HandleFunc("/api/download/AgoraCouncil.exe", func(w http.ResponseWriter, r *http.Request) {
		if runtime.GOOS != "windows" {
			http.NotFound(w, r)
			return
		}
		exe, err := os.Executable()
		if err != nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Disposition", `attachment; filename="AgoraCouncil.exe"`)
		http.ServeFile(w, r, exe)
	})

	// Static files & SPA root
	fileServer := http.FileServer(http.FS(subStatic))
	mux.Handle("/static/", http.StripPrefix("/static/", fileServer))
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		b, err := fs.ReadFile(subStatic, "index.html")
		if err != nil {
			http.Error(w, "Embedded UI missing", http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = w.Write(b)
	})

	return withCORS(mux)
}

func isAllowedOrigin(origin string) bool {
	if origin == "" {
		return false
	}
	if os.Getenv("AGORA_CORS_ORIGINS") == "*" {
		return true
	}
	low := strings.ToLower(origin)
	return strings.HasPrefix(low, "http://127.0.0.1") ||
		strings.HasPrefix(low, "http://localhost") ||
		strings.HasPrefix(low, "https://127.0.0.1") ||
		strings.HasPrefix(low, "https://localhost")
}

func withCORS(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if os.Getenv("AGORA_CORS_ORIGINS") == "*" {
			w.Header().Set("Access-Control-Allow-Origin", "*")
		} else if isAllowedOrigin(origin) {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Set("Vary", "Origin")
		}
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Bridge-Token")
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func (a *AppServer) handleHealth(w http.ResponseWriter, r *http.Request) {
	pub := a.Storage.GetPublicSettings(a.Bridge)
	writeJSON(w, http.StatusOK, map[string]any{
		"status":                "ok",
		"version":               Version,
		"standalone_exe":        true,
		"desktop_app":           a.DesktopApp,
		"effective_live_mode":   pub["effective_live_mode"],
		"any_live_provider":     pub["any_live_provider"],
		"active_bridge_workers": len(a.Bridge.ActiveWorkers()),
	})
}

func (a *AppServer) handlePickFile(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	var body struct {
		Title string `json:"title"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	picked, cancelled, err := PickLocalExecutableFile(body.Title)
	if err != nil {
		writeJSON(w, http.StatusOK, map[string]any{
			"ok":          false,
			"unsupported": true,
			"detail":      err.Error(),
		})
		return
	}
	if cancelled || strings.TrimSpace(picked) == "" {
		writeJSON(w, http.StatusOK, map[string]any{
			"ok":        false,
			"cancelled": true,
		})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":   true,
		"path": picked,
	})
}

func (a *AppServer) handleCatalog(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"providers": ProviderCatalog,
		"stances":   CognitiveStances,
		"templates": GetLineupTemplates(),
	})
}

func (a *AppServer) handleSettings(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, http.StatusOK, a.Storage.GetPublicSettings(a.Bridge))
	case http.MethodPut:
		var payload map[string]any
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"detail": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, a.Storage.UpdateSettings(payload, a.Bridge))
	default:
		w.WriteHeader(http.StatusMethodNotAllowed)
	}
}

func (a *AppServer) handleSubscriptionStatus(w http.ResponseWriter, r *http.Request) {
	snap := a.Storage.EffectiveSettingsSnapshot()
	subs := DetectLocalSubscriptions(snap.CLIPaths)
	workers := a.Bridge.ActiveWorkers()

	for subID, info := range subs {
		var hosts []string
		for _, wk := range workers {
			caps, _ := wk["capabilities"].(map[string]any)
			if cObj, ok := caps[subID].(map[string]any); ok {
				if inst, _ := cObj["installed"].(bool); inst {
					hosts = append(hosts, asString(wk["hostname"]))
				}
			}
		}
		info["bridged"] = len(hosts) > 0
		info["bridged_hosts"] = hosts
	}

	exePath, _ := os.Executable()
	if exePath == "" {
		exePath = "C:\\path\\to\\AgoraCouncil.exe"
	}
	mcpCfg := map[string]any{
		"mcpServers": map[string]any{
			"agora-council": map[string]any{
				"command": exePath,
				"args":    []string{"--mcp"},
			},
		},
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"subscriptions": subs,
		"bridge": map[string]any{
			"pairing_token":  a.Bridge.Token(),
			"active_workers": workers,
		},
		"mcp_configs": map[string]any{
			"antigravity_and_claude":  mcpCfg,
			"antigravity_config_path": "~/.gemini/config/mcp_config.json",
		},
	})
}

func (a *AppServer) handleSubscriptionTest(w http.ResponseWriter, r *http.Request) {
	var body struct {
		SubID      string `json:"sub_id"`
		BinaryPath string `json:"binary_path"`
		Model      string `json:"model"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	snap := a.Storage.EffectiveSettingsSnapshot()
	bin := firstNonEmpty(body.BinaryPath, snap.CLIPaths[body.SubID])

	if FindSubscriptionBinary(body.SubID, bin) != "" {
		out, lat, errStr := RunSubscriptionCLI(r.Context(), body.SubID, body.Model, "", "请仅回复 OK 两个字母。", bin, nil)
		if errStr != "" {
			writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": errStr, "latency_ms": lat})
			return
		}
		sample := out
		if len(sample) > 40 {
			sample = sample[:40]
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "message": fmt.Sprintf("本机直调成功 (%dms): %s", lat, sample), "latency_ms": lat})
		return
	}
	if a.Bridge.HasCapability(body.SubID) {
		out, lat, errStr := a.Bridge.Dispatch(r.Context(), body.SubID, body.Model, "", "请仅回复 OK 两个字母。", nil)
		if errStr != "" {
			writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": errStr, "latency_ms": lat})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "message": fmt.Sprintf("远程桥接成功 (%dms): %s", lat, out), "latency_ms": lat})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      false,
		"message": fmt.Sprintf("未在本机检出 %s 对应的官方 CLI，请先安装并登录订阅账号。", body.SubID),
	})
}

func (a *AppServer) handleProviderModels(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	var body struct {
		Provider   string `json:"provider"`
		APIKey     string `json:"api_key"`
		BaseURL    string `json:"base_url"`
		BinaryPath string `json:"binary_path"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	snap := a.Storage.EffectiveSettingsSnapshot()
	effKey := firstNonEmpty(body.APIKey, snap.Keys[body.Provider])
	effBin := firstNonEmpty(body.BinaryPath, snap.CLIPaths[body.Provider])
	effURL := strings.TrimSpace(body.BaseURL)
	if effURL == "" {
		if body.Provider == "ollama" {
			effURL = snap.OllamaBaseURL
		} else if body.Provider == "custom" {
			effURL = snap.CustomBaseURL
		}
	}
	res := FetchProviderModels(r.Context(), body.Provider, effKey, effURL, effBin)
	if ok, _ := res["ok"].(bool); ok {
		if mods, ok := res["models"].([]DiscoveredModel); ok && len(mods) > 0 {
			limit := min(len(mods), 400)
			ids := make([]any, 0, limit)
			labels := map[string]any{}
			for i := 0; i < limit; i++ {
				ids = append(ids, mods[i].ID)
				if mods[i].Name != "" && mods[i].Name != mods[i].ID {
					labels[mods[i].ID] = mods[i].Name
				}
			}
			upd := map[string]any{
				"fetched_models": map[string]any{body.Provider: ids},
			}
			if len(labels) > 0 {
				upd["model_labels"] = labels
			}
			a.Storage.UpdateSettings(upd, a.Bridge)
		}
	}
	writeJSON(w, http.StatusOK, res)
}

func (a *AppServer) handleProviderTest(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Provider string `json:"provider"`
		APIKey   string `json:"api_key"`
		Model    string `json:"model"`
		BaseURL  string `json:"base_url"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	if body.Provider == "chatgpt_sub" || body.Provider == "claude_sub" || body.Provider == "antigravity_sub" {
		snap := a.Storage.EffectiveSettingsSnapshot()
		out, lat, errStr := RunSubscriptionCLI(r.Context(), body.Provider, body.Model, "", "请仅回复 OK 两个字母。", snap.CLIPaths[body.Provider], nil)
		if errStr != "" {
			writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": errStr})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "message": fmt.Sprintf("本机订阅正常 (%dms): %s", lat, out)})
		return
	}
	if body.Provider == "manual_relay" {
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "message": "桌面/网页客户端复制粘贴接力随时可用"})
		return
	}

	snap := a.Storage.EffectiveSettingsSnapshot()
	meta := ProviderCatalog[body.Provider]
	effKey := firstNonEmpty(body.APIKey, snap.Keys[body.Provider])
	effURL := strings.TrimRight(firstNonEmpty(body.BaseURL, meta.BaseURL), "/")
	if body.Provider == "ollama" && body.BaseURL == "" {
		effURL = strings.TrimRight(snap.OllamaBaseURL, "/")
	} else if body.Provider == "custom" && body.BaseURL == "" {
		effURL = strings.TrimRight(snap.CustomBaseURL, "/")
	}
	effModel := strings.TrimSpace(body.Model)
	if effModel == "" {
		if en := snap.EnabledModels[body.Provider]; len(en) > 0 {
			effModel = en[0]
		} else if ft := snap.FetchedModels[body.Provider]; len(ft) > 0 {
			effModel = ft[0]
		}
	}
	if effModel == "" {
		disc := FetchProviderModels(r.Context(), body.Provider, effKey, effURL, snap.CLIPaths[body.Provider])
		if ok, _ := disc["ok"].(bool); ok {
			if mods, ok := disc["models"].([]DiscoveredModel); ok && len(mods) > 0 {
				for _, m := range mods {
					if m.IsChat {
						effModel = m.ID
						break
					}
				}
				if effModel == "" {
					effModel = mods[0].ID
				}
			}
		}
	}
	if effModel == "" && len(meta.RecommendedModels) > 0 {
		effModel = meta.RecommendedModels[0]
	}
	if effURL == "" {
		writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": "未提供有效 API Base URL"})
		return
	}
	if meta.RequiresKey && effKey == "" {
		writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": "请先填入对应的 API Key"})
		return
	}

	cctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
	defer cancel()
	res := CallLiveModel(cctx, ResolvedEndpoint{Provider: body.Provider, Model: effModel, Transport: effURL, KeyOrBin: effKey}, "Reply briefly.", "Reply OK.", 0.1, 16, nil, a.Bridge)
	if res.Error != "" {
		writeJSON(w, http.StatusOK, map[string]any{"ok": false, "message": res.Error, "latency_ms": res.LatencyMs})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "message": fmt.Sprintf("连接成功 (%s · %dms)", effModel, res.LatencyMs), "latency_ms": res.LatencyMs})
}

func (a *AppServer) checkBridgeAuth(w http.ResponseWriter, r *http.Request) bool {
	if !a.Bridge.VerifyToken(r.Header.Get("X-Bridge-Token")) {
		writeJSON(w, http.StatusUnauthorized, map[string]any{"detail": "Invalid X-Bridge-Token"})
		return false
	}
	return true
}

func (a *AppServer) handleBridgeScript(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/x-python; charset=utf-8")
	w.Header().Set("Content-Disposition", `attachment; filename="agora_local_bridge.py"`)
	_, _ = w.Write([]byte(a.BridgeScript))
}

func (a *AppServer) handleBridgeHeartbeat(w http.ResponseWriter, r *http.Request) {
	if !a.checkBridgeAuth(w, r) {
		return
	}
	var body struct {
		WorkerID     string         `json:"worker_id"`
		Hostname     string         `json:"hostname"`
		Capabilities map[string]any `json:"capabilities"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	a.Bridge.RegisterHeartbeat(body.WorkerID, body.Hostname, body.Capabilities)
	writeJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func (a *AppServer) handleBridgePoll(w http.ResponseWriter, r *http.Request) {
	if !a.checkBridgeAuth(w, r) {
		return
	}
	task := a.Bridge.PollNext(20 * time.Second)
	writeJSON(w, http.StatusOK, map[string]any{"task": task})
}

func (a *AppServer) handleBridgeChunk(w http.ResponseWriter, r *http.Request) {
	if !a.checkBridgeAuth(w, r) {
		return
	}
	var body struct {
		TaskID string `json:"task_id"`
		Delta  string `json:"delta"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	a.Bridge.PushChunk(body.TaskID, body.Delta)
	writeJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func (a *AppServer) handleBridgeComplete(w http.ResponseWriter, r *http.Request) {
	if !a.checkBridgeAuth(w, r) {
		return
	}
	var body struct {
		TaskID  string `json:"task_id"`
		Content string `json:"content"`
		Error   string `json:"error"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	a.Bridge.Complete(body.TaskID, body.Content, body.Error)
	writeJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func (a *AppServer) handleRelaySubmit(w http.ResponseWriter, r *http.Request) {
	// POST /api/relay/{relay_id}/submit
	trimmed := strings.TrimPrefix(r.URL.Path, "/api/relay/")
	parts := strings.Split(trimmed, "/")
	if len(parts) < 2 || parts[1] != "submit" {
		http.NotFound(w, r)
		return
	}
	var body struct {
		Content         string `json:"content"`
		UseDemoFallback bool   `json:"use_demo_fallback"`
	}
	_ = json.NewDecoder(r.Body).Decode(&body)
	if !a.Relay.Submit(parts[0], body.Content, body.UseDemoFallback) {
		writeJSON(w, http.StatusNotFound, map[string]any{"detail": "接力请求不存在或已完成"})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "relay_id": parts[0]})
}

func (a *AppServer) streamSSE(w http.ResponseWriter, r *http.Request, req DeliberationRequest, prior map[string]any) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		http.Error(w, "Streaming unsupported", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")

	var writeMu sync.Mutex
	writeRaw := func(frame string) {
		writeMu.Lock()
		defer writeMu.Unlock()
		if r.Context().Err() != nil {
			return
		}
		_, _ = fmt.Fprint(w, frame)
		flusher.Flush()
	}

	doneCh := make(chan struct{})
	go func() {
		ticker := time.NewTicker(10 * time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-doneCh:
				return
			case <-r.Context().Done():
				return
			case <-ticker.C:
				writeRaw(": keepalive\n\n")
			}
		}
	}()

	RunDeliberation(r.Context(), req, a.Storage, prior, a.Bridge, a.Relay, func(ev map[string]any) {
		b, err := json.Marshal(ev)
		if err == nil {
			writeRaw("data: " + string(b) + "\n\n")
		}
	})
	close(doneCh)
	writeRaw("data: [DONE]\n\n")
}

func (a *AppServer) handleDeliberateStream(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	var req DeliberationRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || strings.TrimSpace(req.Question) == "" {
		writeJSON(w, http.StatusBadRequest, map[string]any{"detail": "无效的决策命题请求"})
		return
	}
	var prior map[string]any
	if req.ParentSessionID != "" {
		prior = a.Storage.GetSession(req.ParentSessionID)
	}
	a.streamSSE(w, r, req, prior)
}

func (a *AppServer) handleSessionsList(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{"sessions": a.Storage.ListSessions(50)})
}

func (a *AppServer) handleSessionDetailOrAction(w http.ResponseWriter, r *http.Request) {
	rest := strings.TrimPrefix(r.URL.Path, "/api/sessions/")
	if strings.HasSuffix(rest, "/followup/stream") {
		sid := strings.TrimSuffix(rest, "/followup/stream")
		prior := a.Storage.GetSession(sid)
		if prior == nil {
			writeJSON(w, http.StatusNotFound, map[string]any{"detail": "原会话不存在"})
			return
		}
		var freq FollowUpRequest
		_ = json.NewDecoder(r.Body).Decode(&freq)
		var seats []SeatConfig
		if rawSeats, ok := prior["seats"]; ok {
			b, _ := json.Marshal(rawSeats)
			_ = json.Unmarshal(b, &seats)
		}
		dReq := DeliberationRequest{
			Question:        "【基于前序决策追加约束】" + freq.Constraint,
			Context:         asString(prior["context"]),
			Mode:            firstNonEmpty(freq.Mode, "deep_debate"),
			RebuttalRounds:  maxInt(1, freq.RebuttalRounds),
			Seats:           seats,
			ParentSessionID: sid,
		}
		a.streamSSE(w, r, dReq, prior)
		return
	}

	if strings.HasSuffix(rest, "/export.md") {
		sid := strings.TrimSuffix(rest, "/export.md")
		sess := a.Storage.GetSession(sid)
		if sess == nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "text/markdown; charset=utf-8")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s_dossier.md"`, sid))
		_, _ = w.Write([]byte(ExportSessionMarkdown(sess)))
		return
	}

	if strings.HasSuffix(rest, "/export.json") {
		sid := strings.TrimSuffix(rest, "/export.json")
		sess := a.Storage.GetSession(sid)
		if sess == nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s_audit.json"`, sid))
		b, _ := json.MarshalIndent(sess, "", "  ")
		_, _ = w.Write(b)
		return
	}

	sid := strings.Trim(rest, "/")
	switch r.Method {
	case http.MethodGet:
		sess := a.Storage.GetSession(sid)
		if sess == nil {
			writeJSON(w, http.StatusNotFound, map[string]any{"detail": "会话不存在"})
			return
		}
		writeJSON(w, http.StatusOK, sess)
	case http.MethodDelete:
		if !a.Storage.DeleteSession(sid) {
			writeJSON(w, http.StatusNotFound, map[string]any{"detail": "会话不存在"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"deleted": true, "session_id": sid})
	default:
		w.WriteHeader(http.StatusMethodNotAllowed)
	}
}
