package server

import (
	"bufio"
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"
)

var ansiEscapeRe = regexp.MustCompile(`\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])`)

func stripANSI(s string) string {
	return ansiEscapeRe.ReplaceAllString(s, "")
}

type SubscriptionSpec struct {
	ID         string
	Title      string
	Candidates []string
	StripEnv   []string
	InstallCmd string
	LoginHint  string
}

var SubscriptionSpecs = map[string]SubscriptionSpec{
	"chatgpt_sub": {
		ID:         "chatgpt_sub",
		Title:      "ChatGPT Plus / Pro 订阅 (OpenAI Codex CLI)",
		Candidates: []string{"codex.exe", "codex.cmd", "codex"},
		StripEnv:   []string{"OPENAI_API_KEY", "CODEX_API_KEY"},
		InstallCmd: "npm install -g @openai/codex && codex login",
		LoginHint:  "在本地命令提示符或 PowerShell 运行 `codex login`，浏览器选择『Sign in with ChatGPT』即可绑定订阅。",
	},
	"claude_sub": {
		ID:         "claude_sub",
		Title:      "Claude Pro / Max 订阅 (Claude Code CLI)",
		Candidates: []string{"claude.exe", "claude.cmd", "claude"},
		StripEnv:   []string{"ANTHROPIC_API_KEY"},
		InstallCmd: "npm install -g @anthropic-ai/claude-code && claude",
		LoginHint:  "在本地终端运行 `claude` 并按提示登录你的 Claude Pro / Max 订阅账号。",
	},
	"antigravity_sub": {
		ID:         "antigravity_sub",
		Title:      "Google Antigravity / AI Pro 订阅 (agy / gemini CLI)",
		Candidates: []string{"agy.exe", "agy.cmd", "agy", "gemini.exe", "gemini.cmd", "gemini"},
		StripEnv:   []string{"GEMINI_API_KEY", "GOOGLE_API_KEY"},
		InstallCmd: "agy auth login   # 或: npm install -g @google/gemini-cli && gemini",
		LoginHint:  "支持官方 Antigravity CLI (`agy -p`) 或 Gemini CLI (`gemini -p`)，直接复用 Google 订阅。",
	},
}

func extraSearchDirs() []string {
	home, _ := os.UserHomeDir()
	var dirs []string
	if home != "" {
		// Discover NVM node bins (sorted descending so newest Node comes first — essential for Finder-launched macOS .app!)
		nvmGlob, _ := filepath.Glob(filepath.Join(home, ".nvm", "versions", "node", "*", "bin"))
		for i := len(nvmGlob) - 1; i >= 0; i-- {
			dirs = append(dirs, nvmGlob[i])
		}
		dirs = append(dirs,
			filepath.Join(home, ".local", "bin"),
			filepath.Join(home, ".npm-global", "bin"),
			filepath.Join(home, ".antigravity", "bin"),
			filepath.Join(home, ".claude", "local"),
			filepath.Join(home, ".volta", "bin"),
			filepath.Join(home, ".bun", "bin"),
			filepath.Join(home, "Library", "pnpm"),
			filepath.Join(home, "Library", "Application Support", "fnm", "aliases", "default", "bin"),
			filepath.Join(home, ".asdf", "shims"),
			filepath.Join(home, ".local", "share", "mise", "shims"),
			filepath.Join(home, "scoop", "shims"),
		)
	}
	if runtime.GOOS == "windows" {
		if appData := os.Getenv("APPDATA"); appData != "" {
			dirs = append(dirs, filepath.Join(appData, "npm"))
		}
		if localApp := os.Getenv("LOCALAPPDATA"); localApp != "" {
			dirs = append(dirs,
				filepath.Join(localApp, "Programs", "Antigravity", "bin"),
				filepath.Join(localApp, "Programs", "claude-code"),
				filepath.Join(localApp, "Microsoft", "WinGet", "Links"),
			)
		}
	} else {
		dirs = append(dirs,
			"/opt/homebrew/bin",
			"/usr/local/bin",
			"/Applications/Antigravity.app/Contents/Resources/app/bin",
		)
	}
	return dirs
}

func buildEnrichedPathEnv() string {
	cur := os.Getenv("PATH")
	seen := map[string]bool{}
	var parts []string
	for _, p := range filepath.SplitList(cur) {
		if p != "" && !seen[p] {
			seen[p] = true
			parts = append(parts, p)
		}
	}
	for _, d := range extraSearchDirs() {
		if !seen[d] {
			if st, err := os.Stat(d); err == nil && st.IsDir() {
				seen[d] = true
				parts = append(parts, d)
			}
		}
	}
	return strings.Join(parts, string(os.PathListSeparator))
}

func FindSubscriptionBinary(subID, customPath string) string {
	spec, ok := SubscriptionSpecs[subID]
	if !ok {
		return ""
	}
	if strings.TrimSpace(customPath) != "" {
		p := strings.Trim(strings.TrimSpace(customPath), `"`)
		if strings.HasPrefix(p, "~/") {
			if h, err := os.UserHomeDir(); err == nil && h != "" {
				p = filepath.Join(h, p[2:])
			}
		}
		if st, err := os.Stat(p); err == nil && !st.IsDir() {
			return p
		}
		if lp, err := exec.LookPath(p); err == nil && !strings.HasPrefix(lp, "/opt/antigravity/") {
			return lp
		}
	}

	for _, cand := range spec.Candidates {
		if runtime.GOOS != "windows" && (strings.HasSuffix(cand, ".exe") || strings.HasSuffix(cand, ".cmd")) {
			continue
		}
		if lp, err := exec.LookPath(cand); err == nil && !strings.HasPrefix(lp, "/opt/antigravity/") {
			return lp
		}
		for _, dir := range extraSearchDirs() {
			full := filepath.Join(dir, cand)
			if st, err := os.Stat(full); err == nil && !st.IsDir() {
				return full
			}
		}
	}
	return ""
}

func DetectLocalSubscriptions(cliPaths map[string]string) map[string]map[string]any {
	out := map[string]map[string]any{}
	for _, subID := range []string{"chatgpt_sub", "claude_sub", "antigravity_sub"} {
		spec := SubscriptionSpecs[subID]
		bin := FindSubscriptionBinary(subID, cliPaths[subID])
		ver := ""
		if bin != "" {
			ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
			var cmd *exec.Cmd
			if runtime.GOOS == "windows" && (strings.HasSuffix(strings.ToLower(bin), ".cmd") || strings.HasSuffix(strings.ToLower(bin), ".bat")) {
				cmd = exec.CommandContext(ctx, "cmd.exe", "/d", "/s", "/c", bin, "--version")
			} else {
				cmd = exec.CommandContext(ctx, bin, "--version")
			}
			hideSubprocessWindow(cmd)
			cmd.Env = filteredSubscriptionEnv(subID)
			b, _ := cmd.CombinedOutput()
			cancel()
			lines := strings.Split(strings.TrimSpace(stripANSI(string(b))), "\n")
			if len(lines) > 0 && lines[0] != "" {
				ver = lines[0]
				if len(ver) > 72 {
					ver = ver[:72]
				}
			} else {
				ver = "已安装"
			}
		}
		binName := ""
		if bin != "" {
			binName = filepath.Base(bin)
		}
		out[subID] = map[string]any{
			"id":          subID,
			"title":       spec.Title,
			"installed":   bin != "",
			"binary_path": bin,
			"binary_name": binName,
			"version":     ver,
			"install_cmd": spec.InstallCmd,
			"login_hint":  spec.LoginHint,
		}
	}
	return out
}

