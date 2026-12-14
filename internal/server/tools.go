package server

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"math"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	MaxToolOutputChars = 5500
	DepthEnvVar        = "AGORA_COUNCIL_DEPTH"
	DepthHTTPHeader    = "X-Agora-Call-Depth"
)

func CurrentCallDepth() int {
	v := strings.TrimSpace(os.Getenv(DepthEnvVar))
	if v == "" {
		return 0
	}
	n, err := strconv.Atoi(v)
	if err != nil || n < 0 {
		return 0
	}
	return n
}

func MaxRecursionDepth() int {
	v := strings.TrimSpace(os.Getenv("AGORA_MAX_RECURSION_DEPTH"))
	if v == "" {
		return 1
	}
	n, err := strconv.Atoi(v)
	if err != nil || n < 1 {
		return 1
	}
	return n
}

type MCPServerConfig struct {
	ID          string           `json:"id"`
	Name        string           `json:"name"`
	Enabled     bool             `json:"enabled"`
	Transport   string           `json:"transport"` // "stdio" | "http"
	Command     string           `json:"command"`
	Args        []string         `json:"args"`
	Env         map[string]string `json:"env,omitempty"`
	URL         string           `json:"url"`
	Headers     map[string]string `json:"headers,omitempty"`
	TimeoutSec  int              `json:"timeout_sec"`
	CachedTools []map[string]any `json:"cached_tools,omitempty"`
}

type HTTPToolConfig struct {
	ID                  string            `json:"id"`
	Name                string            `json:"name"`
	Description         string            `json:"description"`
	Enabled             bool              `json:"enabled"`
	Method              string            `json:"method"`
	URL                 string            `json:"url"`
	Headers             map[string]string `json:"headers,omitempty"`
	Parameters          map[string]any    `json:"parameters,omitempty"`
	AllowPrivateNetwork bool              `json:"allow_private_network"`
}

type ToolsConfig struct {
	Enabled          bool              `json:"enabled"`
	DefaultOnCompose bool              `json:"default_on_compose"`
	MaxSteps         int               `json:"max_steps"`
	BuiltinEnabled   map[string]bool   `json:"builtin_enabled"`
	SearXNGURL       string            `json:"searxng_url"`
	MCPServers       []MCPServerConfig `json:"mcp_servers"`
	HTTPTools        []HTTPToolConfig  `json:"http_tools"`
}

type ToolSpec struct {
	Name         string         `json:"name"`
	Title        string         `json:"title"`
	Description  string         `json:"description"`
	Category     string         `json:"category"` // "builtin" | "http" | "mcp"
	ServerID     string         `json:"server_id,omitempty"`
	OriginalName string         `json:"original_name,omitempty"`
	Parameters   map[string]any `json:"parameters"`
}

type ToolTrace struct {
	CallID    string         `json:"call_id"`
	Phase     string         `json:"phase,omitempty"`
	SeatID    string         `json:"seat_id,omitempty"`
	SeatName  string         `json:"seat_name,omitempty"`
	ToolName  string         `json:"tool_name"`
	Arguments map[string]any `json:"arguments"`
	OK        bool           `json:"ok"`
	Output    string         `json:"output"`
	LatencyMs int            `json:"latency_ms"`
}

func DefaultToolsConfig() ToolsConfig {
	return ToolsConfig{
		Enabled:          true,
		DefaultOnCompose: true,
		MaxSteps:         3,
		BuiltinEnabled: map[string]bool{
			"web_search":           true,
			"fetch_url":            true,
			"calculate":            true,
			"current_time":         true,
			"query_past_decisions": true,
		},
		SearXNGURL: "",
		MCPServers: []MCPServerConfig{},
		HTTPTools:  []HTTPToolConfig{},
	}
}

func BuiltinToolSpecs() []ToolSpec {
	return []ToolSpec{
		{
			Name:        "web_search",
			Title:       "联网搜索",
			Description: "检索互联网公开信息，返回相关网页标题、链接与摘要，用于核实最新数据、政策、市场行情与事实依据。",
			Category:    "builtin",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"query":       map[string]any{"type": "string", "description": "搜索关键词（支持中英文）"},
					"max_results": map[string]any{"type": "integer", "default": 5, "description": "最多返回结果条数（1-8）"},
				},
				"required": []string{"query"},
			},
		},
		{
			Name:        "fetch_url",
			Title:       "网页正文抓取",
			Description: "读取指定公开 http/https 网页的正文纯文本（自动剔除脚本与样式），用于精读文档、公告或报道。",
			Category:    "builtin",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"url":       map[string]any{"type": "string", "description": "公开网页 URL"},
					"max_chars": map[string]any{"type": "integer", "default": 4500},
				},
				"required": []string{"url"},
			},
		},
		{
			Name:        "calculate",
			Title:       "精确数学与财务计算",
			Description: "执行精确的数学与金融表达式计算，支持四则运算、乘方(^或**)、括号，以及 sqrt/pow/abs/round/min/max/log/log10/exp/compound(本金,年化率,期数)/pmt(期利率,期数,贷款本金)。",
			Category:    "builtin",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"expression": map[string]any{"type": "string", "description": "数学或金融表达式"},
				},
				"required": []string{"expression"},
			},
		},
		{
			Name:        "current_time",
			Title:       "当前时间与日期",
			Description: "获取权威的当前日期、星期与时间戳，避免对时间节点或年份做出过时判断。",
			Category:    "builtin",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"utc_offset_hours": map[string]any{"type": "number", "default": 8},
				},
			},
		},
		{
			Name:        "query_past_decisions",
			Title:       "检索历史廷议档案",
			Description: "按关键词检索本地枢机历史决策档案，复用先前已经讨论过的背景约束与核心结论。",
			Category:    "builtin",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"query": map[string]any{"type": "string", "description": "检索关键词"},
					"limit": map[string]any{"type": "integer", "default": 5},
				},
			},
		},
	}
}

var identNonAlnumRe = regexp.MustCompile(`[^a-zA-Z0-9_]+`)

func sanitizeToolIdent(raw string) string {
	s := strings.Trim(identNonAlnumRe.ReplaceAllString(strings.ToLower(strings.TrimSpace(raw)), "_"), "_")
	if len(s) > 48 {
		s = s[:48]
	}
	if s == "" {
		return "tool"
	}
	return s
}

func NormalizeToolsConfig(in ToolsConfig) ToolsConfig {
	def := DefaultToolsConfig()
	if in.MaxSteps < 1 || in.MaxSteps > 6 {
		in.MaxSteps = def.MaxSteps
	}
	if in.BuiltinEnabled == nil {
		in.BuiltinEnabled = def.BuiltinEnabled
	} else {
		for k, v := range def.BuiltinEnabled {
			if _, ok := in.BuiltinEnabled[k]; !ok {
				in.BuiltinEnabled[k] = v
			}
		}
	}
	in.SearXNGURL = strings.TrimSpace(in.SearXNGURL)
	if in.MCPServers == nil {
		in.MCPServers = []MCPServerConfig{}
	}
	for i := range in.MCPServers {
		in.MCPServers[i].ID = sanitizeToolIdent(firstNonEmpty(in.MCPServers[i].ID, in.MCPServers[i].Name, fmt.Sprintf("mcp_%d", i+1)))
		in.MCPServers[i].Name = firstNonEmpty(strings.TrimSpace(in.MCPServers[i].Name), in.MCPServers[i].ID)
		tr := strings.ToLower(strings.TrimSpace(in.MCPServers[i].Transport))
		if tr != "http" && tr != "stdio" {
			tr = "stdio"
		}
		in.MCPServers[i].Transport = tr
		if in.MCPServers[i].TimeoutSec < 5 || in.MCPServers[i].TimeoutSec > 60 {
			in.MCPServers[i].TimeoutSec = 20
		}
	}
	if in.HTTPTools == nil {
		in.HTTPTools = []HTTPToolConfig{}
	}
	for i := range in.HTTPTools {
		in.HTTPTools[i].Name = sanitizeToolIdent(firstNonEmpty(in.HTTPTools[i].Name, in.HTTPTools[i].ID, fmt.Sprintf("http_tool_%d", i+1)))
		in.HTTPTools[i].ID = firstNonEmpty(strings.TrimSpace(in.HTTPTools[i].ID), in.HTTPTools[i].Name)
		m := strings.ToUpper(strings.TrimSpace(in.HTTPTools[i].Method))
		if m != "POST" {
			m = "GET"
		}
		in.HTTPTools[i].Method = m
		if in.HTTPTools[i].Parameters == nil {
			in.HTTPTools[i].Parameters = map[string]any{"type": "object", "properties": map[string]any{}}
		}
	}
	return in
}

