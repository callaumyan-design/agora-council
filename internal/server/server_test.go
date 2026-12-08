package server_test

import (
	"bytes"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	agoracouncil "agora-council"
	"agora-council/internal/server"
)

func TestScoringAndOptionExtraction(t *testing.T) {
	_, optA, optB, _ := server.ExtractTopicAndOptions(
		"初创团队做企业级 AI 产品，应优先切入高客单价私有化部署大客户，还是坚持公有云标准化 PLG 订阅？", "",
	)
	if optA != "切入高客单价私有化部署大客户" {
		t.Fatalf("unexpected optA: %s", optA)
	}
	if optB != "坚持公有云标准化 PLG 订阅" {
		t.Fatalf("unexpected optB: %s", optB)
	}

	aliases := []string{"Alpha", "Beta", "Gamma", "Delta"}
	meta := map[string]server.SeatConfig{
		"Alpha": {SeatID: "s1", DisplayName: "A"},
		"Beta":  {SeatID: "s2", DisplayName: "B"},
		"Gamma": {SeatID: "s3", DisplayName: "C"},
		"Delta": {SeatID: "s4", DisplayName: "D"},
	}

	uni := [][]string{aliases, aliases, aliases, aliases}
	sb := server.ComputeConsensusScoreboard(aliases, meta, uni, nil)
	if sb.KendallsW != 1.0 || sb.ConsensusIndex != 100 {
		t.Fatalf("expected W=1.0, idx=100, got W=%v, idx=%v", sb.KendallsW, sb.ConsensusIndex)
	}

	cyclic := [][]string{
		{"Alpha", "Beta", "Gamma", "Delta"},
		{"Beta", "Gamma", "Delta", "Alpha"},
		{"Gamma", "Delta", "Alpha", "Beta"},
		{"Delta", "Alpha", "Beta", "Gamma"},
	}
	sbDiv := server.ComputeConsensusScoreboard(aliases, meta, cyclic, nil)
	if sbDiv.KendallsW != 0.0 {
		t.Fatalf("expected W=0.0, got %v", sbDiv.KendallsW)
	}
}

