package server

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	PricesAsOf      = "2026-12-08"
	DefaultCostDays = 30
	MaxCostDays     = 365
	FallbackUsdCny  = 7.1
	RateCacheTTLMs  = 24 * 60 * 60 * 1000
	BalanceCacheTTL = 2 * time.Minute
)

// UsageCallRecord captures a single model invocation's disjoint 4-bucket token accounting.
// Total = Input + Output + CacheRead + CacheWrite. Reasoning is informational (already inside Output).
type UsageCallRecord struct {
	TsMs        int64  `json:"ts_ms"`
	Phase       string `json:"phase"`
	SeatID      string `json:"seat_id"`
	Provider    string `json:"provider"`
	Model       string `json:"model"`
	BillingMode string `json:"billing_mode"`
	Input       int    `json:"input"`
	Output      int    `json:"output"`
	CacheRead   int    `json:"cache_read"`
	CacheWrite  int    `json:"cache_write"`
	Reasoning   int    `json:"reasoning"`
	Total       int    `json:"total"`
	Exact       bool   `json:"exact"`
}

// ClassifyBillingMode maps a provider ID to its billing category.
func ClassifyBillingMode(provider string) string {
	switch strings.ToLower(strings.TrimSpace(provider)) {
	case "demo", "error", "":
		return "demo"
	case "ollama":
		return "local_free"
	case "chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay":
		return "subscription"
	default:
		return "api"
	}
}

type priceRuleDef struct {
	match          string
	label          string
	nativeCurrency string // "USD" or "CNY"
	input          float64
	output         float64
	cacheRead      float64
	cacheWrite     float64
}

// ResolvedPrice holds USD-per-1M rates (with CNY-native rules converted by the active usdToCny rate).
type ResolvedPrice struct {
	Label          string
	Priced         bool
	NativeCurrency string
	InputPerM      float64
	OutputPerM     float64
	CacheReadPerM  float64
	CacheWritePerM float64
}

func usdPriceRule(match, label string, in, out, cr, cw float64) priceRuleDef {
	return priceRuleDef{
		match:          match,
		label:          label,
		nativeCurrency: "USD",
		input:          in,
		output:         out,
		cacheRead:      cr,
		cacheWrite:     cw,
	}
}

func cnyPriceRule(match, label string, in, out, cr, cw float64) priceRuleDef {
	return priceRuleDef{
		match:          match,
		label:          label,
		nativeCurrency: "CNY",
		input:          in,
		output:         out,
		cacheRead:      cr,
		cacheWrite:     cw,
	}
}