// ---------------------------------------------------------------------------
// SSRF Guard
// ---------------------------------------------------------------------------

func isDisallowedIP(ip net.IP) bool {
	if ip == nil {
		return true
	}
	return ip.IsLoopback() || ip.IsPrivate() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || ip.IsMulticast() || ip.IsUnspecified()
}

func ValidateOutboundURL(rawURL string, allowPrivate bool) error {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return fmt.Errorf("无效 URL: %v", err)
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return fmt.Errorf("仅允许 http:// 或 https:// 协议")
	}
	host := strings.ToLower(strings.TrimSpace(u.Hostname()))
	if host == "" {
		return fmt.Errorf("URL 缺少有效主机名")
	}
	if allowPrivate {
		return nil
	}
	if host == "localhost" || host == "localhost.localdomain" || strings.HasSuffix(host, ".local") {
		return fmt.Errorf("安全策略禁止访问本机地址: %s", host)
	}
	if ip := net.ParseIP(host); ip != nil {
		if isDisallowedIP(ip) {
			return fmt.Errorf("安全策略禁止访问内网或保留 IP: %s", host)
		}
		return nil
	}
	ips, err := net.LookupIP(host)
	if err == nil {
		for _, ip := range ips {
			if isDisallowedIP(ip) {
				return fmt.Errorf("安全策略禁止访问内网或环回地址 (%s -> %s)", host, ip.String())
			}
		}
	}
	return nil
}

// ---------------------------------------------------------------------------
// Safe Pure-Go Recursive-Descent Math & Financial Calculator
// ---------------------------------------------------------------------------

type calcParser struct {
	src string
	pos int
}

func (p *calcParser) skipWS() {
	for p.pos < len(p.src) && (p.src[p.pos] == ' ' || p.src[p.pos] == '\t' || p.src[p.pos] == '\n' || p.src[p.pos] == '\r') {
		p.pos++
	}
}

func (p *calcParser) peek() byte {
	p.skipWS()
	if p.pos >= len(p.src) {
		return 0
	}
	return p.src[p.pos]
}

func (p *calcParser) parseExpr() (float64, error) {
	v, err := p.parseTerm()
	if err != nil {
		return 0, err
	}
	for {
		ch := p.peek()
		if ch == '+' {
			p.pos++
			r, err := p.parseTerm()
			if err != nil {
				return 0, err
			}
			v += r
		} else if ch == '-' {
			p.pos++
			r, err := p.parseTerm()
			if err != nil {
				return 0, err
			}
			v -= r
		} else {
			break
		}
	}
	return v, nil
}

func (p *calcParser) parseTerm() (float64, error) {
	v, err := p.parsePower()
	if err != nil {
		return 0, err
	}
	for {
		ch := p.peek()
		if ch == '*' && (p.pos+1 >= len(p.src) || p.src[p.pos+1] != '*') {
			p.pos++
			r, err := p.parsePower()
			if err != nil {
				return 0, err
			}
			v *= r
		} else if ch == '/' {
			p.pos++
			r, err := p.parsePower()
			if err != nil {
				return 0, err
			}
			if r == 0 {
				return 0, fmt.Errorf("除数不能为 0")
			}
			v /= r
		} else if ch == '%' {
			p.pos++
			r, err := p.parsePower()
			if err != nil {
				return 0, err
			}
			if r == 0 {
				return 0, fmt.Errorf("取模除数不能为 0")
			}
			v = math.Mod(v, r)
		} else {
			break
		}
	}
	return v, nil
}

func (p *calcParser) parsePower() (float64, error) {
	base, err := p.parseUnary()
	if err != nil {
		return 0, err
	}
	p.skipWS()
	if p.pos < len(p.src) && p.src[p.pos] == '^' {
		p.pos++
		exp, err := p.parsePower()
		if err != nil {
			return 0, err
		}
		if math.Abs(exp) > 1000 {
			return 0, fmt.Errorf("指数过大，已拒绝计算")
		}
		return math.Pow(base, exp), nil
	}
	if p.pos+1 < len(p.src) && p.src[p.pos] == '*' && p.src[p.pos+1] == '*' {
		p.pos += 2
		exp, err := p.parsePower()
		if err != nil {
			return 0, err
		}
		if math.Abs(exp) > 1000 {
			return 0, fmt.Errorf("指数过大，已拒绝计算")
		}
		return math.Pow(base, exp), nil
	}
	return base, nil
}

func (p *calcParser) parseUnary() (float64, error) {
	ch := p.peek()
	if ch == '+' {
		p.pos++
		return p.parseUnary()
	}
	if ch == '-' {
		p.pos++
		v, err := p.parseUnary()
		return -v, err
	}
	return p.parsePrimary()
}

func (p *calcParser) parsePrimary() (float64, error) {
	ch := p.peek()
	if ch == '(' {
		p.pos++
		v, err := p.parseExpr()
		if err != nil {
			return 0, err
		}
		if p.peek() != ')' {
			return 0, fmt.Errorf("缺少右括号 ')'")
		}
		p.pos++
		return v, nil
	}
	if (ch >= '0' && ch <= '9') || ch == '.' {
		start := p.pos
		for p.pos < len(p.src) {
			c := p.src[p.pos]
			if (c >= '0' && c <= '9') || c == '.' || c == 'e' || c == 'E' || ((c == '+' || c == '-') && p.pos > start && (p.src[p.pos-1] == 'e' || p.src[p.pos-1] == 'E')) {
				p.pos++
			} else {
				break
			}
		}
		v, err := strconv.ParseFloat(p.src[start:p.pos], 64)
		if err != nil {
			return 0, fmt.Errorf("无效数字: %s", p.src[start:p.pos])
		}
		return v, nil
	}
	if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || ch == '_' {
		start := p.pos
		for p.pos < len(p.src) {
			c := p.src[p.pos]
			if (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' {
				p.pos++
			} else {
				break
			}
		}
		name := strings.ToLower(p.src[start:p.pos])
		if p.peek() != '(' {
			switch name {
			case "pi":
				return math.Pi, nil
			case "e":
				return math.E, nil
			default:
				return 0, fmt.Errorf("不支持的标识符: %s", name)
			}
		}
		p.pos++ // '('
		var args []float64
		if p.peek() != ')' {
			for {
				a, err := p.parseExpr()
				if err != nil {
					return 0, err
				}
				args = append(args, a)
				if p.peek() == ',' {
					p.pos++
					continue
				}
				break
			}
		}
		if p.peek() != ')' {
			return 0, fmt.Errorf("函数 %s 缺少右括号", name)
		}
		p.pos++
		return evalMathFunc(name, args)
	}
	return 0, fmt.Errorf("意外字符: %q", ch)
}

func evalMathFunc(name string, args []float64) (float64, error) {
	need := func(n int) error {
		if len(args) != n {
			return fmt.Errorf("函数 %s 需要 %d 个参数", name, n)
		}
		return nil
	}
	switch name {
	case "sqrt":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Sqrt(args[0]), nil
	case "abs":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Abs(args[0]), nil
	case "floor":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Floor(args[0]), nil
	case "ceil":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Ceil(args[0]), nil
	case "log":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Log(args[0]), nil
	case "log10":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Log10(args[0]), nil
	case "exp":
		if err := need(1); err != nil {
			return 0, err
		}
		return math.Exp(args[0]), nil
	case "pow":
		if err := need(2); err != nil {
			return 0, err
		}
		return math.Pow(args[0], args[1]), nil
	case "round":
		if len(args) == 1 {
			return math.Round(args[0]), nil
		}
		if len(args) == 2 {
			f := math.Pow(10, args[1])
			return math.Round(args[0]*f) / f, nil
		}
		return 0, fmt.Errorf("round 需要 1 或 2 个参数")
	case "min":
		if len(args) < 1 {
			return 0, fmt.Errorf("min 至少需要 1 个参数")
		}
		m := args[0]
		for _, a := range args[1:] {
			if a < m {
				m = a
			}
		}
		return m, nil
	case "max":
		if len(args) < 1 {
			return 0, fmt.Errorf("max 至少需要 1 个参数")
		}
		m := args[0]
		for _, a := range args[1:] {
			if a > m {
				m = a
			}
		}
		return m, nil
	case "compound":
		if err := need(3); err != nil {
			return 0, err
		}
		return args[0] * math.Pow(1+args[1], args[2]), nil
	case "pmt":
		if err := need(3); err != nil {
			return 0, err
		}
		r, n, pv := args[0], args[1], args[2]
		if n <= 0 {
			return 0, fmt.Errorf("期数必须大于 0")
		}
		if math.Abs(r) < 1e-12 {
			return pv / n, nil
		}
		f := math.Pow(1+r, n)
		return pv * (r * f) / (f - 1), nil
	default:
		return 0, fmt.Errorf("不支持的函数: %s", name)
	}
}