func filteredSubscriptionEnv(subID string) []string {
	stripSet := map[string]bool{}
	for _, k := range SubscriptionSpecs[subID].StripEnv {
		stripSet[strings.ToUpper(k)] = true
	}
	var env []string
	for _, kv := range os.Environ() {
		parts := strings.SplitN(kv, "=", 2)
		if len(parts) == 2 {
			upperKey := strings.ToUpper(parts[0])
			if stripSet[upperKey] || upperKey == "PATH" {
				continue
			}
		}
		env = append(env, kv)
	}
	env = append(env, "PATH="+buildEnrichedPathEnv(), "NO_COLOR=1", "TERM=dumb", fmt.Sprintf("%s=%d", DepthEnvVar, CurrentCallDepth()+1))
	return env
}

func RunSubscriptionCLI(
	ctx context.Context,
	subID, model, systemPrompt, userPrompt, customPath string,
	onChunk func(string),
) (content string, latencyMs int, errStr string) {
	t0 := time.Now()
	spec, ok := SubscriptionSpecs[subID]
	if !ok {
		return "", 0, "未知本机订阅类型: " + subID
	}
	bin := FindSubscriptionBinary(subID, customPath)
	if bin == "" {
		return "", 0, fmt.Sprintf("本机未检测到 %s。请先在终端运行 `%s` 登录订阅。", spec.Title, spec.InstallCmd)
	}

	guard := "请直接用纯文本或要求的 JSON 回答，不要调用任何本地工具、不要读写文件或执行命令。\n\n"
	if strings.Contains(systemPrompt, "<tool_call>") {
		guard = "请勿自行执行本地 Shell 命令、不要读写本地文件；如需核验信息，请严格按下方提示输出 <tool_call> 标签由枢机代为安全执行。\n\n"
	}
	fullPrompt := guard + userPrompt
	if strings.TrimSpace(systemPrompt) != "" {
		fullPrompt = guard + "【角色与要求】\n" + systemPrompt + "\n\n" + userPrompt
	}

	cleanModel := strings.TrimSpace(model)
	if cleanModel == "default" || cleanModel == "auto" || cleanModel == "subscription" {
		cleanModel = ""
	}

	tmpDir, err := os.MkdirTemp("", "agora_sub_ro_*")
	if err != nil {
		tmpDir = os.TempDir()
	} else {
		defer os.RemoveAll(tmpDir)
	}

	var args []string
	stdinPayload := fullPrompt
	switch subID {
	case "chatgpt_sub":
		args = []string{"exec", "--skip-git-repo-check", "--sandbox", "read-only"}
		if cleanModel != "" {
			args = append(args, "--model", cleanModel)
		}
		args = append(args, "-")
	case "claude_sub":
		args = []string{"-p", "--output-format", "text"}
		if cleanModel != "" {
			args = append(args, "--model", cleanModel)
		}
	default:
		baseLower := strings.ToLower(filepath.Base(bin))
		if strings.HasPrefix(baseLower, "agy") {
			// agy CLI ignores stdin when -p is provided; always pass the complete prompt via -p after flags.
			args = []string{"--output-format", "text", "--disable-slash-commands"}
			if cleanModel != "" {
				args = append(args, "--model", cleanModel)
			}
			args = append(args, "-p", fullPrompt)
			stdinPayload = ""
		} else {
			if len([]rune(fullPrompt)) <= 6000 {
				args = []string{"-p", fullPrompt}
				stdinPayload = ""
			} else {
				args = []string{"-p", "请阅读标准输入中的完整问题与要求并直接作答："}
			}
			if cleanModel != "" {
				args = append(args, "--model", cleanModel)
			}
		}
	}

	out, runErr := execStreamingSubprocess(ctx, bin, args, stdinPayload, tmpDir, filteredSubscriptionEnv(subID), onChunk)
	if runErr != nil && ctx.Err() == nil && subID == "chatgpt_sub" && strings.TrimSpace(out) == "" {
		lowErr := strings.ToLower(runErr.Error())
		if strings.Contains(lowErr, "unknown") || strings.Contains(lowErr, "unexpected") || strings.Contains(lowErr, "unrecognized") {
			// Retry minimal codex exec - for older Codex CLI builds
			fbArgs := []string{"exec"}
			if cleanModel != "" {
				fbArgs = append(fbArgs, "--model", cleanModel)
			}
			fbArgs = append(fbArgs, "-")
			out, runErr = execStreamingSubprocess(ctx, bin, fbArgs, fullPrompt, tmpDir, filteredSubscriptionEnv(subID), onChunk)
		}
	}

	elapsed := int(time.Since(t0).Milliseconds())
	if ctx.Err() != nil {
		return "", elapsed, ctx.Err().Error()
	}
	if runErr != nil && strings.TrimSpace(out) == "" {
		return "", elapsed, runErr.Error()
	}
	return strings.TrimSpace(out), elapsed, ""
}

func execStreamingSubprocess(
	ctx context.Context,
	bin string,
	args []string,
	stdinText string,
	cwd string,
	env []string,
	onChunk func(string),
) (string, error) {
	cctx, cancel := context.WithTimeout(ctx, 180*time.Second)
	defer cancel()

	var cmd *exec.Cmd
	// On Windows, .cmd / .bat scripts (like npm's codex.cmd / claude.cmd) execute reliably via cmd.exe /c
	if runtime.GOOS == "windows" && (strings.HasSuffix(strings.ToLower(bin), ".cmd") || strings.HasSuffix(strings.ToLower(bin), ".bat")) {
		cmdArgs := append([]string{"/d", "/s", "/c", bin}, args...)
		cmd = exec.CommandContext(cctx, "cmd.exe", cmdArgs...)
	} else {
		cmd = exec.CommandContext(cctx, bin, args...)
	}
	hideSubprocessWindow(cmd)
	cmd.Dir = cwd
	cmd.Env = env
	if stdinText != "" {
		cmd.Stdin = strings.NewReader(stdinText)
	}

	stdoutPipe, err := cmd.StdoutPipe()
	if err != nil {
		return "", err
	}
	var stderrBuf bytes.Buffer
	cmd.Stderr = &stderrBuf

	if err := cmd.Start(); err != nil {
		return "", err
	}

	var outBuf strings.Builder
	scanner := bufio.NewScanner(stdoutPipe)
	scanner.Buffer(make([]byte, 64*1024), 2*1024*1024)
	for scanner.Scan() {
		line := stripANSI(scanner.Text()) + "\n"
		outBuf.WriteString(line)
		if onChunk != nil {
			onChunk(line)
		}
	}

	waitErr := cmd.Wait()
	if waitErr != nil && strings.TrimSpace(outBuf.String()) == "" {
		if errors.Is(cctx.Err(), context.DeadlineExceeded) && ctx.Err() == nil {
			return "", fmt.Errorf("模型响应超过 180 秒超时（若是 XHigh 等深度思考模型，建议改选 High/Medium 档位或使用「快速合议」模式）")
		}
		errMsg := strings.TrimSpace(stripANSI(stderrBuf.String()))
		if len(errMsg) > 280 {
			errMsg = errMsg[:280]
		}
		if errMsg == "" {
			return "", waitErr
		}
		return "", fmt.Errorf("%s: %s", waitErr.Error(), errMsg)
	}
	return outBuf.String(), nil
}