// Ordered price book: specific model substrings must precede broader prefixes.
var priceRules = []priceRuleDef{
	// OpenAI / Codex 2025-2026
	usdPriceRule("gpt-6.2-astra", "gpt-6.2-astra", 10, 50, 1.0, 0),
	usdPriceRule("gpt-6.1-astra", "gpt-6.1-astra", 10, 50, 1.0, 0),
	usdPriceRule("gpt-6-astra", "gpt-6-astra", 10, 50, 1.0, 0),
	usdPriceRule("gpt-6.2-sol", "gpt-6.2-sol", 2.0, 10.0, 0.20, 0),
	usdPriceRule("gpt-6.1-sol", "gpt-6.1-sol", 2.0, 10.0, 0.20, 0),
	usdPriceRule("gpt-6-sol", "gpt-6-sol", 2.0, 10.0, 0.20, 0),
	usdPriceRule("gpt-6.1-terra", "gpt-6.1-terra", 2.5, 12.0, 0.25, 0),
	usdPriceRule("gpt-6-terra", "gpt-6-terra", 2.5, 12.0, 0.25, 0),
	usdPriceRule("gpt-5.6-terra", "gpt-5.6-terra", 2.5, 12.0, 0.25, 0),
	usdPriceRule("gpt-6-luna", "gpt-6-luna", 0.15, 0.60, 0.015, 0),
	usdPriceRule("gpt-5-luna", "gpt-5-luna", 0.15, 0.60, 0.015, 0),
	usdPriceRule("gpt-5.4-pro", "gpt-5.4-pro", 30, 180, 3.0, 0),
	usdPriceRule("gpt-5.4-mini", "gpt-5.4-mini", 0.75, 4.50, 0.075, 0),
	usdPriceRule("gpt-5.4-nano", "gpt-5.4-nano", 0.20, 1.25, 0.02, 0),
	usdPriceRule("gpt-5.4", "gpt-5.4", 2.50, 15.0, 0.25, 0),
	usdPriceRule("gpt-5.3-codex", "gpt-5.3-codex", 1.75, 14.0, 0.175, 0),
	usdPriceRule("gpt-5.2-codex", "gpt-5.2-codex", 1.75, 14.0, 0.175, 0),
	usdPriceRule("gpt-5.2-pro", "gpt-5.2-pro", 21, 168, 2.1, 0),
	usdPriceRule("gpt-5.2", "gpt-5.2", 1.75, 14.0, 0.175, 0),
	usdPriceRule("gpt-5.1", "gpt-5.1", 1.75, 14.0, 0.175, 0),
	usdPriceRule("gpt-5-pro", "gpt-5-pro", 15, 120, 1.5, 0),
	usdPriceRule("gpt-5-mini", "gpt-5-mini", 0.25, 2.0, 0.025, 0),
	usdPriceRule("gpt-5-nano", "gpt-5-nano", 0.05, 0.40, 0.005, 0),
	usdPriceRule("gpt-5", "gpt-5", 1.25, 10.0, 0.125, 0),
	usdPriceRule("gpt-4.1-mini", "gpt-4.1-mini", 0.40, 1.60, 0.10, 0),
	usdPriceRule("gpt-4.1-nano", "gpt-4.1-nano", 0.10, 0.40, 0.025, 0),
	usdPriceRule("gpt-4.1", "gpt-4.1", 2.0, 8.0, 0.50, 0),
	usdPriceRule("gpt-4o-mini", "gpt-4o-mini", 0.15, 0.60, 0.075, 0),
	usdPriceRule("gpt-4o", "gpt-4o", 2.50, 10.0, 1.25, 0),
	usdPriceRule("o3-pro", "o3-pro", 20, 80, 0, 0),
	usdPriceRule("o3-mini", "o3-mini", 1.10, 4.40, 0.55, 0),
	usdPriceRule("o3", "o3", 2.0, 8.0, 0.50, 0),
	usdPriceRule("o4-mini", "o4-mini", 1.10, 4.40, 0.275, 0),
	usdPriceRule("o1", "o1", 15, 60, 7.50, 0),

	// Anthropic Claude
	usdPriceRule("claude-opus-5", "claude-opus-5.5", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-5-5-opus", "claude-opus-5.5", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-opus-4-6", "claude-opus-4.6", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-opus-4.6", "claude-opus-4.6", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-opus-4-5", "claude-opus-4.5", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-opus-4", "claude-opus-4", 15, 75, 1.50, 18.75),
	usdPriceRule("claude-sonnet-5", "claude-sonnet-5.5", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-5-5-sonnet", "claude-sonnet-5.5", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-sonnet-4", "claude-sonnet-4", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-3-7-sonnet", "claude-3.7-sonnet", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-3-5-sonnet", "claude-3.5-sonnet", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-haiku-5", "claude-haiku-5.5", 1.0, 5.0, 0.10, 1.25),
	usdPriceRule("claude-5-5-haiku", "claude-haiku-5.5", 1.0, 5.0, 0.10, 1.25),
	usdPriceRule("claude-haiku-4", "claude-haiku-4.5", 1.0, 5.0, 0.10, 1.25),
	usdPriceRule("claude-3-5-haiku", "claude-3.5-haiku", 0.80, 4.0, 0.08, 1.0),
	usdPriceRule("claude-opus", "claude-opus", 5, 25, 0.50, 6.25),
	usdPriceRule("claude-sonnet", "claude-sonnet", 3, 15, 0.30, 3.75),
	usdPriceRule("claude-haiku", "claude-haiku", 1.0, 5.0, 0.10, 1.25),

	// Google Gemini / Antigravity
	usdPriceRule("gemini-4-neon", "gemini-4-neon", 2.50, 15.0, 0.25, 0),
	usdPriceRule("gemini-4-carbon", "gemini-4-carbon", 1.25, 10.0, 0.125, 0),
	usdPriceRule("gemini-4-hydrogen", "gemini-4-hydrogen", 0.30, 2.50, 0.03, 0),
	usdPriceRule("gemini-pro-orchestrator", "gemini-pro-orchestrator", 2.0, 12.0, 0.20, 0),
	usdPriceRule("gemini-3.1-pro", "gemini-3.1-pro", 2.0, 12.0, 0.20, 0),
	usdPriceRule("gemini-3-pro", "gemini-3-pro", 2.0, 12.0, 0.20, 0),
	usdPriceRule("gemini-3.1-flash-lite", "gemini-3.1-flash-lite", 0.25, 1.50, 0.025, 0),
	usdPriceRule("gemini-3-flash", "gemini-3-flash", 0.50, 3.0, 0.05, 0),
	usdPriceRule("gemini-2.5-pro", "gemini-2.5-pro", 1.25, 10.0, 0.125, 0),
	usdPriceRule("gemini-2.5-flash-lite", "gemini-2.5-flash-lite", 0.10, 0.40, 0.01, 0),
	usdPriceRule("gemini-2.5-flash", "gemini-2.5-flash", 0.30, 2.50, 0.03, 0),
	usdPriceRule("gemini-2.0-flash", "gemini-2.0-flash", 0.10, 0.40, 0.025, 0),

	// Qwen / DashScope (CNY-native)
	cnyPriceRule("qwen4-max", "qwen4-max", 2.4, 9.6, 0.24, 0),
	cnyPriceRule("qwen3-max", "qwen3-max", 2.4, 9.6, 0.24, 0),
	cnyPriceRule("qwen-max", "qwen-max", 2.4, 9.6, 0.24, 0),
	cnyPriceRule("qwen4-plus", "qwen4-plus", 0.8, 2.0, 0.08, 0),
	cnyPriceRule("qwen3.5-plus", "qwen3.5-plus", 0.8, 2.0, 0.08, 0),
	cnyPriceRule("qwen3-plus", "qwen3-plus", 0.8, 2.0, 0.08, 0),
	cnyPriceRule("qwen-plus", "qwen-plus", 0.8, 2.0, 0.08, 0),
	cnyPriceRule("qwen-flash", "qwen-flash", 0.3, 0.6, 0.03, 0),
	cnyPriceRule("qwen3-flash", "qwen3-flash", 0.3, 0.6, 0.03, 0),
	cnyPriceRule("qwen-turbo", "qwen-turbo", 0.3, 0.6, 0.03, 0),
	cnyPriceRule("qwq", "qwq", 2.0, 6.0, 0.20, 0),
	cnyPriceRule("qwen3-235b", "qwen3-235b", 2.0, 6.0, 0.20, 0),
	cnyPriceRule("qwen3-coder", "qwen3-coder", 2.0, 6.0, 0.20, 0),
	cnyPriceRule("qwen2.5-72b", "qwen2.5-72b", 2.0, 6.0, 0.20, 0),
	cnyPriceRule("qwen", "qwen", 0.8, 2.0, 0.08, 0),

	// DeepSeek (CNY-native)
	cnyPriceRule("deepseek-v4", "deepseek-v4", 2.0, 3.0, 0.20, 0),
	cnyPriceRule("deepseek-reasoner", "deepseek-reasoner", 2.0, 3.0, 0.20, 0),
	cnyPriceRule("deepseek-r1", "deepseek-r1", 2.0, 3.0, 0.20, 0),
	cnyPriceRule("deepseek-v3", "deepseek-v3", 2.0, 3.0, 0.20, 0),
	cnyPriceRule("deepseek-chat", "deepseek-chat", 2.0, 3.0, 0.20, 0),
	cnyPriceRule("deepseek", "deepseek", 2.0, 3.0, 0.20, 0),

	// Moonshot Kimi (CNY-native)
	cnyPriceRule("kimi-k3", "kimi-k3", 4.0, 16.0, 1.0, 0),
	cnyPriceRule("kimi-k2", "kimi-k2", 4.0, 16.0, 1.0, 0),
	cnyPriceRule("moonshot-v1-128k", "moonshot-v1-128k", 60, 60, 0, 0),
	cnyPriceRule("moonshot-v1-32k", "moonshot-v1-32k", 24, 24, 0, 0),
	cnyPriceRule("moonshot", "moonshot", 12, 12, 0, 0),
	cnyPriceRule("kimi", "kimi", 12, 12, 0, 0),

	// Zhipu GLM (CNY-native)
	cnyPriceRule("glm-5", "glm-5", 4.0, 16.0, 0.8, 0),
	cnyPriceRule("glm-4.7", "glm-4.7", 4.0, 16.0, 0.8, 0),
	cnyPriceRule("glm-4.5-air", "glm-4.5-air", 0.8, 2.0, 0.16, 0),
	cnyPriceRule("glm-4-air", "glm-4-air", 0.8, 2.0, 0.16, 0),
	cnyPriceRule("glm-4-flash", "glm-4-flash", 0.1, 0.1, 0, 0),
	cnyPriceRule("glm", "glm", 5.0, 15.0, 1.0, 0),

	// xAI Grok (USD)
	usdPriceRule("grok-4.1-fast", "grok-4.1-fast", 0.20, 0.50, 0.05, 0),
	usdPriceRule("grok-4-fast", "grok-4-fast", 0.20, 0.50, 0.05, 0),
	usdPriceRule("grok-4", "grok-4", 3.0, 15.0, 0.75, 0),
	usdPriceRule("grok-3-mini", "grok-3-mini", 0.30, 0.50, 0.075, 0),
	usdPriceRule("grok-3", "grok-3", 3.0, 15.0, 0.75, 0),
}

var knownVendorPrefixes = []string{
	"openai/", "anthropic/", "google/", "deepseek/", "deepseek-ai/",
	"qwen/", "meta-llama/", "x-ai/", "moonshotai/", "z-ai/", "thudm/", "zhipuai/",
}

func normalizeModelForPricing(model string) string {
	s := strings.ToLower(strings.TrimSpace(model))
	for _, p := range knownVendorPrefixes {
		if strings.HasPrefix(s, p) {
			s = strings.TrimPrefix(s, p)
			break
		}
	}
	return strings.TrimSpace(s)
}

// ResolveModelPrice resolves pricing for (provider, model) under the active usdToCny exchange rate.
func ResolveModelPrice(provider, model string, usdToCny float64) ResolvedPrice {
	if usdToCny < 2.0 || usdToCny > 20.0 {
		usdToCny = FallbackUsdCny
	}
	prov := strings.ToLower(strings.TrimSpace(provider))
	rawModel := strings.TrimSpace(model)
	norm := normalizeModelForPricing(rawModel)

	if prov == "ollama" || strings.HasSuffix(norm, ":free") {
		lbl := rawModel
		if lbl == "" {
			lbl = "ollama"
		}
		return ResolvedPrice{Label: lbl, Priced: true, NativeCurrency: "USD"}
	}

	if norm == "" || norm == "default" || norm == "auto" {
		switch prov {
		case "chatgpt_sub":
			return ResolvedPrice{Label: "gpt-5.2 (Codex 默认)", Priced: true, NativeCurrency: "USD", InputPerM: 1.75, OutputPerM: 14.0, CacheReadPerM: 0.175}
		case "claude_sub":
			return ResolvedPrice{Label: "claude-sonnet-4 (Claude 默认)", Priced: true, NativeCurrency: "USD", InputPerM: 3.0, OutputPerM: 15.0, CacheReadPerM: 0.30, CacheWritePerM: 3.75}
		case "antigravity_sub":
			return ResolvedPrice{Label: "gemini-2.5-pro (Antigravity 默认)", Priced: true, NativeCurrency: "USD", InputPerM: 1.25, OutputPerM: 10.0, CacheReadPerM: 0.125}
		case "manual_relay":
			return ResolvedPrice{Label: firstNonEmpty(rawModel, "手动接力窗口"), Priced: true, NativeCurrency: "USD"}
		}
	}

	// Alias bare Claude shorthand flags ("opus", "sonnet", "haiku")
	if prov == "claude_sub" || prov == "anthropic" {
		switch norm {
		case "opus":
			norm = "claude-opus-4-6"
		case "sonnet":
			norm = "claude-sonnet-4"
		case "haiku":
			norm = "claude-haiku-4"
		}
	}

	for _, rule := range priceRules {
		if strings.Contains(norm, rule.match) {
			if rule.nativeCurrency == "CNY" {
				return ResolvedPrice{
					Label:          rule.label,
					Priced:         true,
					NativeCurrency: "CNY",
					InputPerM:      rule.input / usdToCny,
					OutputPerM:     rule.output / usdToCny,
					CacheReadPerM:  rule.cacheRead / usdToCny,
					CacheWritePerM: rule.cacheWrite / usdToCny,
				}
			}
			return ResolvedPrice{
				Label:          rule.label,
				Priced:         true,
				NativeCurrency: "USD",
				InputPerM:      rule.input,
				OutputPerM:     rule.output,
				CacheReadPerM:  rule.cacheRead,
				CacheWritePerM: rule.cacheWrite,
			}
		}
	}

	lbl := norm
	if lbl == "" {
		lbl = firstNonEmpty(rawModel, prov)
	}
	return ResolvedPrice{Label: lbl, Priced: false, NativeCurrency: "USD"}
}

// ComputeCallCostUSD returns the estimated USD cost of a single usage call.
func ComputeCallCostUSD(call UsageCallRecord, price ResolvedPrice) float64 {
	if !price.Priced {
		return 0
	}
	return (float64(call.Input)*price.InputPerM +
		float64(call.Output)*price.OutputPerM +
		float64(call.CacheRead)*price.CacheReadPerM +
		float64(call.CacheWrite)*price.CacheWritePerM) / 1_000_000.0
}

// ExchangeRateInfo holds cached USD -> CNY rate metadata.
type ExchangeRateInfo struct {
	UsdToCny   float64 `json:"usdToCny"`
	FetchedAt  int64   `json:"fetchedAt"`
	Source     string  `json:"source"`
	IsFallback bool    `json:"isFallback"`
}

type rateCacheDisk struct {
	UsdToCny  float64 `json:"usdToCny"`
	FetchedAt int64   `json:"fetchedAt"`
	Source    string  `json:"source"`
}

func isValidRate(v float64) bool {
	return !math.IsNaN(v) && !math.IsInf(v, 0) && v >= 2.0 && v <= 20.0
}

// BalanceCurrencyEntry represents one wallet currency returned by a provider balance endpoint.
type BalanceCurrencyEntry struct {
	Currency string  `json:"currency"`
	Total    float64 `json:"total"`
	Granted  float64 `json:"granted"`
	ToppedUp float64 `json:"toppedUp"`
}

// BalanceProviderEntry represents a balance check result for one API provider.
type BalanceProviderEntry struct {
	Provider    string                 `json:"provider"`
	Title       string                 `json:"title"`
	Available   bool                   `json:"available"`
	IsAvailable bool                   `json:"isAvailable"`
	Currencies  []BalanceCurrencyEntry `json:"currencies"`
	Reason      string                 `json:"reason,omitempty"`
}

// TokenCostService caches exchange rates and provider balances for the server.
type TokenCostService struct {
	dataDir      string
	mu           sync.Mutex
	cachedRate   *ExchangeRateInfo
	balFetchedAt time.Time
	balCache     []BalanceProviderEntry
	balKeyHash   string
}

func NewTokenCostService(dataDir string) *TokenCostService {
	return &TokenCostService{dataDir: dataDir}
}

func (tc *TokenCostService) rateFilePath() string {
	return filepath.Join(tc.dataDir, "rate.json")
}

func (tc *TokenCostService) readDiskRate() *ExchangeRateInfo {
	raw, err := os.ReadFile(tc.rateFilePath())
	if err != nil {
		return nil
	}
	var disk rateCacheDisk
	if json.Unmarshal(raw, &disk) != nil || !isValidRate(disk.UsdToCny) {
		return nil
	}
	return &ExchangeRateInfo{
		UsdToCny:   disk.UsdToCny,
		FetchedAt:  disk.FetchedAt,
		Source:     disk.Source,
		IsFallback: false,
	}
}

func (tc *TokenCostService) writeDiskRate(info ExchangeRateInfo) {
	if tc.dataDir == "" {
		return
	}
	b, err := json.MarshalIndent(rateCacheDisk{
		UsdToCny:  info.UsdToCny,
		FetchedAt: info.FetchedAt,
		Source:    info.Source,
	}, "", "  ")
	if err != nil {
		return
	}
	fp := tc.rateFilePath()
	tmp := fp + ".tmp"
	if os.WriteFile(tmp, b, 0o600) == nil {
		_ = os.Rename(tmp, fp)
	}
}

// GetCachedOrFallbackRate returns the in-memory/disk cached rate without making network requests.
func (tc *TokenCostService) GetCachedOrFallbackRate() ExchangeRateInfo {
	if tc != nil {
		tc.mu.Lock()
		defer tc.mu.Unlock()
		if tc.cachedRate != nil && isValidRate(tc.cachedRate.UsdToCny) {
			return *tc.cachedRate
		}
		if disk := tc.readDiskRate(); disk != nil {
			tc.cachedRate = disk
			return *disk
		}
	}
	return ExchangeRateInfo{
		UsdToCny:   FallbackUsdCny,
		FetchedAt:  0,
		Source:     "fallback",
		IsFallback: true,
	}
}

// EnsureRate returns a fresh USD -> CNY exchange rate (lazy 24h disk cache, force=true refreshes).
func (tc *TokenCostService) EnsureRate(ctx context.Context, force bool) ExchangeRateInfo {
	nowMs := time.Now().UnixMilli()
	tc.mu.Lock()
	var cached *ExchangeRateInfo
	if tc.cachedRate != nil && isValidRate(tc.cachedRate.UsdToCny) {
		cp := *tc.cachedRate
		cached = &cp
	} else if disk := tc.readDiskRate(); disk != nil {
		tc.cachedRate = disk
		cp := *disk
		cached = &cp
	}
	tc.mu.Unlock()

	if !force && cached != nil && !cached.IsFallback && cached.FetchedAt > 0 && (nowMs-cached.FetchedAt) < RateCacheTTLMs {
		return *cached
	}

	if os.Getenv("AGORA_DISABLE_EXTERNAL_FX") == "1" {
		if cached != nil {
			return *cached
		}
		return ExchangeRateInfo{UsdToCny: FallbackUsdCny, Source: "fallback", IsFallback: true}
	}

	sources := []struct {
		name string
		url  string
	}{
		{"open.er-api.com", "https://open.er-api.com/v6/latest/USD"},
		{"frankfurter.app", "https://api.frankfurter.app/latest?from=USD&to=CNY"},
	}
	client := &http.Client{Timeout: 4 * time.Second}
	for _, src := range sources {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, src.url, nil)
		if err != nil {
			continue
		}
		resp, err := client.Do(req)
		if err != nil {
			continue
		}
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 64*1024))
		resp.Body.Close()
		if resp.StatusCode != 200 {
			continue
		}
		var doc struct {
			Rates map[string]float64 `json:"rates"`
		}
		if json.Unmarshal(raw, &doc) == nil && isValidRate(doc.Rates["CNY"]) {
			fresh := ExchangeRateInfo{
				UsdToCny:   doc.Rates["CNY"],
				FetchedAt:  time.Now().UnixMilli(),
				Source:     src.name,
				IsFallback: false,
			}
			tc.mu.Lock()
			tc.cachedRate = &fresh
			tc.mu.Unlock()
			tc.writeDiskRate(fresh)
			return fresh
		}
	}

	if cached != nil {
		return *cached
	}
	return ExchangeRateInfo{UsdToCny: FallbackUsdCny, Source: "fallback", IsFallback: true}
}