func TestStandaloneServerEndToEnd(t *testing.T) {
	st, err := server.NewStorage(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	handler := server.NewAppServer(st, agoracouncil.EmbeddedStatic, agoracouncil.EmbeddedBridgeScript)
	ts := httptest.NewServer(handler)
	defer ts.Close()

	// 1. Embedded index.html & health v2.2.0
	resIdx, err := http.Get(ts.URL + "/")
	if err != nil || resIdx.StatusCode != 200 {
		t.Fatalf("index page failed: %v", err)
	}
	idxBytes, _ := io.ReadAll(resIdx.Body)
	resIdx.Body.Close()
	if !strings.Contains(string(idxBytes), "枢机 · Agora") {
		t.Fatalf("embedded index.html missing expected title")
	}

	resHealth, err := http.Get(ts.URL + "/api/health")
	if err != nil || resHealth.StatusCode != 200 {
		t.Fatalf("health failed: %v", err)
	}
	var healthObj map[string]any
	_ = json.NewDecoder(resHealth.Body).Decode(&healthObj)
	resHealth.Body.Close()
	if healthObj["version"] != "2.6.0" {
		t.Fatalf("expected version 2.6.0, got %v", healthObj["version"])
	}
	if _, ok := healthObj["desktop_app"]; !ok {
		t.Fatalf("health response missing desktop_app field")
	}

	// Verify GET /api/system/pick-file rejects non-POST with 405
	resPickGet, err := http.Get(ts.URL + "/api/system/pick-file")
	if err != nil || resPickGet.StatusCode != http.StatusMethodNotAllowed {
		t.Fatalf("expected 405 for GET /api/system/pick-file, got %v", resPickGet)
	}
	resPickGet.Body.Close()

	// 2. Masked API key safety
	secret := "sk-win-exe-secret-8899"
	putBody, _ := json.Marshal(map[string]any{
		"keys":            map[string]string{"deepseek": secret},
		"force_demo_mode": true,
	})
	reqPut, _ := http.NewRequest(http.MethodPut, ts.URL+"/api/settings", bytes.NewReader(putBody))
	resPut, err := http.DefaultClient.Do(reqPut)
	if err != nil || resPut.StatusCode != 200 {
		t.Fatalf("PUT settings failed: %v", err)
	}
	putRespBytes, _ := io.ReadAll(resPut.Body)
	resPut.Body.Close()
	if strings.Contains(string(putRespBytes), secret) {
		t.Fatalf("plaintext secret leaked in settings response!")
	}

	// 3. Full 5-phase SSE Deliberation Stream with Auto Role Assignment
	delibBody, _ := json.Marshal(map[string]any{
		"question":          "初创公司应该优先切入私有化大客户，还是坚持公有云 PLG 订阅？",
		"context":           "9人团队，14个月现金流",
		"mode":              "deep_debate",
		"rebuttal_rounds":   2,
		"auto_assign_roles": true,
	})
	resStream, err := http.Post(ts.URL+"/api/deliberate/stream", "application/json", bytes.NewReader(delibBody))
	if err != nil || resStream.StatusCode != 200 {
		t.Fatalf("SSE stream failed: %v", err)
	}
	streamBytes, _ := io.ReadAll(resStream.Body)
	resStream.Body.Close()
	streamTxt := string(streamBytes)
	if !strings.Contains(streamTxt, `"type":"roles_assigned"`) || !strings.Contains(streamTxt, `"type":"synthesis_ready"`) || !strings.Contains(streamTxt, "data: [DONE]") {
		t.Fatalf("SSE stream incomplete: %s", streamTxt[:min(400, len(streamTxt))])
	}

	// 4. Verify saved session & Markdown export
	resList, _ := http.Get(ts.URL + "/api/sessions")
	var listObj struct {
		Sessions []map[string]any `json:"sessions"`
	}
	_ = json.NewDecoder(resList.Body).Decode(&listObj)
	resList.Body.Close()
	if len(listObj.Sessions) != 1 {
		t.Fatalf("expected 1 saved session, got %d", len(listObj.Sessions))
	}
	sid, _ := listObj.Sessions[0]["session_id"].(string)

	resMD, _ := http.Get(ts.URL + "/api/sessions/" + sid + "/export.md")
	mdBytes, _ := io.ReadAll(resMD.Body)
	resMD.Body.Close()
	if !strings.Contains(string(mdBytes), "枢机决策白皮书") {
		t.Fatalf("markdown export missing header")
	}

	// 5. Verify live /api/providers/models discovery & enabled_models activation
	mockAPI := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasSuffix(r.URL.Path, "/models") {
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"data":[{"id":"gpt-5.2","created":1760000000},{"id":"text-embedding-3-large","created":1750000000},{"id":"claude-sonnet-4-6","created":1770000000}]}`))
			return
		}
		http.NotFound(w, r)
	}))
	defer mockAPI.Close()

	fetchBody, _ := json.Marshal(map[string]any{
		"provider": "custom",
		"base_url": mockAPI.URL + "/v1",
	})
	resMod, err := http.Post(ts.URL+"/api/providers/models", "application/json", bytes.NewReader(fetchBody))
	if err != nil || resMod.StatusCode != 200 {
		t.Fatalf("POST /api/providers/models failed: %v", err)
	}
	var modObj struct {
		OK     bool                     `json:"ok"`
		Models []server.DiscoveredModel `json:"models"`
	}
	_ = json.NewDecoder(resMod.Body).Decode(&modObj)
	resMod.Body.Close()
	if !modObj.OK || len(modObj.Models) != 3 {
		t.Fatalf("expected 3 discovered models, got ok=%v count=%d", modObj.OK, len(modObj.Models))
	}
	for _, m := range modObj.Models {
		if m.ID == "text-embedding-3-large" && m.IsChat {
			t.Fatalf("expected embedding model to have is_chat=false")
		}
	}

	enBody, _ := json.Marshal(map[string]any{
		"custom_base_url": mockAPI.URL + "/v1",
		"enabled_models":  map[string][]string{"custom": {"gpt-5.2", "claude-sonnet-4-6"}},
	})
	reqEn, _ := http.NewRequest(http.MethodPut, ts.URL+"/api/settings", bytes.NewReader(enBody))
	resEn, err := http.DefaultClient.Do(reqEn)
	if err != nil || resEn.StatusCode != 200 {
		t.Fatalf("PUT enabled_models failed: %v", err)
	}
	var enResp map[string]any
	_ = json.NewDecoder(resEn.Body).Decode(&enResp)
	resEn.Body.Close()
	enMap, _ := enResp["enabled_models"].(map[string]any)
	customEn, _ := enMap["custom"].([]any)
	if len(customEn) != 2 {
		t.Fatalf("expected 2 enabled custom models, got %v", customEn)
	}

	// 6. Verify Codex local models_cache.json discovery
	codexDir := t.TempDir()
	_ = os.WriteFile(
		filepath.Join(codexDir, "models_cache.json"),
		[]byte(`{"models":[{"slug":"gpt-6.2-sol","display_name":"GPT-6.2-Sol","visibility":"list","priority":1},{"slug":"gpt-reserve","display_name":"GPT-Reserve","visibility":"hide","priority":2}]}`),
		0o600,
	)
	t.Setenv("CODEX_HOME", codexDir)
	codexBody, _ := json.Marshal(map[string]any{"provider": "chatgpt_sub"})
	resCodex, err := http.Post(ts.URL+"/api/providers/models", "application/json", bytes.NewReader(codexBody))
	if err != nil || resCodex.StatusCode != 200 {
		t.Fatalf("POST /api/providers/models chatgpt_sub failed: %v", err)
	}
	var codexObj struct {
		OK     bool                     `json:"ok"`
		Source string                   `json:"source"`
		Models []server.DiscoveredModel `json:"models"`
	}
	_ = json.NewDecoder(resCodex.Body).Decode(&codexObj)
	resCodex.Body.Close()
	if !codexObj.OK || codexObj.Source != "codex_cache" || len(codexObj.Models) < 2 {
		t.Fatalf("expected codex_cache models, got %+v", codexObj)
	}

	// 7. Verify live model failure NEVER injects fake demo prose (honest error surfaced instead)
	failAPI := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "upstream gateway error", http.StatusBadGateway)
	}))
	defer failAPI.Close()

	liveSetBody, _ := json.Marshal(map[string]any{
		"force_demo_mode": false,
		"custom_base_url": failAPI.URL + "/v1",
	})
	reqLiveSet, _ := http.NewRequest(http.MethodPut, ts.URL+"/api/settings", bytes.NewReader(liveSetBody))
	resLiveSet, err := http.DefaultClient.Do(reqLiveSet)
	if err != nil || resLiveSet.StatusCode != 200 {
		t.Fatalf("PUT live settings failed: %v", err)
	}
	resLiveSet.Body.Close()

	liveDelibBody, _ := json.Marshal(map[string]any{
		"question": "硕士毕业应该读博还是尽快工作？",
		"mode":     "fast_council",
		"seats": []map[string]any{
			{"seat_id": "s1", "display_name": "M1", "provider": "custom", "model": "m1", "stance_id": "first_principles"},
			{"seat_id": "s2", "display_name": "M2", "provider": "custom", "model": "m2", "stance_id": "devils_advocate"},
		},
	})
	resFailStream, err := http.Post(ts.URL+"/api/deliberate/stream", "application/json", bytes.NewReader(liveDelibBody))
	if err != nil || resFailStream.StatusCode != 200 {
		t.Fatalf("live fail SSE stream failed: %v", err)
	}
	failStreamBytes, _ := io.ReadAll(resFailStream.Body)
	resFailStream.Body.Close()
	failTxt := string(failStreamBytes)
	if !strings.Contains(failTxt, `"failed":true`) {
		t.Fatalf("expected honest failed:true marker on failed live model, got: %s", failTxt[:min(500, len(failTxt))])
	}
	if strings.Contains(failTxt, "杠铃策略") || strings.Contains(failTxt, "唯一直接负责人") {
		t.Fatalf("live failure polluted output with fake demo prose!")
	}
}

func TestTokenCostPricingAndReport(t *testing.T) {
	t.Setenv("AGORA_DISABLE_EXTERNAL_FX", "1")

	// 1. CNY-native exactness across varying FX rates
	for _, fx := range []float64{6.8, 7.1, 7.4} {
		p := server.ResolveModelPrice("qwen", "qwen4-max", fx)
		if !p.Priced || p.NativeCurrency != "CNY" {
			t.Fatalf("expected CNY-native qwen4-max, got %+v", p)
		}
		usd := server.ComputeCallCostUSD(server.UsageCallRecord{
			Input: 1_000_000, Output: 1_000_000, CacheRead: 1_000_000,
		}, p)
		if math.Abs(usd*fx-12.24) > 1e-6 {
			t.Fatalf("expected exact 12.24 CNY round-trip at fx=%v, got %v", fx, usd*fx)
		}
	}

	// 2. HTTP /api/token-cost/report over mixed demo, new usage_calls, and legacy live sessions
	st, err := server.NewStorage(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	nowMs := time.Now().UnixMilli()

	// Demo session (must be excluded)
	demoSess := st.CreateSession("演示议题", "", "fast_council", false, server.DefaultSeats(), "")
	demoSess["usage_calls"] = []any{
		map[string]any{"ts_ms": nowMs, "provider": "demo", "model": "sandbox-a", "billing_mode": "demo", "input": 5000, "output": 5000, "total": 10000},
	}
	st.SaveSession(demoSess)

	// New v2.5.0 live session with API + subscription + multi-route
	liveSess := st.CreateSession("真实议题", "", "fast_council", true, server.DefaultSeats(), "")
	liveSess["usage_calls"] = []any{
		map[string]any{"ts_ms": nowMs, "phase": "propose", "provider": "qwen", "model": "qwen4-max", "billing_mode": "api", "input": 1000, "output": 2000, "cache_read": 500, "cache_write": 0, "reasoning": 800, "total": 3500, "exact": true},
		map[string]any{"ts_ms": nowMs, "phase": "critique", "provider": "openrouter", "model": "qwen/qwen4-max", "billing_mode": "api", "input": 500, "output": 500, "total": 1000, "exact": true},
		map[string]any{"ts_ms": nowMs, "phase": "propose", "provider": "chatgpt_sub", "model": "gpt-6.2-sol", "billing_mode": "subscription", "input": 2000, "output": 1000, "total": 3000, "exact": false},
	}
	st.SaveSession(liveSess)

	// Legacy v2.4.1 live session (no usage_calls)
	legSess := st.CreateSession("历史买房首付问题", "预算30万", "fast_council", true, server.DefaultSeats(), "")
	delete(legSess, "usage_calls")
	legSess["proposals"] = []any{
		map[string]any{"seat_id": "seat_1", "provider": "deepseek", "model": "deepseek-chat", "content": "建议以两年期大额存单为主，严控本金波动。", "tokens": 800},
	}
	st.SaveSession(legSess)

	handler := server.NewAppServer(st, agoracouncil.EmbeddedStatic, agoracouncil.EmbeddedBridgeScript)
	ts := httptest.NewServer(handler)
	defer ts.Close()

	resp, err := http.Get(ts.URL + "/api/token-cost/report?days=30")
	if err != nil || resp.StatusCode != 200 {
		t.Fatalf("GET /api/token-cost/report failed: %v", err)
	}
	defer resp.Body.Close()

	var doc struct {
		Usage struct {
			Available bool `json:"available"`
			Total     struct {
				Input      int     `json:"input"`
				Output     int     `json:"output"`
				CacheRead  int     `json:"cacheRead"`
				CacheWrite int     `json:"cacheWrite"`
				Reasoning  int     `json:"reasoning"`
				Total      int     `json:"total"`
				Calls      int     `json:"calls"`
				APICost    float64 `json:"apiCost"`
				SubCost    float64 `json:"subCost"`
				Cost       float64 `json:"cost"`
			} `json:"total"`
			Models []struct {
				Label  string   `json:"label"`
				Routes []string `json:"routes"`
			} `json:"models"`
			Days  []struct{ Total int `json:"total"` } `json:"days"`
			Hours []struct{ Total int `json:"total"` } `json:"hours"`
		} `json:"usage"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&doc); err != nil {
		t.Fatalf("decode report failed: %v", err)
	}
	tot := doc.Usage.Total
	if !doc.Usage.Available || tot.Calls != 4 {
		t.Fatalf("expected 4 real calls (3 new + 1 legacy, demo excluded), got %+v", tot)
	}
	if tot.Total != tot.Input+tot.Output+tot.CacheRead+tot.CacheWrite {
		t.Fatalf("4-bucket invariant broken: %+v", tot)
	}
	if tot.Reasoning != 800 || tot.APICost <= 0 || tot.SubCost <= 0 {
		t.Fatalf("unexpected reasoning/api/sub split: %+v", tot)
	}
	if math.Abs((tot.APICost+tot.SubCost)-tot.Cost) > 1e-9 {
		t.Fatalf("apiCost+subCost != cost: %+v", tot)
	}
	foundMerged := false
	for _, m := range doc.Usage.Models {
		if m.Label == "qwen4-max" && len(m.Routes) == 2 {
			foundMerged = true
		}
	}
	if !foundMerged {
		t.Fatalf("expected qwen4-max merged across 2 routes, got %+v", doc.Usage.Models)
	}
	hSum := 0
	for _, h := range doc.Usage.Hours {
		hSum += h.Total
	}
	if hSum != tot.Total {
		t.Fatalf("hourly sum %d != total %d", hSum, tot.Total)
	}
}