func SafeCalculate(expr string) (string, error) {
	cleaned := strings.TrimSpace(expr)
	if cleaned == "" || len(cleaned) > 400 {
		return "", fmt.Errorf("表达式为空或过长")
	}
	p := &calcParser{src: cleaned}
	v, err := p.parseExpr()
	if err != nil {
		return "", err
	}
	if p.peek() != 0 {
		return "", fmt.Errorf("表达式存在多余字符: %s", p.src[p.pos:])
	}
	if math.IsNaN(v) || math.IsInf(v, 0) {
		return "", fmt.Errorf("计算结果非有限实数")
	}
	return fmt.Sprintf("%s = %s (精确值: %.10g)", cleaned, strconv.FormatFloat(v, 'f', -1, 64), v), nil
}

// ---------------------------------------------------------------------------
// Built-in Web Search, Fetch URL, Current Time, Past Decisions
// ---------------------------------------------------------------------------

var (
	htmlTitleRe    = regexp.MustCompile(`(?is)<title[^>]*>(.*?)</title>`)
	htmlScriptRe   = regexp.MustCompile(`(?is)<script[^>]*>.*?</script>`)
	htmlStyleRe    = regexp.MustCompile(`(?is)<style[^>]*>.*?</style>`)
	htmlNoScriptRe = regexp.MustCompile(`(?is)<noscript[^>]*>.*?</noscript>`)
	htmlSvgRe      = regexp.MustCompile(`(?is)<svg[^>]*>.*?</svg>`)
	htmlBlockRe    = regexp.MustCompile(`(?i)<(br|p|div|li|h[1-6]|tr)[^>]*>`)
	htmlTagRe      = regexp.MustCompile(`<[^>]+>`)
	ddgLinkRe      = regexp.MustCompile(`(?is)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>`)
	ddgSnipRe      = regexp.MustCompile(`(?is)class="result__snippet"[^>]*>(.*?)</(?:a|div|span)>`)
	httpTplRe      = regexp.MustCompile(`\{\{([^}]+)\}\}`)
)

func htmlToText(raw string) (string, string) {
	title := ""
	if m := htmlTitleRe.FindStringSubmatch(raw); len(m) > 1 {
		title = strings.TrimSpace(html.UnescapeString(strings.Join(strings.Fields(m[1]), " ")))
	}
	s := htmlScriptRe.ReplaceAllString(raw, " ")
	s = htmlStyleRe.ReplaceAllString(s, " ")
	s = htmlNoScriptRe.ReplaceAllString(s, " ")
	s = htmlSvgRe.ReplaceAllString(s, " ")
	s = htmlBlockRe.ReplaceAllString(s, "\n")
	s = htmlTagRe.ReplaceAllString(s, " ")
	s = html.UnescapeString(s)
	var lines []string
	for _, ln := range strings.Split(s, "\n") {
		f := strings.Join(strings.Fields(ln), " ")
		if f != "" {
			lines = append(lines, f)
		}
	}
	return title, strings.Join(lines, "\n")
}

var (
	siteOpRe    = regexp.MustCompile(`(?i)\bsite:\S+`)
	queryTrimRe = regexp.MustCompile(`["'“”()（）\[\]【】]`)
)

func simplifySearchQuery(raw string) string {
	s := siteOpRe.ReplaceAllString(raw, " ")
	s = queryTrimRe.ReplaceAllString(s, " ")
	parts := strings.Fields(s)
	if len(parts) <= 6 {
		return strings.Join(parts, " ")
	}
	return strings.Join(parts[:6], " ")
}

func runWebSearchOnce(ctx context.Context, client *http.Client, ua, q string, maxResults int, searxngURL string) (string, bool) {
	if searxngURL != "" {
		if err := ValidateOutboundURL(searxngURL, true); err == nil {
			u := strings.TrimRight(searxngURL, "/") + "/search?format=json&q=" + url.QueryEscape(q)
			req, _ := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
			req.Header.Set("User-Agent", ua)
			if resp, err := client.Do(req); err == nil {
				defer resp.Body.Close()
				if resp.StatusCode == 200 {
					var data struct {
						Results []struct {
							Title   string `json:"title"`
							URL     string `json:"url"`
							Content string `json:"content"`
						} `json:"results"`
					}
					if json.NewDecoder(resp.Body).Decode(&data) == nil && len(data.Results) > 0 {
						lines := []string{fmt.Sprintf("搜索结果（SearXNG · %s）：", q)}
						for i, r := range data.Results {
							if i >= maxResults {
								break
							}
							lines = append(lines, fmt.Sprintf("%d. **%s**\n   URL: %s\n   摘要: %s", i+1, r.Title, r.URL, truncateRunes(r.Content, 260)))
						}
						return truncateRunes(strings.Join(lines, "\n"), MaxToolOutputChars), true
					}
				}
			}
		}
	}

	type searchItem struct {
		Title   string
		URL     string
		Snippet string
	}
	var items []searchItem

	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, "https://html.duckduckgo.com/html/?q="+url.QueryEscape(q), nil)
	req.Header.Set("User-Agent", ua)
	if resp, err := client.Do(req); err == nil {
		body, _ := io.ReadAll(io.LimitReader(resp.Body, 250*1024))
		resp.Body.Close()
		if resp.StatusCode == 200 {
			bodyStr := string(body)
			links := ddgLinkRe.FindAllStringSubmatch(bodyStr, maxResults)
			snips := ddgSnipRe.FindAllStringSubmatch(bodyStr, maxResults)
			for i, lm := range links {
				title := strings.TrimSpace(html.UnescapeString(htmlTagRe.ReplaceAllString(lm[2], "")))
				snip := ""
				if i < len(snips) {
					snip = strings.TrimSpace(html.UnescapeString(htmlTagRe.ReplaceAllString(snips[i][1], "")))
				}
				if title != "" {
					items = append(items, searchItem{Title: title, URL: html.UnescapeString(lm[1]), Snippet: truncateRunes(snip, 280)})
				}
			}
		}
	}

	if len(items) == 0 {
		req2, _ := http.NewRequestWithContext(ctx, http.MethodGet, "https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q="+url.QueryEscape(q), nil)
		req2.Header.Set("User-Agent", ua)
		if resp, err := client.Do(req2); err == nil {
			var ddg map[string]any
			_ = json.NewDecoder(resp.Body).Decode(&ddg)
			resp.Body.Close()
			if abs := asString(ddg["AbstractText"]); abs != "" {
				items = append(items, searchItem{Title: firstNonEmpty(asString(ddg["Heading"]), q), URL: asString(ddg["AbstractURL"]), Snippet: truncateRunes(abs, 380)})
			}
		}
	}

	if len(items) == 0 {
		return "", false
	}
	lines := []string{fmt.Sprintf("联网搜索结果（关键词：%s）：", q)}
	for i, it := range items {
		if i >= maxResults {
			break
		}
		lines = append(lines, fmt.Sprintf("%d. **%s**\n   URL: %s\n   摘要: %s", i+1, it.Title, it.URL, it.Snippet))
	}
	return truncateRunes(strings.Join(lines, "\n"), MaxToolOutputChars), true
}

func runWebSearch(ctx context.Context, query string, maxResults int, searxngURL string) (string, error) {
	q := strings.TrimSpace(query)
	if q == "" {
		return "", fmt.Errorf("搜索关键词不能为空")
	}
	if maxResults < 1 || maxResults > 8 {
		maxResults = 5
	}
	client := &http.Client{Timeout: 15 * time.Second}
	ua := "Mozilla/5.0 (compatible; AgoraCouncil/2.7)"

	if out, ok := runWebSearchOnce(ctx, client, ua, q, maxResults, searxngURL); ok {
		return out, nil
	}
	simplified := simplifySearchQuery(q)
	if simplified != "" && !strings.EqualFold(simplified, q) {
		if out, ok := runWebSearchOnce(ctx, client, ua, simplified, maxResults, searxngURL); ok {
			return truncateRunes(fmt.Sprintf("（原词“%s”无命中，已自动精简为“%s”重试）\n%s", q, simplified, out), MaxToolOutputChars), nil
		}
	}
	return fmt.Sprintf("未检索到与「%s」直接匹配的公开网页结果（可能受当前网络环境限制）。", q), nil
}