func parseFloatLoose(v any) float64 {
	switch x := v.(type) {
	case float64:
		return x
	case int:
		return float64(x)
	case string:
		f, _ := strconv.ParseFloat(strings.TrimSpace(x), 64)
		return f
	}
	return 0
}

func (tc *TokenCostService) FetchBalances(ctx context.Context, snap StoredSettings, force bool) []BalanceProviderEntry {
	keySig := maskSecret(snap.Keys["deepseek"]) + "|" + maskSecret(snap.Keys["openrouter"]) + "|" + maskSecret(snap.Keys["siliconflow"])
	tc.mu.Lock()
	if !force && tc.balKeyHash == keySig && time.Since(tc.balFetchedAt) < BalanceCacheTTL && tc.balCache != nil {
		cp := make([]BalanceProviderEntry, len(tc.balCache))
		copy(cp, tc.balCache)
		tc.mu.Unlock()
		return cp
	}
	tc.mu.Unlock()

	if os.Getenv("AGORA_DISABLE_EXTERNAL_FX") == "1" {
		return []BalanceProviderEntry{}
	}

	var tasks []string
	for _, pid := range []string{"deepseek", "openrouter", "siliconflow"} {
		if strings.TrimSpace(snap.Keys[pid]) != "" {
			tasks = append(tasks, pid)
		}
	}
	if len(tasks) == 0 {
		tc.mu.Lock()
		tc.balKeyHash = keySig
		tc.balFetchedAt = time.Now()
		tc.balCache = []BalanceProviderEntry{}
		tc.mu.Unlock()
		return []BalanceProviderEntry{}
	}

	results := make([]BalanceProviderEntry, len(tasks))
	var wg sync.WaitGroup
	client := &http.Client{Timeout: 5 * time.Second}

	for i, pid := range tasks {
		wg.Add(1)
		go func(idx int, prov string, apiKey string) {
			defer wg.Done()
			switch prov {
			case "deepseek":
				results[idx] = fetchDeepSeekBalance(ctx, client, apiKey)
			case "openrouter":
				results[idx] = fetchOpenRouterBalance(ctx, client, apiKey)
			case "siliconflow":
				results[idx] = fetchSiliconFlowBalance(ctx, client, apiKey)
			}
		}(i, pid, strings.TrimSpace(snap.Keys[pid]))
	}
	wg.Wait()

	tc.mu.Lock()
	tc.balKeyHash = keySig
	tc.balFetchedAt = time.Now()
	tc.balCache = results
	tc.mu.Unlock()
	return results
}