// ============================================================================
// BridgeHub & ManualRelayBroker
// ============================================================================

type bridgeTask struct {
	TaskID       string
	SubID        string
	Model        string
	SystemPrompt string
	UserPrompt   string
	OnChunk      func(string)
	DoneCh       chan [2]string
}

type BridgeHub struct {
	mu       sync.Mutex
	token    string
	workers  map[string]map[string]any
	taskCh   chan *bridgeTask
	inflight map[string]*bridgeTask
}

func NewBridgeHub(token string) *BridgeHub {
	return &BridgeHub{
		token:    token,
		workers:  map[string]map[string]any{},
		taskCh:   make(chan *bridgeTask, 32),
		inflight: map[string]*bridgeTask{},
	}
}

func (b *BridgeHub) Token() string { return b.token }

func (b *BridgeHub) VerifyToken(candidate string) bool {
	c := strings.TrimSpace(candidate)
	return len(c) > 0 && subtle.ConstantTimeCompare([]byte(c), []byte(b.token)) == 1
}

func (b *BridgeHub) RegisterHeartbeat(workerID, hostname string, caps map[string]any) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.workers[workerID] = map[string]any{
		"worker_id":    workerID,
		"hostname":     hostname,
		"capabilities": caps,
		"last_seen":    float64(time.Now().Unix()),
	}
}

func (b *BridgeHub) ActiveWorkers() []map[string]any {
	b.mu.Lock()
	defer b.mu.Unlock()
	now := float64(time.Now().Unix())
	var alive []map[string]any
	for _, w := range b.workers {
		ls, _ := w["last_seen"].(float64)
		if now-ls <= 35.0 {
			alive = append(alive, w)
		}
	}
	return alive
}

func (b *BridgeHub) HasCapability(subID string) bool {
	for _, w := range b.ActiveWorkers() {
		caps, _ := w["capabilities"].(map[string]any)
		if info, ok := caps[subID].(map[string]any); ok {
			if inst, _ := info["installed"].(bool); inst {
				return true
			}
		}
	}
	return false
}

func (b *BridgeHub) Dispatch(ctx context.Context, subID, model, sysPrompt, usrPrompt string, onChunk func(string)) (string, int, string) {
	t0 := time.Now()
	tid := "bt_" + randomHex(5)
	task := &bridgeTask{
		TaskID: tid, SubID: subID, Model: model, SystemPrompt: sysPrompt, UserPrompt: usrPrompt,
		OnChunk: onChunk, DoneCh: make(chan [2]string, 1),
	}
	b.mu.Lock()
	b.inflight[tid] = task
	b.mu.Unlock()
	defer func() {
		b.mu.Lock()
		delete(b.inflight, tid)
		b.mu.Unlock()
	}()

	b.taskCh <- task
	select {
	case res := <-task.DoneCh:
		return res[0], int(time.Since(t0).Milliseconds()), res[1]
	case <-time.After(155 * time.Second):
		return "", int(time.Since(t0).Milliseconds()), "远程桥接响应超时"
	case <-ctx.Done():
		return "", int(time.Since(t0).Milliseconds()), ctx.Err().Error()
	}
}

func (b *BridgeHub) PollNext(timeout time.Duration) map[string]any {
	select {
	case t := <-b.taskCh:
		return map[string]any{
			"task_id": t.TaskID, "sub_id": t.SubID, "model": t.Model,
			"system_prompt": t.SystemPrompt, "user_prompt": t.UserPrompt,
		}
	case <-time.After(timeout):
		return nil
	}
}

func (b *BridgeHub) PushChunk(taskID, delta string) {
	b.mu.Lock()
	t := b.inflight[taskID]
	b.mu.Unlock()
	if t != nil && t.OnChunk != nil && delta != "" {
		t.OnChunk(delta)
	}
}

func (b *BridgeHub) Complete(taskID, content, errStr string) {
	b.mu.Lock()
	t := b.inflight[taskID]
	b.mu.Unlock()
	if t != nil {
		select {
		case t.DoneCh <- [2]string{content, errStr}:
		default:
		}
	}
}

type relayResult struct {
	Content         string
	UseDemoFallback bool
}

type ManualRelayBroker struct {
	mu      sync.Mutex
	pending map[string]chan relayResult
}

func NewManualRelayBroker() *ManualRelayBroker {
	return &ManualRelayBroker{pending: map[string]chan relayResult{}}
}

func (r *ManualRelayBroker) Create(phaseLabel, seatID, seatName, targetApp, prompt string) (string, map[string]any) {
	rid := "rel_" + randomHex(5)
	r.mu.Lock()
	r.pending[rid] = make(chan relayResult, 1)
	r.mu.Unlock()
	meta := map[string]any{
		"relay_id":    rid,
		"phase_label": phaseLabel,
		"seat_id":     seatID,
		"seat_name":   seatName,
		"target_app":  targetApp,
		"prompt":      prompt,
	}
	return rid, meta
}

func (r *ManualRelayBroker) Wait(ctx context.Context, rid string) (string, bool) {
	r.mu.Lock()
	ch := r.pending[rid]
	r.mu.Unlock()
	defer func() {
		r.mu.Lock()
		delete(r.pending, rid)
		r.mu.Unlock()
	}()
	if ch == nil {
		return "", true
	}
	select {
	case res := <-ch:
		return res.Content, res.UseDemoFallback
	case <-time.After(15 * time.Minute):
		return "", true
	case <-ctx.Done():
		return "", true
	}
}

func (r *ManualRelayBroker) Submit(rid, content string, useFallback bool) bool {
	r.mu.Lock()
	ch, ok := r.pending[rid]
	r.mu.Unlock()
	if !ok || ch == nil {
		return false
	}
	select {
	case ch <- relayResult{Content: strings.TrimSpace(content), UseDemoFallback: useFallback}:
		return true
	default:
		return false
	}
}

// ============================================================================
// Endpoint Resolution & HTTP Streaming (OpenAI + Anthropic + Subscription CLI)
// ============================================================================

type ResolvedEndpoint struct {
	Provider   string
	Model      string
	Transport  string // URL or "local_cli" or "remote_bridge" or "manual_relay"
	KeyOrBin   string
	RoutedNote string
}

var apiToSubEquiv = map[string]string{
	"openai":    "chatgpt_sub",
	"anthropic": "claude_sub",
	"gemini":    "antigravity_sub",
}

var openRouterEquiv = map[string]string{
	"openai": "openai/gpt-4o", "chatgpt_sub": "openai/gpt-4o",
	"anthropic": "anthropic/claude-sonnet-4", "claude_sub": "anthropic/claude-sonnet-4",
	"gemini": "google/gemini-2.5-pro", "antigravity_sub": "google/gemini-2.5-pro",
	"deepseek": "deepseek/deepseek-r1",
}

var siliconFlowEquiv = map[string]string{
	"openai": "deepseek-ai/DeepSeek-V3", "chatgpt_sub": "deepseek-ai/DeepSeek-V3",
	"anthropic": "Qwen/Qwen2.5-72B-Instruct", "claude_sub": "Qwen/Qwen2.5-72B-Instruct",
	"gemini": "THUDM/glm-4-9b-chat", "antigravity_sub": "THUDM/glm-4-9b-chat",
	"deepseek": "deepseek-ai/DeepSeek-R1",
}