func runFetchURL(ctx context.Context, rawURL string, maxChars int) (string, error) {
	if err := ValidateOutboundURL(rawURL, false); err != nil {
		return "", err
	}
	if maxChars < 500 || maxChars > 12000 {
		maxChars = 4500
	}
	client := &http.Client{
		Timeout: 15 * time.Second,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			if len(via) >= 6 {
				return fmt.Errorf("重定向次数过多")
			}
			return ValidateOutboundURL(req.URL.String(), false)
		},
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "Mozilla/5.0 (compatible; AgoraCouncil/2.7)")
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 400 {
		return "", fmt.Errorf("HTTP %d: 无法读取目标页面", resp.StatusCode)
	}
	rawBytes, _ := io.ReadAll(io.LimitReader(resp.Body, 180*1024))
	bodyStr := string(rawBytes)
	ct := strings.ToLower(resp.Header.Get("Content-Type"))
	if strings.Contains(ct, "html") {
		title, txt := htmlToText(bodyStr)
		head := fmt.Sprintf("来源：%s\n\n", resp.Request.URL.String())
		if title != "" {
			head = fmt.Sprintf("网页标题：%s\n来源：%s\n\n", title, resp.Request.URL.String())
		}
		return truncateRunes(head+txt, maxChars), nil
	}
	return truncateRunes(fmt.Sprintf("来源：%s\n\n%s", resp.Request.URL.String(), bodyStr), maxChars), nil
}

func runCurrentTime(offsetHours float64) string {
	if offsetHours < -12 || offsetHours > 14 {
		offsetHours = 8
	}
	loc := time.FixedZone("CUSTOM", int(offsetHours*3600))
	now := time.Now().In(loc)
	weekdays := []string{"周日", "周一", "周二", "周三", "周四", "周五", "周六"}
	sign := "+"
	if offsetHours < 0 {
		sign = ""
	}
	return fmt.Sprintf("当前时间：%s（%s，UTC%s%g）\nISO 8601：%s",
		now.Format("2006-01-02 15:04:05"), weekdays[int(now.Weekday())], sign, offsetHours, now.Format(time.RFC3339))
}

func runQueryPastDecisions(storage *Storage, query string, limit int) string {
	if storage == nil {
		return "当前未连接历史档案存储。"
	}
	if limit < 1 || limit > 10 {
		limit = 5
	}
	qTokens := strings.Fields(strings.ToLower(strings.TrimSpace(query)))
	rows := storage.ListSessions(50)
	var matched []map[string]any
	for _, r := range rows {
		hay := strings.ToLower(asString(r["title"]) + " " + asString(r["question"]))
		ok := true
		for _, tok := range qTokens {
			if !strings.Contains(hay, tok) {
				ok = false
				break
			}
		}
		if ok {
			matched = append(matched, r)
			if len(matched) >= limit {
				break
			}
		}
	}
	if len(matched) == 0 {
		return fmt.Sprintf("历史档案中未找到与「%s」相关的决策记录。", query)
	}
	lines := []string{fmt.Sprintf("检索到 %d 条相关历史决策档案：", len(matched))}
	for i, r := range matched {
		sid := asString(r["session_id"])
		sess := storage.GetSession(sid)
		synTxt := ""
		if sess != nil {
			if syn, ok := sess["synthesis"].(map[string]any); ok {
				synTxt = strings.ReplaceAll(truncateRunes(asString(syn["content"]), 300), "\n", " ")
			}
		}
		lines = append(lines, fmt.Sprintf("%d. [%s] %s（共识度 %v%%）\n   结论摘录：%s",
			i+1, sid, truncateRunes(asString(r["question"]), 80), r["consensus_index"], firstNonEmpty(synTxt, "暂无摘要")))
	}
	return truncateRunes(strings.Join(lines, "\n"), MaxToolOutputChars)
}

func runCustomHTTPTool(ctx context.Context, cfg HTTPToolConfig, args map[string]any) (string, error) {
	rawURL := strings.TrimSpace(cfg.URL)
	if rawURL == "" {
		return "", fmt.Errorf("HTTP 工具缺少目标 URL")
	}
	finalURL := httpTplRe.ReplaceAllStringFunc(rawURL, func(m string) string {
		k := strings.TrimSpace(strings.TrimSuffix(strings.TrimPrefix(m, "{{"), "}}"))
		return url.QueryEscape(asString(args[k]))
	})
	if err := ValidateOutboundURL(finalURL, cfg.AllowPrivateNetwork); err != nil {
		return "", err
	}
	var req *http.Request
	var err error
	if strings.ToUpper(cfg.Method) == "POST" {
		b, _ := json.Marshal(args)
		req, err = http.NewRequestWithContext(ctx, http.MethodPost, finalURL, bytes.NewReader(b))
		if err == nil {
			req.Header.Set("Content-Type", "application/json")
		}
	} else {
		if !strings.Contains(rawURL, "{{") && len(args) > 0 {
			vals := url.Values{}
			for k, v := range args {
				vals.Set(k, fmt.Sprintf("%v", v))
			}
			sep := "?"
			if strings.Contains(finalURL, "?") {
				sep = "&"
			}
			finalURL += sep + vals.Encode()
		}
		req, err = http.NewRequestWithContext(ctx, http.MethodGet, finalURL, nil)
	}
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "AgoraCouncil/2.7")
	for k, v := range cfg.Headers {
		req.Header.Set(k, v)
	}
	client := &http.Client{Timeout: 18 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 128*1024))
	if resp.StatusCode >= 400 {
		return "", fmt.Errorf("HTTP %d: %s", resp.StatusCode, truncateRunes(string(body), 300))
	}
	return truncateRunes(string(body), MaxToolOutputChars), nil
}

// ---------------------------------------------------------------------------
// External MCP Client (stdio & Streamable HTTP JSON-RPC 2.0)
// ---------------------------------------------------------------------------

func extractMCPContentText(res any) (string, error) {
	m, ok := res.(map[string]any)
	if !ok {
		b, _ := json.Marshal(res)
		return string(b), nil
	}
	if content, ok := m["content"].([]any); ok {
		var parts []string
		for _, item := range content {
			if obj, ok := item.(map[string]any); ok {
				if t := asString(obj["text"]); t != "" {
					parts = append(parts, t)
				} else {
					b, _ := json.Marshal(obj)
					parts = append(parts, string(b))
				}
			} else {
				parts = append(parts, fmt.Sprintf("%v", item))
			}
		}
		txt := strings.TrimSpace(strings.Join(parts, "\n"))
		if isErr, _ := m["isError"].(bool); isErr {
			return "", fmt.Errorf("%s", firstNonEmpty(txt, "外部 MCP 工具返回错误"))
		}
		return txt, nil
	}
	b, _ := json.Marshal(m)
	return string(b), nil
}