func fetchDeepSeekBalance(ctx context.Context, client *http.Client, apiKey string) BalanceProviderEntry {
	entry := BalanceProviderEntry{Provider: "deepseek", Title: "DeepSeek"}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://api.deepseek.com/user/balance", nil)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	req.Header.Set("Authorization", "Bearer "+apiKey)
	req.Header.Set("Accept", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 32*1024))
	if resp.StatusCode >= 400 {
		entry.Reason = fmt.Sprintf("HTTP %d", resp.StatusCode)
		return entry
	}
	var doc map[string]any
	if json.Unmarshal(raw, &doc) != nil {
		entry.Reason = "返回格式解析失败"
		return entry
	}
	entry.Available = true
	entry.IsAvailable, _ = doc["is_available"].(bool)
	if infos, ok := doc["balance_infos"].([]any); ok {
		for _, item := range infos {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			entry.Currencies = append(entry.Currencies, BalanceCurrencyEntry{
				Currency: strings.ToUpper(asString(m["currency"])),
				Total:    parseFloatLoose(m["total_balance"]),
				Granted:  parseFloatLoose(m["granted_balance"]),
				ToppedUp: parseFloatLoose(m["topped_up_balance"]),
			})
		}
	}
	return entry
}

func fetchOpenRouterBalance(ctx context.Context, client *http.Client, apiKey string) BalanceProviderEntry {
	entry := BalanceProviderEntry{Provider: "openrouter", Title: "OpenRouter"}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://openrouter.ai/api/v1/credits", nil)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	req.Header.Set("Authorization", "Bearer "+apiKey)
	req.Header.Set("Accept", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 32*1024))
	if resp.StatusCode >= 400 {
		entry.Reason = fmt.Sprintf("HTTP %d", resp.StatusCode)
		return entry
	}
	var doc struct {
		Data struct {
			TotalCredits float64 `json:"total_credits"`
			TotalUsage   float64 `json:"total_usage"`
		} `json:"data"`
	}
	if json.Unmarshal(raw, &doc) != nil {
		entry.Reason = "返回格式解析失败"
		return entry
	}
	rem := doc.Data.TotalCredits - doc.Data.TotalUsage
	if rem < 0 {
		rem = 0
	}
	entry.Available = true
	entry.IsAvailable = rem > 0
	entry.Currencies = []BalanceCurrencyEntry{{
		Currency: "USD",
		Total:    rem,
		ToppedUp: doc.Data.TotalCredits,
	}}
	return entry
}