func ResolveEffectiveEndpoint(reqProv, reqModel string, snap StoredSettings, seatIdx int, bridge *BridgeHub) ResolvedEndpoint {
	if snap.ForceDemoMode {
		return ResolvedEndpoint{Provider: "demo", Model: reqModel, RoutedNote: "沙盒演示模式"}
	}
	if reqProv == "manual_relay" {
		return ResolvedEndpoint{Provider: "manual_relay", Model: reqModel, Transport: "manual_relay", RoutedNote: "桌面/网页手动接力"}
	}

	subTransport := func(subID string) (string, string) {
		if bin := FindSubscriptionBinary(subID, snap.CLIPaths[subID]); bin != "" {
			return "local_cli", bin
		}
		if bridge != nil && bridge.HasCapability(subID) {
			return "remote_bridge", ""
		}
		return "", ""
	}

	isReady := func(pid string) bool {
		switch pid {
		case "manual_relay":
			return false
		case "chatgpt_sub", "claude_sub", "antigravity_sub":
			tr, _ := subTransport(pid)
			return tr != ""
		case "ollama":
			return snap.OllamaEnabled
		case "custom":
			return strings.TrimSpace(snap.CustomBaseURL) != ""
		default:
			return snap.Keys[pid] != ""
		}
	}

	endpointFor := func(pid, modelID string) ResolvedEndpoint {
		if pid == "chatgpt_sub" || pid == "claude_sub" || pid == "antigravity_sub" {
			tr, bin := subTransport(pid)
			note := "本机订阅 CLI 直调"
			if tr == "remote_bridge" {
				note = "通过本机桥接器订阅"
			}
			return ResolvedEndpoint{Provider: pid, Model: modelID, Transport: tr, KeyOrBin: bin, RoutedNote: note}
		}
		if pid == "ollama" {
			return ResolvedEndpoint{Provider: pid, Model: modelID, Transport: strings.TrimRight(snap.OllamaBaseURL, "/"), KeyOrBin: "ollama"}
		}
		if pid == "custom" {
			return ResolvedEndpoint{Provider: pid, Model: modelID, Transport: strings.TrimRight(snap.CustomBaseURL, "/"), KeyOrBin: snap.Keys["custom"]}
		}
		meta := ProviderCatalog[pid]
		return ResolvedEndpoint{Provider: pid, Model: modelID, Transport: strings.TrimRight(meta.BaseURL, "/"), KeyOrBin: snap.Keys[pid]}
	}

	if _, exists := ProviderCatalog[reqProv]; exists && isReady(reqProv) {
		return endpointFor(reqProv, reqModel)
	}
	if eqSub, ok := apiToSubEquiv[reqProv]; ok && isReady(eqSub) {
		ep := endpointFor(eqSub, "default")
		ep.RoutedNote = "自动复用" + ProviderCatalog[eqSub].Name
		return ep
	}
	for apiPid, subPid := range apiToSubEquiv {
		if reqProv == subPid && isReady(apiPid) {
			ep := endpointFor(apiPid, ProviderCatalog[apiPid].RecommendedModels[0])
			ep.RoutedNote = "回退至已配置的 " + ProviderCatalog[apiPid].Name + " API"
			return ep
		}
	}
	if isReady("openrouter") {
		m := reqModel
		if !strings.Contains(m, "/") {
			m = firstNonEmpty(openRouterEquiv[reqProv], "openai/gpt-4o")
		}
		ep := endpointFor("openrouter", m)
		ep.RoutedNote = "通过 OpenRouter 驱动 (" + m + ")"
		return ep
	}
	if isReady("siliconflow") {
		m := reqModel
		if !strings.Contains(m, "/") {
			m = firstNonEmpty(siliconFlowEquiv[reqProv], "deepseek-ai/DeepSeek-V3")
		}
		ep := endpointFor("siliconflow", m)
		ep.RoutedNote = "通过硅基流动驱动 (" + m + ")"
		return ep
	}
	var readyList []string
	for _, pid := range ProviderOrder {
		if isReady(pid) {
			readyList = append(readyList, pid)
		}
	}
	if len(readyList) > 0 {
		picked := readyList[seatIdx%len(readyList)]
		recs := ProviderCatalog[picked].RecommendedModels
		m := "default"
		if en := snap.EnabledModels[picked]; len(en) > 0 {
			m = en[seatIdx%len(en)]
		} else if ft := snap.FetchedModels[picked]; len(ft) > 0 {
			m = ft[seatIdx%len(ft)]
		} else if picked == "custom" && snap.CustomModelHint != "" {
			m = snap.CustomModelHint
		} else if len(recs) > 0 {
			m = recs[seatIdx%len(recs)]
		}
		ep := endpointFor(picked, m)
		ep.RoutedNote = "自动路由至 " + ProviderCatalog[picked].Name
		return ep
	}
	return ResolvedEndpoint{Provider: "demo", Model: reqModel, RoutedNote: "沙盒推演"}
}

type DiscoveredModel struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	IsChat  bool   `json:"is_chat"`
	created int64
}

var nonChatPatterns = []string{
	"embedding", "text-embedding", "whisper", "tts-", "dall-e",
	"moderation", "rerank", "bge-", "audio-", "realtime",
	"transcribe", "image-", "flux", "sdxl", "stable-diffusion",
	"sora", "veo", "imagen", "speech", "omni-moderation",
}

func isChatModel(modelID string) bool {
	low := strings.ToLower(modelID)
	for _, pat := range nonChatPatterns {
		if strings.Contains(low, pat) {
			return false
		}
	}
	return true
}

func ollamaTagsURL(baseURL string) string {
	clean := strings.TrimRight(firstNonEmpty(baseURL, "http://localhost:11434/v1"), "/")
	clean = strings.TrimSuffix(clean, "/v1")
	return clean + "/api/tags"
}

var modelIDTokenRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:/-]{2,}$`)
var tomlModelRe = regexp.MustCompile(`(?m)^\s*model\s*=\s*"([^"]+)"`)