func mcpStdioRPCCall(ctx context.Context, srv MCPServerConfig, rpcMethod string, rpcParams map[string]any) (any, error) {
	if strings.TrimSpace(srv.Command) == "" {
		return nil, fmt.Errorf("stdio MCP 服务器缺少 command 配置")
	}
	timeout := time.Duration(maxInt(5, srv.TimeoutSec)) * time.Second
	cctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()

	cmd := exec.CommandContext(cctx, srv.Command, srv.Args...)
	hideSubprocessWindow(cmd)
	env := append([]string{}, os.Environ()...)
	for k, v := range srv.Env {
		env = append(env, k+"="+v)
	}
	env = append(env, fmt.Sprintf("%s=%d", DepthEnvVar, CurrentCallDepth()+1))
	cmd.Env = env

	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, err
	}
	var stderrBuf bytes.Buffer
	cmd.Stderr = &stderrBuf

	if err := cmd.Start(); err != nil {
		return nil, err
	}
	defer func() {
		_ = stdin.Close()
		if cmd.Process != nil {
			_ = cmd.Process.Kill()
		}
		_ = cmd.Wait()
	}()

	send := func(obj map[string]any) error {
		b, _ := json.Marshal(obj)
		_, err := io.WriteString(stdin, string(b)+"\n")
		return err
	}
	scanner := bufio.NewScanner(stdout)
	scanner.Buffer(make([]byte, 64*1024), 4*1024*1024)
	recvID := func(expected int) (map[string]any, error) {
		for scanner.Scan() {
			ln := strings.TrimSpace(scanner.Text())
			if ln == "" {
				continue
			}
			var msg map[string]any
			if json.Unmarshal([]byte(ln), &msg) != nil {
				continue
			}
			if idNum, ok := msg["id"].(float64); ok && int(idNum) == expected {
				return msg, nil
			}
		}
		errTxt := strings.TrimSpace(stderrBuf.String())
		if errTxt != "" {
			return nil, fmt.Errorf("MCP 子进程提前退出: %s", truncateRunes(errTxt, 260))
		}
		return nil, fmt.Errorf("MCP 子进程提前退出")
	}

	if err := send(map[string]any{
		"jsonrpc": "2.0",
		"id":      1,
		"method":  "initialize",
		"params": map[string]any{
			"protocolVersion": "2024-11-05",
			"capabilities":    map[string]any{},
			"clientInfo":      map[string]any{"name": "agora-council-client", "version": Version},
		},
	}); err != nil {
		return nil, err
	}
	initResp, err := recvID(1)
	if err != nil {
		return nil, err
	}
	if errObj, ok := initResp["error"]; ok && errObj != nil {
		return nil, fmt.Errorf("MCP initialize 错误: %v", errObj)
	}
	_ = send(map[string]any{"jsonrpc": "2.0", "method": "notifications/initialized", "params": map[string]any{}})
	if err := send(map[string]any{"jsonrpc": "2.0", "id": 2, "method": rpcMethod, "params": rpcParams}); err != nil {
		return nil, err
	}
	callResp, err := recvID(2)
	if err != nil {
		return nil, err
	}
	if errObj, ok := callResp["error"].(map[string]any); ok {
		return nil, fmt.Errorf("%s", firstNonEmpty(asString(errObj["message"]), fmt.Sprintf("%v", errObj)))
	}
	return callResp["result"], nil
}

func mcpHTTPRPCCall(ctx context.Context, srv MCPServerConfig, rpcMethod string, rpcParams map[string]any) (any, error) {
	if strings.TrimSpace(srv.URL) == "" {
		return nil, fmt.Errorf("HTTP MCP 服务器缺少 url 配置")
	}
	if err := ValidateOutboundURL(srv.URL, true); err != nil {
		return nil, err
	}
	timeout := time.Duration(maxInt(5, srv.TimeoutSec)) * time.Second
	client := &http.Client{Timeout: timeout}

	doPost := func(payload map[string]any, sid string) (map[string]any, string, error) {
		b, _ := json.Marshal(payload)
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, srv.URL, bytes.NewReader(b))
		if err != nil {
			return nil, "", err
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		req.Header.Set(DepthHTTPHeader, strconv.Itoa(CurrentCallDepth()+1))
		if sid != "" {
			req.Header.Set("Mcp-Session-Id", sid)
		}
		for k, v := range srv.Headers {
			req.Header.Set(k, v)
		}
		resp, err := client.Do(req)
		if err != nil {
			return nil, "", err
		}
		defer resp.Body.Close()
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 2*1024*1024))
		if resp.StatusCode >= 400 {
			return nil, "", fmt.Errorf("HTTP MCP %d: %s", resp.StatusCode, truncateRunes(string(raw), 240))
		}
		outSID := resp.Header.Get("Mcp-Session-Id")
		ct := strings.ToLower(resp.Header.Get("Content-Type"))
		if strings.Contains(ct, "text/event-stream") {
			for _, ln := range strings.Split(string(raw), "\n") {
				if strings.HasPrefix(ln, "data:") {
					piece := strings.TrimSpace(strings.TrimPrefix(ln, "data:"))
					var parsed map[string]any
					if json.Unmarshal([]byte(piece), &parsed) == nil {
						if _, hasR := parsed["result"]; hasR {
							return parsed, outSID, nil
						}
						if _, hasE := parsed["error"]; hasE {
							return parsed, outSID, nil
						}
					}
				}
			}
			return nil, outSID, fmt.Errorf("HTTP MCP SSE 响应中未找到 JSON-RPC 结果")
		}
		var parsed map[string]any
		if err := json.Unmarshal(raw, &parsed); err != nil {
			return nil, outSID, err
		}
		return parsed, outSID, nil
	}

	_, sid, err := doPost(map[string]any{
		"jsonrpc": "2.0",
		"id":      1,
		"method":  "initialize",
		"params": map[string]any{
			"protocolVersion": "2024-11-05",
			"capabilities":    map[string]any{},
			"clientInfo":      map[string]any{"name": "agora-council-client", "version": Version},
		},
	}, "")
	if err != nil {
		return nil, err
	}
	resp, _, err := doPost(map[string]any{"jsonrpc": "2.0", "id": 2, "method": rpcMethod, "params": rpcParams}, sid)
	if err != nil {
		return nil, err
	}
	if errObj, ok := resp["error"].(map[string]any); ok {
		return nil, fmt.Errorf("%s", firstNonEmpty(asString(errObj["message"]), fmt.Sprintf("%v", errObj)))
	}
	return resp["result"], nil
}

func DiscoverMCPServerTools(ctx context.Context, srv MCPServerConfig) map[string]any {
	t0 := time.Now()
	var res any
	var err error
	if strings.ToLower(srv.Transport) == "http" {
		res, err = mcpHTTPRPCCall(ctx, srv, "tools/list", map[string]any{})
	} else {
		res, err = mcpStdioRPCCall(ctx, srv, "tools/list", map[string]any{})
	}
	lat := int(time.Since(t0).Milliseconds())
	if err != nil {
		return map[string]any{"ok": false, "latency_ms": lat, "tools": []any{}, "message": err.Error()}
	}
	var tools []map[string]any
	if m, ok := res.(map[string]any); ok {
		if rawList, ok := m["tools"].([]any); ok {
			for _, item := range rawList {
				if obj, ok := item.(map[string]any); ok && asString(obj["name"]) != "" {
					schema, _ := obj["inputSchema"].(map[string]any)
					if schema == nil {
						schema = map[string]any{"type": "object", "properties": map[string]any{}}
					}
					tools = append(tools, map[string]any{
						"name":        asString(obj["name"]),
						"description": asString(obj["description"]),
						"inputSchema": schema,
					})
				}
			}
		}
	}
	return map[string]any{
		"ok":         true,
		"latency_ms": lat,
		"tools":      tools,
		"message":    fmt.Sprintf("成功发现 %d 个外部 MCP 工具", len(tools)),
	}
}

// ---------------------------------------------------------------------------
// Unified ToolRegistry
// ---------------------------------------------------------------------------

type mcpToolRoute struct {
	Server   MCPServerConfig
	OrigName string
}

type ToolRegistry struct {
	Cfg        ToolsConfig
	Storage    *Storage
	Order      []string
	Specs      map[string]ToolSpec
	httpRoutes map[string]HTTPToolConfig
	mcpRoutes  map[string]mcpToolRoute
}

func NewToolRegistry(cfg ToolsConfig, storage *Storage) *ToolRegistry {
	norm := NormalizeToolsConfig(cfg)
	reg := &ToolRegistry{
		Cfg:        norm,
		Storage:    storage,
		Specs:      map[string]ToolSpec{},
		httpRoutes: map[string]HTTPToolConfig{},
		mcpRoutes:  map[string]mcpToolRoute{},
	}
	for _, sp := range BuiltinToolSpecs() {
		if norm.BuiltinEnabled[sp.Name] {
			reg.addSpec(sp)
		}
	}
	for _, ht := range norm.HTTPTools {
		if !ht.Enabled || strings.TrimSpace(ht.URL) == "" {
			continue
		}
		name := sanitizeToolIdent(ht.Name)
		if _, exists := reg.Specs[name]; exists {
			name = "http_" + name
		}
		reg.httpRoutes[name] = ht
		reg.addSpec(ToolSpec{
			Name:        name,
			Title:       firstNonEmpty(ht.Name, name),
			Description: firstNonEmpty(ht.Description, "外部 HTTP 工具 "+name),
			Category:    "http",
			Parameters:  ht.Parameters,
		})
	}
	return reg
}