func fetchSiliconFlowBalance(ctx context.Context, client *http.Client, apiKey string) BalanceProviderEntry {
	entry := BalanceProviderEntry{Provider: "siliconflow", Title: "硅基流动"}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://api.siliconflow.cn/v1/user/info", nil)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	req.Header.Set("Authorization", "Bearer "+apiKey)
	req.Header.Set("Accept", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		entry.Reason = err.Error()
		return entry
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 32*1024))
	if resp.StatusCode >= 400 {
		entry.Reason = fmt.Sprintf("HTTP %d", resp.StatusCode)
		return entry
	}
	var doc map[string]any
	if json.Unmarshal(raw, &doc) != nil {
		entry.Reason = "返回格式解析失败"
		return entry
	}
	data, _ := doc["data"].(map[string]any)
	if data == nil {
		entry.Reason = "未返回余额字段"
		return entry
	}
	totalBal := parseFloatLoose(data["totalBalance"])
	chargeBal := parseFloatLoose(data["chargeBalance"])
	grantedBal := parseFloatLoose(data["balance"])
	if totalBal == 0 && (chargeBal > 0 || grantedBal > 0) {
		totalBal = chargeBal + grantedBal
	}
	entry.Available = true
	entry.IsAvailable = totalBal > 0
	entry.Currencies = []BalanceCurrencyEntry{{
		Currency: "CNY",
		Total:    totalBal,
		Granted:  grantedBal,
		ToppedUp: chargeBal,
	}}
	return entry
}

// ComputeSessionCostSummary summarizes a slice of UsageCallRecords for session metrics & badges.
func ComputeSessionCostSummary(calls []UsageCallRecord, usdToCny float64) map[string]any {
	if usdToCny < 2.0 || usdToCny > 20.0 {
		usdToCny = FallbackUsdCny
	}
	var inSum, outSum, crSum, cwSum, rSum, totSum, callCnt int
	var totalUsd, apiUsd, subUsd float64
	for _, c := range calls {
		bm := c.BillingMode
		if bm == "" {
			bm = ClassifyBillingMode(c.Provider)
		}
		if bm == "demo" {
			continue
		}
		inSum += c.Input
		outSum += c.Output
		crSum += c.CacheRead
		cwSum += c.CacheWrite
		rSum += c.Reasoning
		tot := c.Total
		if tot == 0 {
			tot = c.Input + c.Output + c.CacheRead + c.CacheWrite
		}
		totSum += tot
		callCnt++
		price := ResolveModelPrice(c.Provider, c.Model, usdToCny)
		cost := ComputeCallCostUSD(c, price)
		totalUsd += cost
		if bm == "api" {
			apiUsd += cost
		} else if bm == "subscription" {
			subUsd += cost
		}
	}
	return map[string]any{
		"total_tokens":       totSum,
		"input_tokens":       inSum,
		"output_tokens":      outSum,
		"cache_read_tokens":  crSum,
		"cache_write_tokens": cwSum,
		"reasoning_tokens":   rSum,
		"total_calls":        callCnt,
		"estimated_cost_usd": math.Round(totalUsd*1_000_000) / 1_000_000,
		"estimated_cost_cny": math.Round(totalUsd*usdToCny*1_000_000) / 1_000_000,
		"api_cost_usd":       math.Round(apiUsd*1_000_000) / 1_000_000,
		"sub_cost_usd":       math.Round(subUsd*1_000_000) / 1_000_000,
	}
}

func parseSessionTimestampMs(sess map[string]any) int64 {
	for _, k := range []string{"created_at", "updated_at"} {
		s := strings.TrimSpace(asString(sess[k]))
		if s == "" {
			continue
		}
		if t, err := time.Parse(time.RFC3339, s); err == nil {
			return t.UnixMilli()
		}
		if t, err := time.Parse("2006-01-02T15:04:05Z", s); err == nil {
			return t.UnixMilli()
		}
	}
	return time.Now().UnixMilli()
}