// DiscoverSubscriptionModels probes local subscription CLIs / caches for real available models.
func DiscoverSubscriptionModels(ctx context.Context, subID, customPath string) map[string]any {
	_, ok := SubscriptionSpecs[subID]
	if !ok {
		return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": "未知本机订阅类型: " + subID, "source": "error"}
	}

	bin := FindSubscriptionBinary(subID, customPath)
	models := []DiscoveredModel{}
	seen := map[string]bool{}
	addModel := func(id, name string, isChat bool) {
		mid := strings.TrimSpace(id)
		if mid == "" || seen[mid] {
			return
		}
		seen[mid] = true
		disp := strings.TrimSpace(name)
		if disp == "" {
			disp = mid
		}
		models = append(models, DiscoveredModel{ID: mid, Name: disp, IsChat: isChat})
	}

	switch subID {
	case "antigravity_sub":
		if bin == "" {
			return map[string]any{
				"ok":      false,
				"models":  []DiscoveredModel{},
				"message": "未在本机检出 agy / gemini CLI，请先安装或手动填写路径。",
				"source":  "not_installed",
			}
		}
		baseLower := strings.ToLower(filepath.Base(bin))
		if strings.HasPrefix(baseLower, "agy") {
			cctx, cancel := context.WithTimeout(ctx, 15*time.Second)
			var cmd *exec.Cmd
			if runtime.GOOS == "windows" && (strings.HasSuffix(strings.ToLower(bin), ".cmd") || strings.HasSuffix(strings.ToLower(bin), ".bat")) {
				cmd = exec.CommandContext(cctx, "cmd.exe", "/d", "/s", "/c", bin, "models")
			} else {
				cmd = exec.CommandContext(cctx, bin, "models")
			}
			hideSubprocessWindow(cmd)
			cmd.Env = filteredSubscriptionEnv(subID)
			var outBuf bytes.Buffer
			cmd.Stdout = &outBuf
			err := cmd.Run()
			cancel()
			if err == nil || outBuf.Len() > 0 {
				rawOut := stripANSI(outBuf.String())
				for _, rawLine := range strings.Split(rawOut, "\n") {
					ln := strings.TrimSpace(rawLine)
					low := strings.ToLower(ln)
					if ln == "" || strings.HasPrefix(low, "fetching") || strings.HasPrefix(low, "usage") || strings.HasPrefix(low, "error") || strings.HasPrefix(low, "available") {
						continue
					}
					var mid, disp string
					if strings.Contains(ln, "\t") {
						parts := strings.SplitN(ln, "\t", 2)
						mid = strings.TrimSpace(parts[0])
						disp = strings.TrimSpace(parts[1])
					} else {
						fields := strings.Fields(ln)
						if len(fields) > 0 {
							mid = fields[0]
							if len(fields) > 1 {
								disp = strings.Join(fields[1:], " ")
							}
						}
					}
					if modelIDTokenRe.MatchString(mid) {
						addModel(mid, disp, isChatModel(mid))
					}
				}
			} else {
				addModel("default", "订阅默认模型 (自动)", true)
				return map[string]any{
					"ok":      false,
					"models":  models,
					"message": "执行 `agy models` 失败: " + err.Error(),
					"source":  "agy_cli_error",
				}
			}
		}
		addModel("default", "订阅默认模型 (自动)", true)
		realCnt := len(models) - 1
		if realCnt > 0 {
			return map[string]any{
				"ok":      true,
				"models":  models,
				"message": fmt.Sprintf("已通过 `agy models` 实时获取 %d 个可用模型", realCnt),
				"source":  "agy_cli",
			}
		}
		return map[string]any{
			"ok":      true,
			"models":  models,
			"message": "当前 CLI 未返回独立模型列表，已提供默认模型，也可手动输入模型 ID。",
			"source":  "cli_default",
		}

	case "chatgpt_sub":
		codexHome := strings.TrimSpace(os.Getenv("CODEX_HOME"))
		if codexHome == "" {
			if h, err := os.UserHomeDir(); err == nil && h != "" {
				codexHome = filepath.Join(h, ".codex")
			}
		}
		if codexHome != "" {
			cachePath := filepath.Join(codexHome, "models_cache.json")
			if raw, err := os.ReadFile(cachePath); err == nil {
				var cache struct {
					Models []struct {
						Slug        string `json:"slug"`
						ID          string `json:"id"`
						DisplayName string `json:"display_name"`
						Name        string `json:"name"`
						Visibility  string `json:"visibility"`
						Priority    *int   `json:"priority"`
					} `json:"models"`
				}
				if json.Unmarshal(raw, &cache) == nil {
					type codexItem struct {
						id, name string
						isChat   bool
						prio     int
					}
					var parsed []codexItem
					for idx, m := range cache.Models {
						slug := strings.TrimSpace(firstNonEmpty(m.Slug, m.ID))
						if slug == "" {
							continue
						}
						disp := strings.TrimSpace(firstNonEmpty(firstNonEmpty(m.DisplayName, m.Name), slug))
						vis := strings.ToLower(strings.TrimSpace(m.Visibility))
						isChat := vis != "hide" && isChatModel(slug)
						prio := 1000 + idx
						if m.Priority != nil {
							prio = *m.Priority
						}
						parsed = append(parsed, codexItem{id: slug, name: disp, isChat: isChat, prio: prio})
					}
					sort.SliceStable(parsed, func(i, j int) bool {
						if parsed[i].isChat != parsed[j].isChat {
							return parsed[i].isChat
						}
						if parsed[i].prio != parsed[j].prio {
							return parsed[i].prio < parsed[j].prio
						}
						return strings.ToLower(parsed[i].id) < strings.ToLower(parsed[j].id)
					})
					for _, it := range parsed {
						addModel(it.id, it.name, it.isChat)
					}
				}
			}

			if rawCfg, err := os.ReadFile(filepath.Join(codexHome, "config.toml")); err == nil {
				if m := tomlModelRe.FindStringSubmatch(string(rawCfg)); len(m) == 2 {
					addModel(m[1], m[1], true)
				}
			}
		}

		addModel("default", "订阅默认模型 (自动)", true)
		realCnt := len(models) - 1
		if realCnt > 0 {
			chatCnt := 0
			for _, m := range models {
				if m.IsChat && m.ID != "default" {
					chatCnt++
				}
			}
			return map[string]any{
				"ok":      true,
				"models":  models,
				"message": fmt.Sprintf("已从本机 Codex 缓存拉取 %d 个模型（其中 %d 个主推模型）", realCnt, chatCnt),
				"source":  "codex_cache",
			}
		}
		if bin == "" {
			return map[string]any{
				"ok":      false,
				"models":  []DiscoveredModel{},
				"message": "未在本机检出 Codex CLI 或模型缓存，请先安装登录或手动指定路径。",
				"source":  "not_installed",
			}
		}
		return map[string]any{
			"ok":      true,
			"models":  models,
			"message": "未找到 ~/.codex/models_cache.json（运行一次 `codex` 后会自动生成），已提供默认模型，也可手动输入模型 ID。",
			"source":  "cli_default",
		}

	default:
		// claude_sub
		if h, err := os.UserHomeDir(); err == nil && h != "" {
			for _, cfgPath := range []string{filepath.Join(h, ".claude", "settings.json"), filepath.Join(h, ".claude.json")} {
				if raw, err := os.ReadFile(cfgPath); err == nil {
					var obj map[string]any
					if json.Unmarshal(raw, &obj) == nil {
						if mv := strings.TrimSpace(asString(obj["model"])); mv != "" {
							addModel(mv, mv, true)
						}
					}
				}
			}
		}
		addModel("opus", "Claude Opus (订阅最新)", true)
		addModel("sonnet", "Claude Sonnet (订阅最新)", true)
		addModel("haiku", "Claude Haiku (订阅最新)", true)
		addModel("default", "订阅默认模型 (自动)", true)
		return map[string]any{
			"ok":      true,
			"models":  models,
			"message": "已加载 Claude Code 订阅模型别名与本机配置，也可在下方手动输入任意模型 ID。",
			"source":  "claude_cli",
		}
	}
}