func (r *ToolRegistry) addSpec(sp ToolSpec) {
	if _, exists := r.Specs[sp.Name]; !exists {
		r.Order = append(r.Order, sp.Name)
	}
	r.Specs[sp.Name] = sp
}

func (r *ToolRegistry) LoadMCPTools(ctx context.Context, forceRefresh bool) {
	var wg sync.WaitGroup
	var mu sync.Mutex
	for _, srv := range r.Cfg.MCPServers {
		if !srv.Enabled {
			continue
		}
		srv := srv
		wg.Add(1)
		go func() {
			defer wg.Done()
			tools := srv.CachedTools
			if forceRefresh || len(tools) == 0 {
				res := DiscoverMCPServerTools(ctx, srv)
				if ok, _ := res["ok"].(bool); ok {
					if list, ok := res["tools"].([]map[string]any); ok {
						tools = list
					}
				}
			}
			sid := sanitizeToolIdent(firstNonEmpty(srv.ID, srv.Name, "mcp"))
			mu.Lock()
			defer mu.Unlock()
			for _, t := range tools {
				orig := strings.TrimSpace(asString(t["name"]))
				if orig == "" {
					continue
				}
				full := fmt.Sprintf("mcp__%s__%s", sid, sanitizeToolIdent(orig))
				schema, _ := t["inputSchema"].(map[string]any)
				if schema == nil {
					schema = map[string]any{"type": "object", "properties": map[string]any{}}
				}
				r.mcpRoutes[full] = mcpToolRoute{Server: srv, OrigName: orig}
				r.addSpec(ToolSpec{
					Name:         full,
					Title:        fmt.Sprintf("[%s] %s", firstNonEmpty(srv.Name, sid), orig),
					Description:  firstNonEmpty(asString(t["description"]), "外部 MCP 工具 "+orig),
					Category:     "mcp",
					ServerID:     sid,
					OriginalName: orig,
					Parameters:   schema,
				})
			}
		}()
	}
	wg.Wait()
}

func (r *ToolRegistry) FilterAllowed(allowed []string) {
	if len(allowed) == 0 {
		return
	}
	allow := map[string]bool{}
	for _, a := range allowed {
		if s := strings.TrimSpace(a); s != "" {
			allow[s] = true
		}
	}
	if len(allow) == 0 {
		return
	}
	var nextOrder []string
	nextSpecs := map[string]ToolSpec{}
	for _, k := range r.Order {
		if allow[k] {
			nextOrder = append(nextOrder, k)
			nextSpecs[k] = r.Specs[k]
		}
	}
	r.Order = nextOrder
	r.Specs = nextSpecs
}

func (r *ToolRegistry) List() []ToolSpec {
	out := make([]ToolSpec, 0, len(r.Order))
	for _, k := range r.Order {
		if sp, ok := r.Specs[k]; ok {
			out = append(out, sp)
		}
	}
	return out
}

func (r *ToolRegistry) ToOpenAITools() []map[string]any {
	out := make([]map[string]any, 0, len(r.Order))
	for _, sp := range r.List() {
		out = append(out, map[string]any{
			"type": "function",
			"function": map[string]any{
				"name":        sp.Name,
				"description": sp.Description,
				"parameters":  sp.Parameters,
			},
		})
	}
	return out
}

func (r *ToolRegistry) ToAnthropicTools() []map[string]any {
	out := make([]map[string]any, 0, len(r.Order))
	for _, sp := range r.List() {
		out = append(out, map[string]any{
			"name":         sp.Name,
			"description":  sp.Description,
			"input_schema": sp.Parameters,
		})
	}
	return out
}

func (r *ToolRegistry) ToPromptInstructions() string {
	specs := r.List()
	if len(specs) == 0 {
		return ""
	}
	lines := []string{
		"【可自主调用的核验工具】当你需要核实最新事实、查阅网页、计算精确数字或检索外部服务时，可输出一个或多个如下格式的标签：",
		`<tool_call>{"name": "工具名", "arguments": {参数JSON}}</tool_call>`,
		"若输出了 <tool_call>，系统会自动执行并将结果回传给你再完成最终回答；若无需查证，请直接输出最终正文，不要输出该标签。",
		"当前可用工具清单：",
	}
	for _, sp := range specs {
		lines = append(lines, fmt.Sprintf("- `%s`：%s", sp.Name, sp.Description))
	}
	return strings.Join(lines, "\n")
}

func (r *ToolRegistry) Execute(ctx context.Context, name string, args map[string]any) ToolTrace {
	t0 := time.Now()
	if args == nil {
		args = map[string]any{}
	}
	if _, ok := r.Specs[name]; !ok {
		return ToolTrace{
			ToolName:  name,
			Arguments: args,
			OK:        false,
			Output:    "未知或未启用的工具: " + name,
			LatencyMs: int(time.Since(t0).Milliseconds()),
		}
	}

	var out string
	var err error
	switch name {
	case "web_search":
		maxR := 5
		if f, ok := args["max_results"].(float64); ok && f > 0 {
			maxR = int(f)
		}
		out, err = runWebSearch(ctx, asString(args["query"]), maxR, r.Cfg.SearXNGURL)
	case "fetch_url":
		maxC := 4500
		if f, ok := args["max_chars"].(float64); ok && f > 0 {
			maxC = int(f)
		}
		out, err = runFetchURL(ctx, asString(args["url"]), maxC)
	case "calculate":
		out, err = SafeCalculate(asString(args["expression"]))
	case "current_time":
		off := 8.0
		if f, ok := args["utc_offset_hours"].(float64); ok {
			off = f
		}
		out = runCurrentTime(off)
	case "query_past_decisions":
		lim := 5
		if f, ok := args["limit"].(float64); ok && f > 0 {
			lim = int(f)
		}
		out = runQueryPastDecisions(r.Storage, asString(args["query"]), lim)
	default:
		if ht, ok := r.httpRoutes[name]; ok {
			out, err = runCustomHTTPTool(ctx, ht, args)
		} else if mr, ok := r.mcpRoutes[name]; ok {
			var res any
			if strings.ToLower(mr.Server.Transport) == "http" {
				res, err = mcpHTTPRPCCall(ctx, mr.Server, "tools/call", map[string]any{"name": mr.OrigName, "arguments": args})
			} else {
				res, err = mcpStdioRPCCall(ctx, mr.Server, "tools/call", map[string]any{"name": mr.OrigName, "arguments": args})
			}
			if err == nil {
				out, err = extractMCPContentText(res)
			}
		} else {
			err = fmt.Errorf("工具路由缺失: %s", name)
		}
	}

	lat := int(time.Since(t0).Milliseconds())
	if err != nil {
		return ToolTrace{
			ToolName:  name,
			Arguments: args,
			OK:        false,
			Output:    "工具执行失败: " + err.Error(),
			LatencyMs: lat,
		}
	}
	return ToolTrace{
		ToolName:  name,
		Arguments: args,
		OK:        true,
		Output:    truncateRunes(out, MaxToolOutputChars),
		LatencyMs: lat,
	}
}

// ---------------------------------------------------------------------------
// Universal <tool_call> Parser & Stripper
// ---------------------------------------------------------------------------

var inlineToolCallRe = regexp.MustCompile(`(?is)<tool_call>\s*(\{.*?\})\s*</tool_call>`)

type inlineToolReq struct {
	Name      string
	Arguments map[string]any
}

func ParseInlineToolCalls(text string) []inlineToolReq {
	matches := inlineToolCallRe.FindAllStringSubmatch(text, 8)
	var out []inlineToolReq
	for _, m := range matches {
		if len(m) < 2 {
			continue
		}
		var obj map[string]any
		if json.Unmarshal([]byte(m[1]), &obj) != nil {
			continue
		}
		name := strings.TrimSpace(asString(obj["name"]))
		if name == "" {
			continue
		}
		args, _ := obj["arguments"].(map[string]any)
		if args == nil {
			args = map[string]any{}
		}
		out = append(out, inlineToolReq{Name: name, Arguments: args})
	}
	return out
}

func StripInlineToolCalls(text string) string {
	return strings.TrimSpace(inlineToolCallRe.ReplaceAllString(text, ""))
}

func truncateRunes(s string, maxLen int) string {
	r := []rune(s)
	if len(r) <= maxLen {
		return s
	}
	return string(r[:maxLen])
}

// ---------------------------------------------------------------------------
// LLM Tool-Calling Loop (OpenAI Native + Anthropic Native + Universal Fallback)
// ---------------------------------------------------------------------------