// ExtractSessionUsageCalls returns exact stored usage_calls or backfills legacy live sessions.
func ExtractSessionUsageCalls(sess map[string]any) []UsageCallRecord {
	if sess == nil {
		return nil
	}
	// 1. Prefer structured `usage_calls` persisted by v2.5.0+.
	if rawCalls, ok := sess["usage_calls"].([]any); ok && len(rawCalls) > 0 {
		out := make([]UsageCallRecord, 0, len(rawCalls))
		for _, item := range rawCalls {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			prov := asString(m["provider"])
			bm := firstNonEmpty(asString(m["billing_mode"]), ClassifyBillingMode(prov))
			if bm == "demo" {
				continue
			}
			inT := asIntUsage(m["input"])
			outT := asIntUsage(m["output"])
			crT := asIntUsage(m["cache_read"])
			cwT := asIntUsage(m["cache_write"])
			rT := asIntUsage(m["reasoning"])
			tot := asIntUsage(m["total"])
			if tot == 0 {
				tot = inT + outT + crT + cwT
			}
			if tot == 0 {
				continue
			}
			ts := int64(parseFloatLoose(m["ts_ms"]))
			if ts <= 0 {
				ts = parseSessionTimestampMs(sess)
			}
			exact, _ := m["exact"].(bool)
			out = append(out, UsageCallRecord{
				TsMs:        ts,
				Phase:       asString(m["phase"]),
				SeatID:      asString(m["seat_id"]),
				Provider:    prov,
				Model:       asString(m["model"]),
				BillingMode: bm,
				Input:       inT,
				Output:      outT,
				CacheRead:   crT,
				CacheWrite:  cwT,
				Reasoning:   rT,
				Total:       tot,
				Exact:       exact,
			})
		}
		return out
	}

	// 2. Legacy pre-v2.5.0 backfill (live sessions only).
	liveMode, _ := sess["live_mode"].(bool)
	if !liveMode {
		return nil
	}
	baseTs := parseSessionTimestampMs(sess)
	basePromptEst := EstimateTextTokens(asString(sess["question"]) + "\n" + asString(sess["context"]))
	if basePromptEst < 120 {
		basePromptEst = 120
	}

	seatProvider := map[string]string{}
	seatModel := map[string]string{}
	if seats, ok := sess["seats"].([]any); ok {
		for _, item := range seats {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			sid := asString(m["seat_id"])
			seatProvider[sid] = firstNonEmpty(asString(m["effective_provider"]), asString(m["provider"]))
			seatModel[sid] = firstNonEmpty(asString(m["effective_model"]), asString(m["model"]))
		}
	}

	var out []UsageCallRecord
	addLegacy := func(phase, seatID, prov, model string, recTokens int, outText, reasonText string, promptScale float64) {
		bm := ClassifyBillingMode(prov)
		if bm == "demo" {
			return
		}
		if recTokens <= 0 && strings.TrimSpace(outText) == "" {
			return
		}
		rEst := EstimateTextTokens(reasonText)
		outEst := EstimateTextTokens(outText) + rEst
		if outEst == 0 && recTokens > 0 {
			outEst = maxInt(1, recTokens/2)
		}
		inEst := int(float64(basePromptEst) * promptScale)
		if recTokens > outEst {
			inEst = recTokens - outEst
		}
		if inEst < 1 {
			inEst = 1
		}
		out = append(out, UsageCallRecord{
			TsMs:        baseTs,
			Phase:       phase,
			SeatID:      seatID,
			Provider:    prov,
			Model:       model,
			BillingMode: bm,
			Input:       inEst,
			Output:      outEst,
			Reasoning:   minInt(rEst, outEst),
			Total:       inEst + outEst,
			Exact:       false,
		})
	}

	if props, ok := sess["proposals"].([]any); ok {
		for _, item := range props {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			sid := asString(m["seat_id"])
			prov := firstNonEmpty(asString(m["provider"]), seatProvider[sid])
			mod := firstNonEmpty(asString(m["model"]), seatModel[sid])
			addLegacy("propose", sid, prov, mod, asIntUsage(m["tokens"]), asString(m["content"]), asString(m["reasoning"]), 1.2)
		}
	}
	if revs, ok := sess["peer_reviews"].([]any); ok {
		for _, item := range revs {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			sid := asString(m["reviewer_seat_id"])
			prov := firstNonEmpty(asString(m["provider"]), seatProvider[sid])
			mod := firstNonEmpty(asString(m["reviewer_model"]), seatModel[sid])
			rawJSON, _ := json.Marshal(m["critiques"])
			addLegacy("critique", sid, prov, mod, asIntUsage(m["tokens"]), string(rawJSON), "", 2.5)
		}
	}
	if rounds, ok := sess["rebuttal_rounds"].([]any); ok {
		for _, rItem := range rounds {
			rm, ok := rItem.(map[string]any)
			if !ok {
				continue
			}
			turns, _ := rm["turns"].([]any)
			for _, tItem := range turns {
				tm, ok := tItem.(map[string]any)
				if !ok {
					continue
				}
				sid := asString(tm["seat_id"])
				prov := firstNonEmpty(asString(tm["provider"]), seatProvider[sid])
				mod := firstNonEmpty(asString(tm["model"]), seatModel[sid])
				txt := asString(tm["key_rebuttal"]) + "\n" + asString(tm["concessions"]) + "\n" + asString(tm["refined_proposal"])
				addLegacy("rebuttal", sid, prov, mod, asIntUsage(tm["tokens"]), txt, "", 3.0)
			}
		}
	}
	if votes, ok := sess["final_votes"].([]any); ok {
		for _, vItem := range votes {
			vm, ok := vItem.(map[string]any)
			if !ok {
				continue
			}
			sid := asString(vm["voter_seat_id"])
			prov := firstNonEmpty(asString(vm["provider"]), seatProvider[sid])
			mod := firstNonEmpty(asString(vm["voter_model"]), seatModel[sid])
			txt := asString(vm["rationale"]) + "\n" + asString(vm["caveat"])
			addLegacy("vote", sid, prov, mod, asIntUsage(vm["tokens"]), txt, "", 2.5)
		}
	}
	if syn, ok := sess["synthesis"].(map[string]any); ok && syn != nil {
		prov := asString(syn["provider"])
		mod := asString(syn["model"])
		addLegacy("synthesize", "arbiter", prov, mod, asIntUsage(syn["tokens"]), asString(syn["content"]), asString(syn["reasoning"]), 3.5)
	}
	return out
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

// Date window helpers (local calendar matching dshx-token-cost).
func localDayKey(t time.Time) string {
	lt := t.Local()
	return lt.Format("2006-01-02")
}

func parseDayKey(s string) (time.Time, bool) {
	s = strings.TrimSpace(s)
	if len(s) != 10 {
		return time.Time{}, false
	}
	t, err := time.ParseInLocation("2006-01-02", s, time.Local)
	if err != nil || t.Format("2006-01-02") != s {
		return time.Time{}, false
	}
	return t, true
}

type costWindow struct {
	mode       string // "trailing" or "custom"
	fromDay    string
	toDay      string
	windowDays int
	truncated  bool
}

func resolveCostWindow(daysParam, fromParam, toParam string, now time.Time) costWindow {
	today := time.Date(now.Local().Year(), now.Local().Month(), now.Local().Day(), 0, 0, 0, 0, time.Local)
	if fromT, okF := parseDayKey(fromParam); okF {
		if toT, okT := parseDayKey(toParam); okT {
			if fromT.After(toT) {
				fromT, toT = toT, fromT
			}
			span := int(toT.Sub(fromT).Hours()/24) + 1
			truncated := false
			if span > MaxCostDays {
				fromT = toT.AddDate(0, 0, -(MaxCostDays - 1))
				span = MaxCostDays
				truncated = true
			}
			return costWindow{
				mode:       "custom",
				fromDay:    fromT.Format("2006-01-02"),
				toDay:      toT.Format("2006-01-02"),
				windowDays: span,
				truncated:  truncated,
			}
		}
	}

	days := DefaultCostDays
	if n, err := strconv.Atoi(strings.TrimSpace(daysParam)); err == nil && n > 0 {
		days = n
	}
	truncated := false
	if days > MaxCostDays {
		days = MaxCostDays
		truncated = true
	}
	if days < 1 {
		days = 1
	}
	fromT := today.AddDate(0, 0, -(days - 1))
	return costWindow{
		mode:       "trailing",
		fromDay:    fromT.Format("2006-01-02"),
		toDay:      today.Format("2006-01-02"),
		windowDays: days,
		truncated:  truncated,
	}
}

type modelAgg struct {
	Label          string   `json:"label"`
	Routes         []string `json:"routes"`
	BillingModes   []string `json:"billingModes"`
	Priced         bool     `json:"priced"`
	NativeCurrency string   `json:"nativeCurrency"`
	Input          int      `json:"input"`
	Output         int      `json:"output"`
	CacheRead      int      `json:"cacheRead"`
	CacheWrite     int      `json:"cacheWrite"`
	Reasoning      int      `json:"reasoning"`
	Total          int      `json:"total"`
	Calls          int      `json:"calls"`
	Cost           float64  `json:"cost"`
	APICost        float64  `json:"apiCost"`
	SubCost        float64  `json:"subCost"`

	routeSet map[string]bool
	bmSet    map[string]bool
}

type hourModelAgg struct {
	Label string  `json:"label"`
	Total int     `json:"total"`
	Calls int     `json:"calls"`
	Cost  float64 `json:"cost"`
}

type hourRow struct {
	Date       string          `json:"date"`
	Hour       int             `json:"hour"`
	Input      int             `json:"input"`
	Output     int             `json:"output"`
	CacheRead  int             `json:"cacheRead"`
	CacheWrite int             `json:"cacheWrite"`
	Total      int             `json:"total"`
	Calls      int             `json:"calls"`
	Cost       float64         `json:"cost"`
	Models     []*hourModelAgg `json:"models"`
	modelMap   map[string]*hourModelAgg
}

type dayRow struct {
	Date       string      `json:"date"`
	Input      int         `json:"input"`
	Output     int         `json:"output"`
	CacheRead  int         `json:"cacheRead"`
	CacheWrite int         `json:"cacheWrite"`
	Reasoning  int         `json:"reasoning"`
	Total      int         `json:"total"`
	Calls      int         `json:"calls"`
	Sessions   int         `json:"sessions"`
	Cost       float64     `json:"cost"`
	APICost    float64     `json:"apiCost"`
	SubCost    float64     `json:"subCost"`
	Models     []*modelAgg `json:"models"`

	modelMap   map[string]*modelAgg
	sessionSet map[string]bool
}

func addToModelAgg(m map[string]*modelAgg, price ResolvedPrice, call UsageCallRecord, cost float64) {
	row, ok := m[price.Label]
	if !ok {
		row = &modelAgg{
			Label:          price.Label,
			Priced:         price.Priced,
			NativeCurrency: price.NativeCurrency,
			routeSet:       map[string]bool{},
			bmSet:          map[string]bool{},
		}
		m[price.Label] = row
	}
	route := call.Provider + "/" + call.Model
	row.routeSet[route] = true
	row.bmSet[call.BillingMode] = true
	row.Input += call.Input
	row.Output += call.Output
	row.CacheRead += call.CacheRead
	row.CacheWrite += call.CacheWrite
	row.Reasoning += call.Reasoning
	row.Total += call.Total
	row.Calls++
	row.Cost += cost
	if call.BillingMode == "api" {
		row.APICost += cost
	} else if call.BillingMode == "subscription" {
		row.SubCost += cost
	}
}

func finalizeModelAggs(m map[string]*modelAgg) []*modelAgg {
	out := make([]*modelAgg, 0, len(m))
	for _, row := range m {
		row.Routes = make([]string, 0, len(row.routeSet))
		for r := range row.routeSet {
			row.Routes = append(row.Routes, r)
		}
		sort.Strings(row.Routes)
		row.BillingModes = make([]string, 0, len(row.bmSet))
		for bm := range row.bmSet {
			row.BillingModes = append(row.BillingModes, bm)
		}
		sort.Strings(row.BillingModes)
		out = append(out, row)
	}
	sort.Slice(out, func(i, j int) bool {
		if math.Abs(out[i].Cost-out[j].Cost) > 1e-12 {
			return out[i].Cost > out[j].Cost
		}
		if out[i].Total != out[j].Total {
			return out[i].Total > out[j].Total
		}
		return out[i].Label < out[j].Label
	})
	return out
}

// BuildTokenCostUsageReport builds the complete `usage` section from all stored sessions.
func BuildTokenCostUsageReport(sessions []map[string]any, win costWindow, fx ExchangeRateInfo) map[string]any {
	t0 := time.Now()
	usdToCny := fx.UsdToCny
	if !isValidRate(usdToCny) {
		usdToCny = FallbackUsdCny
	}

	dayMap := map[string]*dayRow{}
	hourMap := map[string]*hourRow{}
	windowModelMap := map[string]*modelAgg{}
	allRoutes := map[string]bool{}
	unpricedSet := map[string]bool{}
	windowSessionSet := map[string]bool{}

	var totIn, totOut, totCR, totCW, totReas, totTok, totCalls, apiCalls, subCalls int
	var totCost, apiCost, subCost float64

	for _, sess := range sessions {
		sid := asString(sess["session_id"])
		calls := ExtractSessionUsageCalls(sess)
		for _, call := range calls {
			bm := call.BillingMode
			if bm == "" {
				bm = ClassifyBillingMode(call.Provider)
				call.BillingMode = bm
			}
			if bm == "demo" {
				continue
			}
			ts := time.UnixMilli(call.TsMs).Local()
			dKey := ts.Format("2006-01-02")
			if dKey < win.fromDay || dKey > win.toDay {
				continue
			}
			hour := ts.Hour()
			price := ResolveModelPrice(call.Provider, call.Model, usdToCny)
			if !price.Priced {
				unpricedSet[price.Label] = true
			}
			cost := ComputeCallCostUSD(call, price)
			allRoutes[call.Provider+"/"+call.Model] = true
			if sid != "" {
				windowSessionSet[sid] = true
			}

			// Window total
			totIn += call.Input
			totOut += call.Output
			totCR += call.CacheRead
			totCW += call.CacheWrite
			totReas += call.Reasoning
			totTok += call.Total
			totCalls++
			totCost += cost
			if bm == "api" {
				apiCost += cost
				apiCalls++
			} else if bm == "subscription" {
				subCost += cost
				subCalls++
			}

			// Window model rollup
			addToModelAgg(windowModelMap, price, call, cost)

			// Day bucket
			dr, ok := dayMap[dKey]
			if !ok {
				dr = &dayRow{
					Date:       dKey,
					modelMap:   map[string]*modelAgg{},
					sessionSet: map[string]bool{},
				}
				dayMap[dKey] = dr
			}
			dr.Input += call.Input
			dr.Output += call.Output
			dr.CacheRead += call.CacheRead
			dr.CacheWrite += call.CacheWrite
			dr.Reasoning += call.Reasoning
			dr.Total += call.Total
			dr.Calls++
			dr.Cost += cost
			if bm == "api" {
				dr.APICost += cost
			} else if bm == "subscription" {
				dr.SubCost += cost
			}
			if sid != "" {
				dr.sessionSet[sid] = true
			}
			addToModelAgg(dr.modelMap, price, call, cost)

			// Hour bucket
			hKey := fmt.Sprintf("%s %02d", dKey, hour)
			hr, ok := hourMap[hKey]
			if !ok {
				hr = &hourRow{
					Date:     dKey,
					Hour:     hour,
					modelMap: map[string]*hourModelAgg{},
				}
				hourMap[hKey] = hr
			}
			hr.Input += call.Input
			hr.Output += call.Output
			hr.CacheRead += call.CacheRead
			hr.CacheWrite += call.CacheWrite
			hr.Total += call.Total
			hr.Calls++
			hr.Cost += cost
			hm, ok := hr.modelMap[price.Label]
			if !ok {
				hm = &hourModelAgg{Label: price.Label}
				hr.modelMap[price.Label] = hm
			}
			hm.Total += call.Total
			hm.Calls++
			hm.Cost += cost
		}
	}

	days := make([]*dayRow, 0, len(dayMap))
	for _, dr := range dayMap {
		dr.Sessions = len(dr.sessionSet)
		dr.Models = finalizeModelAggs(dr.modelMap)
		days = append(days, dr)
	}
	sort.Slice(days, func(i, j int) bool { return days[i].Date > days[j].Date })

	hours := make([]*hourRow, 0, len(hourMap))
	for _, hr := range hourMap {
		hr.Models = make([]*hourModelAgg, 0, len(hr.modelMap))
		for _, hm := range hr.modelMap {
			hr.Models = append(hr.Models, hm)
		}
		sort.Slice(hr.Models, func(i, j int) bool {
			if math.Abs(hr.Models[i].Cost-hr.Models[j].Cost) > 1e-12 {
				return hr.Models[i].Cost > hr.Models[j].Cost
			}
			return hr.Models[i].Total > hr.Models[j].Total
		})
		hours = append(hours, hr)
	}
	sort.Slice(hours, func(i, j int) bool {
		if hours[i].Date != hours[j].Date {
			return hours[i].Date < hours[j].Date
		}
		return hours[i].Hour < hours[j].Hour
	})

	unpriced := make([]string, 0, len(unpricedSet))
	for u := range unpricedSet {
		unpriced = append(unpriced, u)
	}
	sort.Strings(unpriced)

	return map[string]any{
		"available":      true,
		"mode":           win.mode,
		"windowDays":     win.windowDays,
		"truncated":      win.truncated,
		"fromDay":        win.fromDay,
		"toDay":          win.toDay,
		"dayCount":       len(days),
		"hoursAvailable": true,
		"hours":          hours,
		"days":           days,
		"models":         finalizeModelAggs(windowModelMap),
		"total": map[string]any{
			"input":      totIn,
			"output":     totOut,
			"cacheRead":  totCR,
			"cacheWrite": totCW,
			"reasoning":  totReas,
			"total":      totTok,
			"calls":      totCalls,
			"sessions":   len(windowSessionSet),
			"cost":       totCost,
			"apiCost":    apiCost,
			"subCost":    subCost,
			"apiCalls":   apiCalls,
			"subCalls":   subCalls,
		},
		"meta": map[string]any{
			"pricesAsOf":      PricesAsOf,
			"maxDays":         MaxCostDays,
			"usdToCny":        usdToCny,
			"rateFetchedAt":   fx.FetchedAt,
			"rateSource":      fx.Source,
			"rateIsFallback":  fx.IsFallback,
			"rateFallback":    FallbackUsdCny,
			"sessionsOnDisk":  len(sessions),
			"sessionsIndexed": len(sessions),
			"routeCount":      len(allRoutes),
			"unpricedModels":  unpriced,
			"scanMs":          time.Since(t0).Milliseconds(),
		},
	}
}

func summarizeConnectedChannels(snap StoredSettings, bridge *BridgeHub) []string {
	var out []string
	for _, pid := range ProviderOrder {
		meta := ProviderCatalog[pid]
		switch pid {
		case "chatgpt_sub", "claude_sub", "antigravity_sub":
			if FindSubscriptionBinary(pid, snap.CLIPaths[pid]) != "" || (bridge != nil && bridge.HasCapability(pid)) {
				out = append(out, meta.Name+"（本机订阅）")
			}
		case "manual_relay", "deepseek", "openrouter", "siliconflow":
			// Balance-capable providers appear as wallet cards; skip manual_relay noise.
		case "ollama":
			if snap.OllamaEnabled {
				out = append(out, "本地 Ollama（免费推理）")
			}
		case "custom":
			if strings.TrimSpace(snap.CustomBaseURL) != "" {
				out = append(out, "自定义兼容网关")
			}
		default:
			if strings.TrimSpace(snap.Keys[pid]) != "" {
				out = append(out, meta.Name+" API")
			}
		}
	}
	return out
}

func (s *AppServer) handleTokenCostReport(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"error": "method not allowed"})
		return
	}
	q := r.URL.Query()
	force := q.Get("force") == "1"
	win := resolveCostWindow(q.Get("days"), q.Get("from"), q.Get("to"), time.Now())

	snap := s.Storage.EffectiveSettingsSnapshot()
	fx := s.TokenCost.EnsureRate(r.Context(), force)
	balances := s.TokenCost.FetchBalances(r.Context(), snap, force)
	sessions := s.Storage.LoadAllSessionPayloads()
	usage := BuildTokenCostUsageReport(sessions, win, fx)
	channels := summarizeConnectedChannels(snap, s.Bridge)

	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, map[string]any{
		"at":                time.Now().UnixMilli(),
		"balances":          balances,
		"connectedChannels": channels,
		"usage":             usage,
	})
}