func FetchProviderModels(ctx context.Context, provider, apiKey, baseURL, binaryPath string) map[string]any {
	meta, ok := ProviderCatalog[provider]
	if !ok {
		meta = ProviderCatalog["custom"]
	}

	if meta.Protocol == "subscription_cli" {
		return DiscoverSubscriptionModels(ctx, provider, binaryPath)
	}

	if meta.Protocol == "manual_relay" {
		models := []DiscoveredModel{}
		for _, m := range meta.RecommendedModels {
			models = append(models, DiscoveredModel{ID: m, Name: m, IsChat: true})
		}
		return map[string]any{"ok": true, "models": models, "message": "网页/桌面窗口接力选项", "source": "manual_relay"}
	}

	effURL := strings.TrimRight(firstNonEmpty(baseURL, meta.BaseURL), "/")
	if effURL == "" {
		return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": "请先填写有效的 API Base URL"}
	}
	if meta.RequiresKey && strings.TrimSpace(apiKey) == "" {
		return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": "请先填写对应的 API Key 后再获取模型列表"}
	}

	cctx, cancel := context.WithTimeout(ctx, 18*time.Second)
	defer cancel()
	client := &http.Client{Timeout: 18 * time.Second}

	var items []DiscoveredModel

	switch {
	case provider == "ollama":
		if req, err := http.NewRequestWithContext(cctx, http.MethodGet, ollamaTagsURL(effURL), nil); err == nil {
			if resp, err := client.Do(req); err == nil {
				if resp.StatusCode == 200 {
					var body struct {
						Models []struct {
							Name  string `json:"name"`
							Model string `json:"model"`
						} `json:"models"`
					}
					if json.NewDecoder(resp.Body).Decode(&body) == nil {
						for _, m := range body.Models {
							mid := strings.TrimSpace(firstNonEmpty(m.Name, m.Model))
							if mid != "" {
								items = append(items, DiscoveredModel{ID: mid, Name: mid, IsChat: isChatModel(mid)})
							}
						}
					}
				}
				resp.Body.Close()
			}
		}
		if len(items) == 0 {
			req, err := http.NewRequestWithContext(cctx, http.MethodGet, effURL+"/models", nil)
			if err != nil {
				return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
			}
			resp, err := client.Do(req)
			if err != nil {
				return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": "无法连接 Ollama: " + err.Error()}
			}
			defer resp.Body.Close()
			if resp.StatusCode >= 400 {
				return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": fmt.Sprintf("Ollama 获取失败 HTTP %d", resp.StatusCode)}
			}
			var body struct {
				Data []struct {
					ID      string `json:"id"`
					Created int64  `json:"created"`
				} `json:"data"`
			}
			_ = json.NewDecoder(resp.Body).Decode(&body)
			for _, m := range body.Data {
				mid := strings.TrimSpace(m.ID)
				if mid != "" {
					items = append(items, DiscoveredModel{ID: mid, Name: mid, IsChat: isChatModel(mid), created: m.Created})
				}
			}
		}

	case meta.Protocol == "anthropic":
		req, err := http.NewRequestWithContext(cctx, http.MethodGet, effURL+"/models?limit=100", nil)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		req.Header.Set("x-api-key", apiKey)
		req.Header.Set("anthropic-version", "2023-06-01")
		resp, err := client.Do(req)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		defer resp.Body.Close()
		if resp.StatusCode >= 400 {
			eb, _ := io.ReadAll(io.LimitReader(resp.Body, 240))
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": fmt.Sprintf("HTTP %d: %s", resp.StatusCode, string(eb))}
		}
		var body struct {
			Data []struct {
				ID          string `json:"id"`
				DisplayName string `json:"display_name"`
			} `json:"data"`
		}
		_ = json.NewDecoder(resp.Body).Decode(&body)
		for _, m := range body.Data {
			mid := strings.TrimSpace(m.ID)
			if mid != "" {
				items = append(items, DiscoveredModel{ID: mid, Name: firstNonEmpty(strings.TrimSpace(m.DisplayName), mid), IsChat: isChatModel(mid)})
			}
		}

	case provider == "gemini" && strings.Contains(effURL, "generativelanguage.googleapis.com"):
		gemURL := "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" + url.QueryEscape(apiKey)
		req, err := http.NewRequestWithContext(cctx, http.MethodGet, gemURL, nil)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		resp, err := client.Do(req)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		defer resp.Body.Close()
		if resp.StatusCode >= 400 {
			eb, _ := io.ReadAll(io.LimitReader(resp.Body, 240))
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": fmt.Sprintf("HTTP %d: %s", resp.StatusCode, string(eb))}
		}
		var body struct {
			Models []struct {
				Name                       string   `json:"name"`
				DisplayName                string   `json:"displayName"`
				SupportedGenerationMethods []string `json:"supportedGenerationMethods"`
			} `json:"models"`
		}
		_ = json.NewDecoder(resp.Body).Decode(&body)
		for _, m := range body.Models {
			mid := strings.TrimPrefix(strings.TrimSpace(m.Name), "models/")
			if mid == "" {
				continue
			}
			supportsGen := false
			for _, meth := range m.SupportedGenerationMethods {
				if meth == "generateContent" {
					supportsGen = true
					break
				}
			}
			items = append(items, DiscoveredModel{
				ID:     mid,
				Name:   firstNonEmpty(strings.TrimSpace(m.DisplayName), mid),
				IsChat: supportsGen && isChatModel(mid),
			})
		}

	default:
		req, err := http.NewRequestWithContext(cctx, http.MethodGet, effURL+"/models", nil)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		if apiKey != "" {
			req.Header.Set("Authorization", "Bearer "+apiKey)
		}
		if provider == "openrouter" {
			req.Header.Set("HTTP-Referer", "https://agora-council.local")
			req.Header.Set("X-Title", "Agora Council")
		}
		resp, err := client.Do(req)
		if err != nil {
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": err.Error()}
		}
		defer resp.Body.Close()
		if resp.StatusCode >= 400 {
			eb, _ := io.ReadAll(io.LimitReader(resp.Body, 240))
			return map[string]any{"ok": false, "models": []DiscoveredModel{}, "message": fmt.Sprintf("HTTP %d: %s", resp.StatusCode, string(eb))}
		}
		var body struct {
			Data []struct {
				ID      string `json:"id"`
				Name    string `json:"name"`
				Created int64  `json:"created"`
			} `json:"data"`
		}
		_ = json.NewDecoder(resp.Body).Decode(&body)
		for _, m := range body.Data {
			mid := strings.TrimPrefix(strings.TrimSpace(m.ID), "models/")
			if mid == "" {
				continue
			}
			items = append(items, DiscoveredModel{
				ID:      mid,
				Name:    firstNonEmpty(strings.TrimSpace(m.Name), mid),
				IsChat:  isChatModel(mid),
				created: m.Created,
			})
		}
	}

	seen := map[string]bool{}
	dedup := make([]DiscoveredModel, 0, len(items))
	for _, it := range items {
		if !seen[it.ID] {
			seen[it.ID] = true
			dedup = append(dedup, it)
		}
	}
	sort.SliceStable(dedup, func(i, j int) bool {
		if dedup[i].IsChat != dedup[j].IsChat {
			return dedup[i].IsChat
		}
		if dedup[i].created != dedup[j].created {
			return dedup[i].created > dedup[j].created
		}
		return strings.ToLower(dedup[i].ID) < strings.ToLower(dedup[j].ID)
	})

	chatCnt := 0
	for _, it := range dedup {
		if it.IsChat {
			chatCnt++
		}
	}
	return map[string]any{
		"ok":      true,
		"models":  dedup,
		"message": fmt.Sprintf("已拉取 %d 个模型（其中 %d 个对话模型）", len(dedup), chatCnt),
		"source":  "live_api",
	}
}

type LLMResult struct {
	Content          string
	Reasoning        string
	LatencyMs        int
	Tokens           int
	InputTokens      int
	OutputTokens     int
	CacheReadTokens  int
	CacheWriteTokens int
	ReasoningTokens  int
	ExactUsage       bool
	Error            string
	ToolTraces       []ToolTrace
}