func mergeLLMUsage(acc *LLMResult, step LLMResult) {
	acc.InputTokens += step.InputTokens
	acc.OutputTokens += step.OutputTokens
	acc.CacheReadTokens += step.CacheReadTokens
	acc.CacheWriteTokens += step.CacheWriteTokens
	acc.ReasoningTokens += step.ReasoningTokens
	acc.Tokens += step.Tokens
	acc.LatencyMs += step.LatencyMs
	acc.ExactUsage = acc.ExactUsage || step.ExactUsage
	if step.Reasoning != "" {
		if acc.Reasoning == "" {
			acc.Reasoning = step.Reasoning
		} else {
			acc.Reasoning += "\n" + step.Reasoning
		}
	}
}

func CallLiveModelWithTools(
	ctx context.Context,
	ep ResolvedEndpoint,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	reg *ToolRegistry,
	maxSteps int,
	onChunk func(string),
	onToolEvent func(kind string, tr ToolTrace),
	bridge *BridgeHub,
) (LLMResult, []ToolTrace) {
	if reg == nil || len(reg.List()) == 0 {
		return CallLiveModel(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, onChunk, bridge), nil
	}
	if maxSteps < 1 || maxSteps > 6 {
		maxSteps = 3
	}
	proto := ProviderCatalog[ep.Provider].Protocol
	if proto == "subscription_cli" {
		return runUniversalToolLoop(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, reg, maxSteps, onChunk, onToolEvent, bridge)
	}
	if proto == "anthropic" {
		res, traces, fb := runAnthropicNativeToolLoop(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, reg, maxSteps, onChunk, onToolEvent)
		if !fb {
			return res, traces
		}
	} else {
		res, traces, fb := runOpenAINativeToolLoop(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, reg, maxSteps, onChunk, onToolEvent)
		if !fb {
			return res, traces
		}
	}
	return runUniversalToolLoop(ctx, ep, sysPrompt, usrPrompt, temp, maxTokens, reg, maxSteps, onChunk, onToolEvent, bridge)
}

func runUniversalToolLoop(
	ctx context.Context,
	ep ResolvedEndpoint,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	reg *ToolRegistry,
	maxSteps int,
	onChunk func(string),
	onToolEvent func(kind string, tr ToolTrace),
	bridge *BridgeHub,
) (LLMResult, []ToolTrace) {
	guide := reg.ToPromptInstructions()
	augSys := strings.TrimSpace(sysPrompt + "\n\n" + guide)
	curUser := usrPrompt
	var traces []ToolTrace
	var acc LLMResult

	for step := 0; step <= maxSteps; step++ {
		if ctx.Err() != nil {
			acc.Error = ctx.Err().Error()
			return acc, traces
		}
		isFinal := step == maxSteps
		stepSys := augSys
		var cb func(string)
		if isFinal {
			stepSys = sysPrompt
			cb = onChunk
		}
		stepRes := CallLiveModel(ctx, ep, stepSys, curUser, temp, maxTokens, cb, bridge)
		mergeLLMUsage(&acc, stepRes)
		if stepRes.Error != "" {
			acc.Error = stepRes.Error
			acc.Content = StripInlineToolCalls(stepRes.Content)
			return acc, traces
		}
		var calls []inlineToolReq
		if !isFinal {
			calls = ParseInlineToolCalls(stepRes.Content)
		}
		if len(calls) == 0 {
			finalTxt := firstNonEmpty(StripInlineToolCalls(stepRes.Content), stepRes.Content)
			acc.Content = finalTxt
			if !isFinal && onChunk != nil && finalTxt != "" {
				onChunk(finalTxt)
			}
			return acc, traces
		}

		var blocks []string
		for idx, c := range calls {
			if idx >= 4 {
				break
			}
			cid := fmt.Sprintf("tc_%d_%d", step, idx)
			if onToolEvent != nil {
				onToolEvent("tool_call", ToolTrace{CallID: cid, ToolName: c.Name, Arguments: c.Arguments})
			}
			tr := reg.Execute(ctx, c.Name, c.Arguments)
			tr.CallID = cid
			traces = append(traces, tr)
			if onToolEvent != nil {
				onToolEvent("tool_result", tr)
			}
			blocks = append(blocks, fmt.Sprintf(`<tool_result name="%s" ok="%v">%s</tool_result>`, c.Name, tr.OK, "\n"+tr.Output+"\n"))
		}
		curUser = curUser + "\n\n【你刚才请求的工具查证结果】\n" + strings.Join(blocks, "\n\n") +
			"\n\n请基于上述真实工具返回结果继续完成你的分析；如仍需查证可再发 <tool_call>，否则请直接输出最终中文正文（不要再包含 <tool_call> 标签）。"
	}
	return acc, traces
}

func runOpenAINativeToolLoop(
	ctx context.Context,
	ep ResolvedEndpoint,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	reg *ToolRegistry,
	maxSteps int,
	onChunk func(string),
	onToolEvent func(kind string, tr ToolTrace),
) (LLMResult, []ToolTrace, bool) {
	endpoint := strings.TrimRight(ep.Transport, "/") + "/chat/completions"
	var msgs []map[string]any
	if sysPrompt != "" {
		msgs = append(msgs, map[string]any{"role": "system", "content": sysPrompt})
	}
	msgs = append(msgs, map[string]any{"role": "user", "content": usrPrompt})

	toolsSchema := reg.ToOpenAITools()
	lowM := strings.ToLower(ep.Model)
	isReason := strings.Contains(lowM, "o1") || strings.Contains(lowM, "o3") || strings.Contains(lowM, "o4") || strings.Contains(lowM, "reasoner") || strings.Contains(lowM, "qwq")
	client := &http.Client{Timeout: 150 * time.Second}

	var traces []ToolTrace
	var acc LLMResult

	for step := 0; step <= maxSteps; step++ {
		t0 := time.Now()
		allowTools := step < maxSteps && len(toolsSchema) > 0
		body := map[string]any{"model": ep.Model, "messages": msgs, "stream": false}
		if !isReason {
			body["temperature"] = temp
			body["max_tokens"] = maxInt(maxTokens, 8192)
		}
		if allowTools {
			body["tools"] = toolsSchema
			body["tool_choice"] = "auto"
		}
		rawBody, _ := json.Marshal(body)
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(rawBody))
		if err != nil {
			acc.Error = err.Error()
			return acc, traces, false
		}
		req.Header.Set("Content-Type", "application/json")
		if ep.KeyOrBin != "" {
			req.Header.Set("Authorization", "Bearer "+ep.KeyOrBin)
		}
		if ep.Provider == "openrouter" {
			req.Header.Set("HTTP-Referer", "https://agora-council.local")
			req.Header.Set("X-Title", "Agora Council")
		}
		resp, err := client.Do(req)
		elapsed := int(time.Since(t0).Milliseconds())
		if err != nil {
			acc.LatencyMs += elapsed
			acc.Error = err.Error()
			return acc, traces, false
		}
		respBytes, _ := io.ReadAll(io.LimitReader(resp.Body, 4*1024*1024))
		resp.Body.Close()

		if resp.StatusCode >= 400 {
			errTxt := truncateRunes(string(respBytes), 400)
			lowErr := strings.ToLower(errTxt)
			if step == 0 && (resp.StatusCode == 400 || resp.StatusCode == 404 || resp.StatusCode == 422) &&
				(strings.Contains(lowErr, "tool") || strings.Contains(lowErr, "function") || strings.Contains(lowErr, "unsupported") || strings.Contains(lowErr, "invalid")) {
				return LLMResult{}, nil, true
			}
			acc.LatencyMs += elapsed
			acc.Error = fmt.Sprintf("HTTP %d: %s", resp.StatusCode, errTxt)
			return acc, traces, false
		}

		var data map[string]any
		if err := json.Unmarshal(respBytes, &data); err != nil {
			acc.LatencyMs += elapsed
			acc.Error = err.Error()
			return acc, traces, false
		}

		stepRes := LLMResult{LatencyMs: elapsed}
		if usage, ok := data["usage"].(map[string]any); ok {
			pt := firstPositiveInt(usage["prompt_tokens"], usage["input_tokens"])
			ct := firstPositiveInt(usage["completion_tokens"], usage["output_tokens"])
			if pt > 0 || ct > 0 {
				stepRes.ExactUsage = true
				cr := firstPositiveInt(usage["prompt_cache_hit_tokens"], usage["cache_read_input_tokens"])
				cw := firstPositiveInt(usage["cache_creation_input_tokens"])
				stepRes.CacheReadTokens = cr
				stepRes.CacheWriteTokens = cw
				stepRes.InputTokens = maxInt(0, pt-cr-cw)
				stepRes.OutputTokens = ct
				stepRes.Tokens = stepRes.InputTokens + ct + cr + cw
			}
		}

		choices, _ := data["choices"].([]any)
		if len(choices) == 0 {
			mergeLLMUsage(&acc, stepRes)
			acc.Error = "模型返回为空（无 choices）"
			return acc, traces, false
		}
		ch0, _ := choices[0].(map[string]any)
		msg, _ := ch0["message"].(map[string]any)
		content := strings.TrimSpace(asString(msg["content"]))
		reasoning := strings.TrimSpace(firstNonEmpty(asString(msg["reasoning_content"]), asString(msg["reasoning"])))
		stepRes.Reasoning = reasoning
		if !stepRes.ExactUsage {
			mb, _ := json.Marshal(msgs)
			stepRes.InputTokens = EstimateTextTokens(string(mb))
			stepRes.OutputTokens = EstimateTextTokens(content) + EstimateTextTokens(reasoning)
			stepRes.Tokens = maxInt(1, stepRes.InputTokens+stepRes.OutputTokens)
		}
		mergeLLMUsage(&acc, stepRes)

		rawTCs, _ := msg["tool_calls"].([]any)
		if len(rawTCs) == 0 || !allowTools {
			acc.Content = content
			if onChunk != nil && content != "" {
				onChunk(content)
			}
			return acc, traces, false
		}

		msgs = append(msgs, map[string]any{
			"role":       "assistant",
			"content":    asString(msg["content"]),
			"tool_calls": rawTCs,
		})
		for idx, item := range rawTCs {
			if idx >= 5 {
				break
			}
			tcObj, _ := item.(map[string]any)
			cid := firstNonEmpty(asString(tcObj["id"]), fmt.Sprintf("call_%d_%d", step, idx))
			fn, _ := tcObj["function"].(map[string]any)
			tName := strings.TrimSpace(asString(fn["name"]))
			argsMap := map[string]any{}
			if argStr, ok := fn["arguments"].(string); ok && strings.TrimSpace(argStr) != "" {
				_ = json.Unmarshal([]byte(argStr), &argsMap)
			} else if am, ok := fn["arguments"].(map[string]any); ok {
				argsMap = am
			}
			if onToolEvent != nil {
				onToolEvent("tool_call", ToolTrace{CallID: cid, ToolName: tName, Arguments: argsMap})
			}
			tr := reg.Execute(ctx, tName, argsMap)
			tr.CallID = cid
			traces = append(traces, tr)
			if onToolEvent != nil {
				onToolEvent("tool_result", tr)
			}
			msgs = append(msgs, map[string]any{
				"role":         "tool",
				"tool_call_id": cid,
				"name":         tName,
				"content":      tr.Output,
			})
		}
	}
	return acc, traces, false
}

func runAnthropicNativeToolLoop(
	ctx context.Context,
	ep ResolvedEndpoint,
	sysPrompt, usrPrompt string,
	temp float64,
	maxTokens int,
	reg *ToolRegistry,
	maxSteps int,
	onChunk func(string),
	onToolEvent func(kind string, tr ToolTrace),
) (LLMResult, []ToolTrace, bool) {
	endpoint := strings.TrimRight(ep.Transport, "/") + "/messages"
	msgs := []map[string]any{{"role": "user", "content": usrPrompt}}
	toolsSchema := reg.ToAnthropicTools()
	client := &http.Client{Timeout: 150 * time.Second}

	var traces []ToolTrace
	var acc LLMResult

	for step := 0; step <= maxSteps; step++ {
		t0 := time.Now()
		allowTools := step < maxSteps && len(toolsSchema) > 0
		body := map[string]any{
			"model":       ep.Model,
			"max_tokens":  maxInt(maxTokens, 4096),
			"temperature": math.Min(1.0, temp),
			"messages":    msgs,
		}
		if sysPrompt != "" {
			body["system"] = sysPrompt
		}
		if allowTools {
			body["tools"] = toolsSchema
		}
		rawBody, _ := json.Marshal(body)
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(rawBody))
		if err != nil {
			acc.Error = err.Error()
			return acc, traces, false
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("x-api-key", ep.KeyOrBin)
		req.Header.Set("anthropic-version", "2023-06-01")

		resp, err := client.Do(req)
		elapsed := int(time.Since(t0).Milliseconds())
		if err != nil {
			acc.LatencyMs += elapsed
			acc.Error = err.Error()
			return acc, traces, false
		}
		respBytes, _ := io.ReadAll(io.LimitReader(resp.Body, 4*1024*1024))
		resp.Body.Close()

		if resp.StatusCode >= 400 {
			errTxt := truncateRunes(string(respBytes), 400)
			if step == 0 && (resp.StatusCode == 400 || resp.StatusCode == 422) && strings.Contains(strings.ToLower(errTxt), "tool") {
				return LLMResult{}, nil, true
			}
			acc.LatencyMs += elapsed
			acc.Error = fmt.Sprintf("HTTP %d: %s", resp.StatusCode, errTxt)
			return acc, traces, false
		}
		var data map[string]any
		if err := json.Unmarshal(respBytes, &data); err != nil {
			acc.LatencyMs += elapsed
			acc.Error = err.Error()
			return acc, traces, false
		}
		stepRes := LLMResult{LatencyMs: elapsed}
		if usage, ok := data["usage"].(map[string]any); ok {
			stepRes.InputTokens = firstPositiveInt(usage["input_tokens"])
			stepRes.OutputTokens = firstPositiveInt(usage["output_tokens"])
			stepRes.CacheReadTokens = firstPositiveInt(usage["cache_read_input_tokens"])
			stepRes.CacheWriteTokens = firstPositiveInt(usage["cache_creation_input_tokens"])
			stepRes.Tokens = stepRes.InputTokens + stepRes.OutputTokens + stepRes.CacheReadTokens + stepRes.CacheWriteTokens
			stepRes.ExactUsage = stepRes.Tokens > 0
		}
		mergeLLMUsage(&acc, stepRes)

		blocks, _ := data["content"].([]any)
		var textParts []string
		var toolUses []map[string]any
		for _, item := range blocks {
			obj, ok := item.(map[string]any)
			if !ok {
				continue
			}
			switch asString(obj["type"]) {
			case "text":
				if t := asString(obj["text"]); t != "" {
					textParts = append(textParts, t)
				}
			case "tool_use":
				toolUses = append(toolUses, obj)
			}
		}
		joined := strings.TrimSpace(strings.Join(textParts, "\n"))
		if len(toolUses) == 0 || !allowTools {
			acc.Content = joined
			if onChunk != nil && joined != "" {
				onChunk(joined)
			}
			return acc, traces, false
		}

		msgs = append(msgs, map[string]any{"role": "assistant", "content": blocks})
		var resultBlocks []map[string]any
		for idx, tu := range toolUses {
			if idx >= 5 {
				break
			}
			cid := firstNonEmpty(asString(tu["id"]), fmt.Sprintf("toolu_%d_%d", step, idx))
			tName := strings.TrimSpace(asString(tu["name"]))
			argsMap, _ := tu["input"].(map[string]any)
			if argsMap == nil {
				argsMap = map[string]any{}
			}
			if onToolEvent != nil {
				onToolEvent("tool_call", ToolTrace{CallID: cid, ToolName: tName, Arguments: argsMap})
			}
			tr := reg.Execute(ctx, tName, argsMap)
			tr.CallID = cid
			traces = append(traces, tr)
			if onToolEvent != nil {
				onToolEvent("tool_result", tr)
			}
			resultBlocks = append(resultBlocks, map[string]any{
				"type":        "tool_result",
				"tool_use_id": cid,
				"content":     tr.Output,
				"is_error":    !tr.OK,
			})
		}
		msgs = append(msgs, map[string]any{"role": "user", "content": resultBlocks})
	}
	return acc, traces, false
}

func firstPositiveInt(vals ...any) int {
	for _, v := range vals {
		switch n := v.(type) {
		case float64:
			if n > 0 {
				return int(n)
			}
		case int:
			if n > 0 {
				return n
			}
		}
	}
	return 0
}