// EstimateTextTokens estimates token counts with CJK-aware weights:
// CJK / fullwidth runes (~1.5 tokens each) and Latin/ASCII/punctuation (~0.28 tokens each).
func EstimateTextTokens(text string) int {
	text = strings.TrimSpace(text)
	if text == "" {
		return 0
	}
	var sum float64
	for _, r := range text {
		if r >= 0x2E80 {
			sum += 1.5
		} else {
			sum += 0.28
		}
	}
	n := int(sum + 0.5)
	if n < 1 {
		return 1
	}
	return n
}

func asIntUsage(v any) int {
	switch x := v.(type) {
	case float64:
		if x > 0 {
			return int(x)
		}
	case int:
		if x > 0 {
			return x
		}
	case int64:
		if x > 0 {
			return int(x)
		}
	case json.Number:
		if n, err := x.Int64(); err == nil && n > 0 {
			return int(n)
		}
	}
	return 0
}

func CallLiveModel(
	ctx context.Context,
	ep ResolvedEndpoint,
	sysPrompt, usrPrompt string,
	temperature float64,
	maxTokens int,
	onChunk func(string),
	bridge *BridgeHub,
) LLMResult {
	meta := ProviderCatalog[ep.Provider]
	if meta.Protocol == "subscription_cli" {
		var content, errStr string
		var lat int
		if ep.Transport == "remote_bridge" && bridge != nil {
			content, lat, errStr = bridge.Dispatch(ctx, ep.Provider, ep.Model, sysPrompt, usrPrompt, onChunk)
		} else {
			content, lat, errStr = RunSubscriptionCLI(ctx, ep.Provider, ep.Model, sysPrompt, usrPrompt, ep.KeyOrBin, onChunk)
		}
		inToks := EstimateTextTokens(sysPrompt + "\n" + usrPrompt)
		outToks := EstimateTextTokens(content)
		if errStr != "" && outToks == 0 {
			inToks = 0
		}
		return LLMResult{
			Content:      content,
			LatencyMs:    lat,
			Tokens:       inToks + outToks,
			InputTokens:  inToks,
			OutputTokens: outToks,
			ExactUsage:   false,
			Error:        errStr,
		}
	}
	if meta.Protocol == "anthropic" {
		return streamAnthropicHTTP(ctx, ep, sysPrompt, usrPrompt, temperature, maxTokens, onChunk)
	}
	return streamOpenAIHTTP(ctx, ep, sysPrompt, usrPrompt, temperature, maxTokens, onChunk)
}

func streamOpenAIHTTP(ctx context.Context, ep ResolvedEndpoint, sysPrompt, usrPrompt string, temp float64, maxToks int, onChunk func(string)) LLMResult {
	return streamOpenAIHTTPWithOpts(ctx, ep, sysPrompt, usrPrompt, temp, maxToks, onChunk, true)
}

func streamOpenAIHTTPWithOpts(ctx context.Context, ep ResolvedEndpoint, sysPrompt, usrPrompt string, temp float64, maxToks int, onChunk func(string), includeUsage bool) LLMResult {
	t0 := time.Now()
	var msgs []map[string]string
	if sysPrompt != "" {
		msgs = append(msgs, map[string]string{"role": "system", "content": sysPrompt})
	}
	msgs = append(msgs, map[string]string{"role": "user", "content": usrPrompt})

	body := map[string]any{"model": ep.Model, "messages": msgs, "stream": true}
	if includeUsage {
		body["stream_options"] = map[string]any{"include_usage": true}
	}
	lowM := strings.ToLower(ep.Model)
	isStrictReasoning := strings.Contains(lowM, "o1") || strings.Contains(lowM, "o3") || strings.Contains(lowM, "o4") || strings.Contains(lowM, "reasoner") || strings.Contains(lowM, "qwq")
	if !isStrictReasoning {
		body["temperature"] = temp
		effMax := maxToks
		if effMax > 0 && effMax < 8192 {
			effMax = 8192
		}
		if effMax > 0 {
			body["max_tokens"] = effMax
		}
	}

	b, _ := json.Marshal(body)
	cctx, cancel := context.WithTimeout(ctx, 150*time.Second)
	defer cancel()

	req, err := http.NewRequestWithContext(cctx, http.MethodPost, ep.Transport+"/chat/completions", bytes.NewReader(b))
	if err != nil {
		return LLMResult{Error: err.Error()}
	}
	req.Header.Set("Content-Type", "application/json")
	if ep.KeyOrBin != "" {
		req.Header.Set("Authorization", "Bearer "+ep.KeyOrBin)
	}
	if ep.Provider == "openrouter" {
		req.Header.Set("HTTP-Referer", "https://agora-council.local")
		req.Header.Set("X-Title", "Agora Council")
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: err.Error()}
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		eb, _ := io.ReadAll(io.LimitReader(resp.Body, 400))
		errBody := string(eb)
		if includeUsage && resp.StatusCode == 400 && strings.Contains(strings.ToLower(errBody), "stream_options") {
			return streamOpenAIHTTPWithOpts(ctx, ep, sysPrompt, usrPrompt, temp, maxToks, onChunk, false)
		}
		return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: fmt.Sprintf("HTTP %d: %s", resp.StatusCode, errBody)}
	}

	var outBuf, reasonBuf strings.Builder
	finishReason := ""
	var promptToks, compToks, cacheRead, cacheWrite, reasoningToks, cacheMiss int
	hasCacheMiss := false
	gotUsage := false

	scanner := bufio.NewScanner(resp.Body)
	scanner.Buffer(make([]byte, 64*1024), 1024*1024)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if !strings.HasPrefix(line, "data:") {
			continue
		}
		data := strings.TrimSpace(line[5:])
		if data == "[DONE]" || data == "" {
			continue
		}
		var pkt map[string]any
		if json.Unmarshal([]byte(data), &pkt) != nil {
			continue
		}
		// Parse usage BEFORE checking choices because OpenAI/Qwen/DeepSeek emit
		// the final usage chunk with an empty `choices: []` array.
		if usage, ok := pkt["usage"].(map[string]any); ok && usage != nil {
			pt := asIntUsage(usage["prompt_tokens"])
			if pt == 0 {
				pt = asIntUsage(usage["input_tokens"])
			}
			ct := asIntUsage(usage["completion_tokens"])
			if ct == 0 {
				ct = asIntUsage(usage["output_tokens"])
			}
			if pt > 0 || ct > 0 {
				gotUsage = true
				promptToks = pt
				compToks = ct
				if cr := asIntUsage(usage["prompt_cache_hit_tokens"]); cr > 0 {
					cacheRead = cr
				} else if cr := asIntUsage(usage["cache_read_input_tokens"]); cr > 0 {
					cacheRead = cr
				}
				if ptd, ok := usage["prompt_tokens_details"].(map[string]any); ok && ptd != nil {
					if cr := asIntUsage(ptd["cached_tokens"]); cr > 0 {
						cacheRead = cr
					}
					if cw := asIntUsage(ptd["cache_creation_tokens"]); cw > 0 {
						cacheWrite = cw
					}
				}
				if itd, ok := usage["input_tokens_details"].(map[string]any); ok && itd != nil {
					if cr := asIntUsage(itd["cached_tokens"]); cr > 0 {
						cacheRead = cr
					}
				}
				if cw := asIntUsage(usage["cache_creation_input_tokens"]); cw > 0 {
					cacheWrite = cw
				}
				if _, exists := usage["prompt_cache_miss_tokens"]; exists {
					cacheMiss = asIntUsage(usage["prompt_cache_miss_tokens"])
					hasCacheMiss = true
				}
				if ctd, ok := usage["completion_tokens_details"].(map[string]any); ok && ctd != nil {
					if rt := asIntUsage(ctd["reasoning_tokens"]); rt > 0 {
						reasoningToks = rt
					}
				}
				if otd, ok := usage["output_tokens_details"].(map[string]any); ok && otd != nil {
					if rt := asIntUsage(otd["reasoning_tokens"]); rt > 0 {
						reasoningToks = rt
					}
				}
			}
		}

		choices, _ := pkt["choices"].([]any)
		if len(choices) == 0 {
			continue
		}
		c0, _ := choices[0].(map[string]any)
		if fr := asString(c0["finish_reason"]); fr != "" {
			finishReason = fr
		}
		delta, _ := c0["delta"].(map[string]any)
		if rc := firstNonEmpty(asString(delta["reasoning_content"]), asString(delta["reasoning"])); rc != "" {
			reasonBuf.WriteString(rc)
		}
		if piece, ok := delta["content"].(string); ok && piece != "" {
			outBuf.WriteString(piece)
			if onChunk != nil {
				onChunk(piece)
			}
		}
	}
	if err := scanner.Err(); err != nil && strings.TrimSpace(outBuf.String()) == "" {
		return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: err.Error()}
	}
	txt := strings.TrimSpace(outBuf.String())
	reasonTxt := strings.TrimSpace(reasonBuf.String())

	var inToks, outToks, totalToks int
	if gotUsage {
		if hasCacheMiss {
			inToks = cacheMiss
		} else {
			inToks = maxInt(0, promptToks-cacheRead-cacheWrite)
		}
		outToks = compToks
		if reasoningToks == 0 && reasonTxt != "" && outToks > 0 {
			estR := EstimateTextTokens(reasonTxt)
			if estR > outToks {
				estR = outToks
			}
			reasoningToks = estR
		}
		totalToks = inToks + outToks + cacheRead + cacheWrite
	} else {
		inToks = EstimateTextTokens(sysPrompt + "\n" + usrPrompt)
		reasoningToks = EstimateTextTokens(reasonTxt)
		outToks = EstimateTextTokens(txt) + reasoningToks
		totalToks = inToks + outToks
	}

	if txt == "" && reasonTxt != "" {
		msg := "模型思考内容耗尽输出额度，未返回正文（请重试或更换模型）"
		if finishReason != "" {
			msg = fmt.Sprintf("%s [finish_reason=%s]", msg, finishReason)
		}
		return LLMResult{
			Reasoning:        reasonTxt,
			LatencyMs:        int(time.Since(t0).Milliseconds()),
			Tokens:           totalToks,
			InputTokens:      inToks,
			OutputTokens:     outToks,
			CacheReadTokens:  cacheRead,
			CacheWriteTokens: cacheWrite,
			ReasoningTokens:  reasoningToks,
			ExactUsage:       gotUsage,
			Error:            msg,
		}
	}
	return LLMResult{
		Content:          txt,
		Reasoning:        reasonTxt,
		LatencyMs:        int(time.Since(t0).Milliseconds()),
		Tokens:           maxInt(1, totalToks),
		InputTokens:      inToks,
		OutputTokens:     outToks,
		CacheReadTokens:  cacheRead,
		CacheWriteTokens: cacheWrite,
		ReasoningTokens:  reasoningToks,
		ExactUsage:       gotUsage,
	}
}

func streamAnthropicHTTP(ctx context.Context, ep ResolvedEndpoint, sysPrompt, usrPrompt string, temp float64, maxToks int, onChunk func(string)) LLMResult {
	t0 := time.Now()
	if temp > 1.0 {
		temp = 1.0
	}
	effMax := maxToks
	if effMax < 4096 {
		effMax = 4096
	}
	body := map[string]any{
		"model":       ep.Model,
		"max_tokens":  effMax,
		"temperature": temp,
		"messages":    []map[string]string{{"role": "user", "content": usrPrompt}},
		"stream":      true,
	}
	if sysPrompt != "" {
		body["system"] = sysPrompt
	}
	b, _ := json.Marshal(body)
	cctx, cancel := context.WithTimeout(ctx, 150*time.Second)
	defer cancel()

	req, err := http.NewRequestWithContext(cctx, http.MethodPost, ep.Transport+"/messages", bytes.NewReader(b))
	if err != nil {
		return LLMResult{Error: err.Error()}
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("x-api-key", ep.KeyOrBin)
	req.Header.Set("anthropic-version", "2023-06-01")

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: err.Error()}
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		eb, _ := io.ReadAll(io.LimitReader(resp.Body, 400))
		return LLMResult{LatencyMs: int(time.Since(t0).Milliseconds()), Error: fmt.Sprintf("HTTP %d: %s", resp.StatusCode, string(eb))}
	}

	var outBuf strings.Builder
	var inToks, outToks, cacheRead, cacheWrite int
	gotUsage := false

	scanner := bufio.NewScanner(resp.Body)
	scanner.Buffer(make([]byte, 64*1024), 1024*1024)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if !strings.HasPrefix(line, "data:") {
			continue
		}
		var pkt map[string]any
		if json.Unmarshal([]byte(strings.TrimSpace(line[5:])), &pkt) != nil {
			continue
		}
		switch asString(pkt["type"]) {
		case "content_block_delta":
			if delta, ok := pkt["delta"].(map[string]any); ok {
				if piece, ok := delta["text"].(string); ok && piece != "" {
					outBuf.WriteString(piece)
					if onChunk != nil {
						onChunk(piece)
					}
				}
			}
		case "message_start":
			if msg, ok := pkt["message"].(map[string]any); ok && msg != nil {
				if u, ok := msg["usage"].(map[string]any); ok && u != nil {
					gotUsage = true
					inToks = asIntUsage(u["input_tokens"])
					cacheRead = asIntUsage(u["cache_read_input_tokens"])
					cacheWrite = asIntUsage(u["cache_creation_input_tokens"])
					if ot := asIntUsage(u["output_tokens"]); ot > outToks {
						outToks = ot
					}
				}
			}
		case "message_delta":
			if u, ok := pkt["usage"].(map[string]any); ok && u != nil {
				gotUsage = true
				if ot := asIntUsage(u["output_tokens"]); ot > outToks {
					outToks = ot
				}
				if it := asIntUsage(u["input_tokens"]); it > 0 && inToks == 0 {
					inToks = it
				}
				if cr := asIntUsage(u["cache_read_input_tokens"]); cr > 0 && cacheRead == 0 {
					cacheRead = cr
				}
				if cw := asIntUsage(u["cache_creation_input_tokens"]); cw > 0 && cacheWrite == 0 {
					cacheWrite = cw
				}
			}
		}
	}
	txt := strings.TrimSpace(outBuf.String())
	totalToks := inToks + outToks + cacheRead + cacheWrite
	if !gotUsage || totalToks == 0 {
		inToks = EstimateTextTokens(sysPrompt + "\n" + usrPrompt)
		outToks = EstimateTextTokens(txt)
		cacheRead = 0
		cacheWrite = 0
		totalToks = inToks + outToks
		gotUsage = false
	}
	return LLMResult{
		Content:          txt,
		LatencyMs:        int(time.Since(t0).Milliseconds()),
		Tokens:           maxInt(1, totalToks),
		InputTokens:      inToks,
		OutputTokens:     outToks,
		CacheReadTokens:  cacheRead,
		CacheWriteTokens: cacheWrite,
		ExactUsage:       gotUsage,
	}
}
