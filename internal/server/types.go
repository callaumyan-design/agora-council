package server

const Version = "2.7.0"

var Aliases = []string{"Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Eta", "Theta"}

type ProviderMeta struct {
	ID                string   `json:"id"`
	Name              string   `json:"name"`
	Badge             string   `json:"badge"`
	EnvVar            string   `json:"env_var"`
	BaseURL           string   `json:"base_url"`
	Protocol          string   `json:"protocol"`
	RequiresKey       bool     `json:"requires_key"`
	RecommendedModels []string `json:"recommended_models"`
}

type StanceMeta struct {
	ID     string `json:"id"`
	Name   string `json:"name"`
	Short  string `json:"short"`
	Prompt string `json:"prompt"`
}

type SeatConfig struct {
	SeatID            string  `json:"seat_id"`
	DisplayName       string  `json:"display_name"`
	Provider          string  `json:"provider"`
	Model             string  `json:"model"`
	StanceID          string  `json:"stance_id"`
	StanceName        string  `json:"stance_name"`
	StancePrompt      string  `json:"stance_prompt"`
	RoleReason        string  `json:"role_reason,omitempty"`
	Temperature       float64 `json:"temperature"`
	EffectiveProvider string  `json:"effective_provider,omitempty"`
	EffectiveModel    string  `json:"effective_model,omitempty"`
	RoutedNote        string  `json:"routed_note,omitempty"`
	Alias             string  `json:"alias,omitempty"`
}

type LineupTemplate struct {
	ID          string       `json:"id"`
	Name        string       `json:"name"`
	Description string       `json:"description"`
	Seats       []SeatConfig `json:"seats"`
}

type DeliberationRequest struct {
	Question        string       `json:"question"`
	Context         string       `json:"context"`
	Mode            string       `json:"mode"`
	RebuttalRounds  int          `json:"rebuttal_rounds"`
	AutoAssignRoles bool         `json:"auto_assign_roles"`
	Seats           []SeatConfig `json:"seats"`
	ArbiterProvider string       `json:"arbiter_provider"`
	ArbiterModel    string       `json:"arbiter_model"`
	ParentSessionID string       `json:"parent_session_id"`
	EnableTools     *bool        `json:"enable_tools,omitempty"`
	AllowedTools    []string     `json:"allowed_tools,omitempty"`
	MaxToolSteps    int          `json:"max_tool_steps,omitempty"`
}

type FollowUpRequest struct {
	Constraint     string `json:"constraint"`
	Mode           string `json:"mode"`
	RebuttalRounds int    `json:"rebuttal_rounds"`
	EnableTools    *bool  `json:"enable_tools,omitempty"`
}

type CriteriaScores struct {
	Logic       float64 `json:"logic"`
	Feasibility float64 `json:"feasibility"`
	RiskControl float64 `json:"risk_control"`
	Insight     float64 `json:"insight"`
	Weighted    float64 `json:"weighted,omitempty"`
}

type PeerTargetCritique struct {
	TargetAlias string         `json:"target_alias"`
	Scores      CriteriaScores `json:"scores"`
	Merit       string         `json:"merit"`
	Flaw        string         `json:"flaw"`
}

var ProviderOrder = []string{
	"chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay",
	"openrouter", "openai", "anthropic", "gemini",
	"deepseek", "siliconflow", "qwen", "moonshot", "zhipu", "xai", "ollama", "custom",
}

var ProviderCatalog = map[string]ProviderMeta{
	"chatgpt_sub": {
		ID: "chatgpt_sub", Name: "本机 ChatGPT Plus/Pro 订阅 (Codex CLI)", Badge: "本机订阅 · 零API费",
		Protocol: "subscription_cli", RequiresKey: false, RecommendedModels: []string{"default", "gpt-5", "o3"},
	},
	"claude_sub": {
		ID: "claude_sub", Name: "本机 Claude Pro/Max 订阅 (Claude Code CLI)", Badge: "本机订阅 · 零API费",
		Protocol: "subscription_cli", RequiresKey: false, RecommendedModels: []string{"default", "sonnet", "opus"},
	},
	"antigravity_sub": {
		ID: "antigravity_sub", Name: "本机 Antigravity / Google AI 订阅 (agy / gemini CLI)", Badge: "本机订阅 · 零API费",
		Protocol: "subscription_cli", RequiresKey: false, RecommendedModels: []string{"default", "gemini-2.5-pro", "gemini-2.5-flash"},
	},
	"manual_relay": {
		ID: "manual_relay", Name: "桌面/网页订阅客户端接力 (免安装 CLI · 复制粘贴协同)", Badge: "网页/App 订阅接力",
		Protocol: "manual_relay", RequiresKey: false, RecommendedModels: []string{"ChatGPT Plus/Pro 窗口", "Claude Pro/Max 窗口", "Antigravity 对话窗口"},
	},
	"openrouter": {
		ID: "openrouter", Name: "OpenRouter (单 Key 通行全球模型)", Badge: "推荐网关",
		EnvVar: "OPENROUTER_API_KEY", BaseURL: "https://openrouter.ai/api/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"openai/gpt-4o", "anthropic/claude-sonnet-4", "google/gemini-2.5-pro", "deepseek/deepseek-r1", "x-ai/grok-3"},
	},
	"openai": {
		ID: "openai", Name: "OpenAI 官方", Badge: "国际旗舰",
		EnvVar: "OPENAI_API_KEY", BaseURL: "https://api.openai.com/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"gpt-4o", "gpt-4.1", "o3-mini"},
	},
	"anthropic": {
		ID: "anthropic", Name: "Anthropic Claude 官方", Badge: "国际旗舰",
		EnvVar: "ANTHROPIC_API_KEY", BaseURL: "https://api.anthropic.com/v1", Protocol: "anthropic", RequiresKey: true,
		RecommendedModels: []string{"claude-sonnet-4-20250514", "claude-3-7-sonnet-latest"},
	},
	"gemini": {
		ID: "gemini", Name: "Google Gemini 官方", Badge: "国际旗舰",
		EnvVar: "GEMINI_API_KEY", BaseURL: "https://generativelanguage.googleapis.com/v1beta/openai", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"gemini-2.5-pro", "gemini-2.5-flash"},
	},
	"deepseek": {
		ID: "deepseek", Name: "DeepSeek 深度求索", Badge: "国产旗舰",
		EnvVar: "DEEPSEEK_API_KEY", BaseURL: "https://api.deepseek.com/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"deepseek-chat", "deepseek-reasoner"},
	},
	"siliconflow": {
		ID: "siliconflow", Name: "SiliconFlow 硅基流动 (单 Key 多模型)", Badge: "国内聚合",
		EnvVar: "SILICONFLOW_API_KEY", BaseURL: "https://api.siliconflow.cn/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"deepseek-ai/DeepSeek-R1", "deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct", "THUDM/glm-4-9b-chat"},
	},
	"qwen": {
		ID: "qwen", Name: "阿里云百炼 · 通义千问 Qwen", Badge: "国产旗舰",
		EnvVar: "DASHSCOPE_API_KEY", BaseURL: "https://dashscope.aliyuncs.com/compatible-mode/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"qwen-max", "qwen-plus", "qwq-32b"},
	},
	"moonshot": {
		ID: "moonshot", Name: "Moonshot · Kimi 月之暗面", Badge: "国产旗舰",
		EnvVar: "MOONSHOT_API_KEY", BaseURL: "https://api.moonshot.cn/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"kimi-k2-0711-preview", "moonshot-v1-32k"},
	},
	"zhipu": {
		ID: "zhipu", Name: "智谱清言 GLM", Badge: "国产旗舰",
		EnvVar: "ZHIPU_API_KEY", BaseURL: "https://open.bigmodel.cn/api/paas/v4", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"glm-4-plus", "glm-4-air"},
	},
	"xai": {
		ID: "xai", Name: "xAI Grok", Badge: "国际旗舰",
		EnvVar: "XAI_API_KEY", BaseURL: "https://api.x.ai/v1", Protocol: "openai", RequiresKey: true,
		RecommendedModels: []string{"grok-3", "grok-3-mini"},
	},
	"ollama": {
		ID: "ollama", Name: "Ollama 本地模型", Badge: "本地零成本",
		EnvVar: "OLLAMA_BASE_URL", BaseURL: "http://localhost:11434/v1", Protocol: "openai", RequiresKey: false,
		RecommendedModels: []string{"qwen2.5:14b", "llama3.1:8b", "deepseek-r1:14b"},
	},
	"custom": {
		ID: "custom", Name: "自定义 OpenAI 兼容网关 (OneAPI / vLLM / LiteLLM)", Badge: "自定义",
		EnvVar: "CUSTOM_OPENAI_API_KEY", BaseURL: "", Protocol: "openai", RequiresKey: false,
		RecommendedModels: []string{"gpt-4o", "claude-3-7-sonnet", "deepseek-v3"},
	},
}

var CognitiveStances = map[string]StanceMeta{
	"first_principles": {
		ID: "first_principles", Name: "核心问题拆解", Short: "抓住关键条件与核心因果",
		Prompt: "剥离表面焦虑和从众说法，把问题还原成最关键的几个现实条件和因果关系，直接判断哪条路更符合用户的真实目标。",
	},
	"devils_advocate": {
		ID: "devils_advocate", Name: "风险与盲点质疑", Short: "挑出隐含漏洞与容易踩的坑",
		Prompt: "专门找主流想法和乐观假设里的漏洞、隐性成本和容易踩的坑，提出刺耳但有根据的反面提醒，不随大流附和。",
	},
	"pragmatic_operator": {
		ID: "pragmatic_operator", Name: "现实落地与执行", Short: "紧盯时间、短板与可执行路径",
		Prompt: "紧盯当前的时间窗口、预算、能力短板和现实门槛，给出不依赖理想化前提、眼下就能一步步验证和推进的具体做法。",
	},
	"quant_risk": {
		ID: "quant_risk", Name: "成本收益与容错评估", Short: "算清时间账、经济账与退路",
		Prompt: "算清楚时间账、经济账、退路和最坏情况的承受能力，区分哪些选择一旦走错代价很高、哪些可以低成本试错调整。",
	},
	"long_term_strategist": {
		ID: "long_term_strategist", Name: "中长期走势与后手", Short: "看清 3-5 年变化与反转条件",
		Prompt: "往后看 3-5 年的行业变化、连锁影响和不同选择的长期上限，指出在哪些具体条件变化下结论会反转。",
	},
	"user_humanist": {
		ID: "user_humanist", Name: "个人适配与心理动机", Short: "关注真实意愿与可持续性",
		Prompt: "从当事人的真实意愿、抗压能力、生活节奏和相关方关系出发，指出纸面上看似合理、但实际很难坚持或违背人性的地方。",
	},
	"blue_proponent": {
		ID: "blue_proponent", Name: "正方主推", Short: "论证主动推进的收益与窗口",
		Prompt: "作为正方主推视角，全力论证主动出击、把握机会的收益和错过窗口的代价，给出最有说服力的推进理由与方案。",
	},
	"red_prosecutor": {
		ID: "red_prosecutor", Name: "反方施压", Short: "压力测试与守住安全底线",
		Prompt: "作为反方施压视角，对激进方案做极限压力测试，模拟最坏情况和前提落空时的后果，帮用户守住安全底线。",
	},
}

func SubscriptionTrioSeats() []SeatConfig {
	return []SeatConfig{
		{SeatID: "seat_1", DisplayName: "ChatGPT 订阅 (Codex)", Provider: "chatgpt_sub", Model: "default", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
		{SeatID: "seat_2", DisplayName: "Claude 订阅 (Claude Code)", Provider: "claude_sub", Model: "default", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
		{SeatID: "seat_3", DisplayName: "Antigravity 订阅 (agy)", Provider: "antigravity_sub", Model: "default", StanceID: "long_term_strategist", StanceName: CognitiveStances["long_term_strategist"].Name, StancePrompt: CognitiveStances["long_term_strategist"].Prompt, Temperature: 0.6},
		{SeatID: "seat_4", DisplayName: "Antigravity 实操席", Provider: "antigravity_sub", Model: "default", StanceID: "pragmatic_operator", StanceName: CognitiveStances["pragmatic_operator"].Name, StancePrompt: CognitiveStances["pragmatic_operator"].Prompt, Temperature: 0.55},
	}
}

func DefaultSeats() []SeatConfig {
	// Default to Local Subscription Trio in Windows standalone .exe (auto-falls back to API or Demo if CLIs not yet installed!)
	return SubscriptionTrioSeats()
}

func GetLineupTemplates() []LineupTemplate {
	return []LineupTemplate{
		{
			ID: "local_subscription_trio", Name: "本机三大订阅联席 (ChatGPT 订阅 + Claude 订阅 + Antigravity 订阅)",
			Description: "零 API 扣费：直接调用本机已登录的 Codex CLI、Claude Code CLI 与 Antigravity (agy/gemini) CLI 展开多轮激辩。",
			Seats:       SubscriptionTrioSeats(),
		},
		{
			ID: "manual_desktop_relay", Name: "网页/桌面订阅免 CLI 接力 (ChatGPT + Claude + Antigravity 窗口协同)",
			Description: "无需安装命令行或配置密钥：自动生成每轮匿名提示词，一键复制到你打开的 ChatGPT / Claude / Antigravity 窗口并粘贴回传。",
			Seats: []SeatConfig{
				{SeatID: "seat_1", DisplayName: "ChatGPT 桌面/网页版", Provider: "manual_relay", Model: "ChatGPT Plus/Pro 窗口", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
				{SeatID: "seat_2", DisplayName: "Claude 桌面/网页版", Provider: "manual_relay", Model: "Claude Pro/Max 窗口", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
				{SeatID: "seat_3", DisplayName: "Google Antigravity 窗口", Provider: "manual_relay", Model: "Antigravity 对话窗口", StanceID: "long_term_strategist", StanceName: CognitiveStances["long_term_strategist"].Name, StancePrompt: CognitiveStances["long_term_strategist"].Prompt, Temperature: 0.6},
			},
		},
		{
			ID: "global_flagship", Name: "全球四大旗舰 API (GPT + Claude + Gemini + DeepSeek)",
			Description: "四大主流模型各执不同认知透镜（若本机已装对应订阅 CLI，无 API Key 时也会自动复用本机订阅）。",
			Seats: []SeatConfig{
				{SeatID: "seat_1", DisplayName: "GPT-4o", Provider: "openai", Model: "gpt-4o", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
				{SeatID: "seat_2", DisplayName: "Claude Sonnet 4", Provider: "anthropic", Model: "claude-sonnet-4-20250514", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
				{SeatID: "seat_3", DisplayName: "Gemini 2.5 Pro", Provider: "gemini", Model: "gemini-2.5-pro", StanceID: "long_term_strategist", StanceName: CognitiveStances["long_term_strategist"].Name, StancePrompt: CognitiveStances["long_term_strategist"].Prompt, Temperature: 0.6},
				{SeatID: "seat_4", DisplayName: "DeepSeek-R1", Provider: "deepseek", Model: "deepseek-reasoner", StanceID: "pragmatic_operator", StanceName: CognitiveStances["pragmatic_operator"].Name, StancePrompt: CognitiveStances["pragmatic_operator"].Prompt, Temperature: 0.55},
			},
		},
		{
			ID: "openrouter_allstar", Name: "OpenRouter 单钥全明星 (仅需 1 个 OpenRouter Key)",
			Description: "通过单一 OpenRouter 密钥同时驱动 OpenAI、Anthropic、Google 与 DeepSeek。",
			Seats: []SeatConfig{
				{SeatID: "seat_1", DisplayName: "GPT-4o (OR)", Provider: "openrouter", Model: "openai/gpt-4o", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
				{SeatID: "seat_2", DisplayName: "Claude Sonnet 4 (OR)", Provider: "openrouter", Model: "anthropic/claude-sonnet-4", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
				{SeatID: "seat_3", DisplayName: "Gemini 2.5 Pro (OR)", Provider: "openrouter", Model: "google/gemini-2.5-pro", StanceID: "long_term_strategist", StanceName: CognitiveStances["long_term_strategist"].Name, StancePrompt: CognitiveStances["long_term_strategist"].Prompt, Temperature: 0.6},
				{SeatID: "seat_4", DisplayName: "DeepSeek R1 (OR)", Provider: "openrouter", Model: "deepseek/deepseek-r1", StanceID: "quant_risk", StanceName: CognitiveStances["quant_risk"].Name, StancePrompt: CognitiveStances["quant_risk"].Prompt, Temperature: 0.55},
			},
		},
		{
			ID: "cn_flagship", Name: "国产四大主力联席 (DeepSeek + 通义千问 + Kimi + 智谱 GLM)",
			Description: "国内主流大模型直连阵容。",
			Seats: []SeatConfig{
				{SeatID: "seat_1", DisplayName: "DeepSeek-R1", Provider: "deepseek", Model: "deepseek-reasoner", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
				{SeatID: "seat_2", DisplayName: "通义千问 Qwen-Max", Provider: "qwen", Model: "qwen-max", StanceID: "pragmatic_operator", StanceName: CognitiveStances["pragmatic_operator"].Name, StancePrompt: CognitiveStances["pragmatic_operator"].Prompt, Temperature: 0.6},
				{SeatID: "seat_3", DisplayName: "Kimi K2", Provider: "moonshot", Model: "kimi-k2-0711-preview", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
				{SeatID: "seat_4", DisplayName: "智谱 GLM-4-Plus", Provider: "zhipu", Model: "glm-4-plus", StanceID: "quant_risk", StanceName: CognitiveStances["quant_risk"].Name, StancePrompt: CognitiveStances["quant_risk"].Prompt, Temperature: 0.55},
			},
		},
		{
			ID: "siliconflow_hub", Name: "硅基流动单钥异构席位 (仅需 1 个 SiliconFlow Key)",
			Description: "国内单 Key 聚合方案：同时调度 DeepSeek-R1、DeepSeek-V3、Qwen-72B 与 GLM-4 展开辩论。",
			Seats: []SeatConfig{
				{SeatID: "seat_1", DisplayName: "DeepSeek-R1 (SF)", Provider: "siliconflow", Model: "deepseek-ai/DeepSeek-R1", StanceID: "first_principles", StanceName: CognitiveStances["first_principles"].Name, StancePrompt: CognitiveStances["first_principles"].Prompt, Temperature: 0.6},
				{SeatID: "seat_2", DisplayName: "Qwen2.5-72B (SF)", Provider: "siliconflow", Model: "Qwen/Qwen2.5-72B-Instruct", StanceID: "devils_advocate", StanceName: CognitiveStances["devils_advocate"].Name, StancePrompt: CognitiveStances["devils_advocate"].Prompt, Temperature: 0.65},
				{SeatID: "seat_3", DisplayName: "DeepSeek-V3 (SF)", Provider: "siliconflow", Model: "deepseek-ai/DeepSeek-V3", StanceID: "pragmatic_operator", StanceName: CognitiveStances["pragmatic_operator"].Name, StancePrompt: CognitiveStances["pragmatic_operator"].Prompt, Temperature: 0.6},
				{SeatID: "seat_4", DisplayName: "GLM-4 (SF)", Provider: "siliconflow", Model: "THUDM/glm-4-9b-chat", StanceID: "quant_risk", StanceName: CognitiveStances["quant_risk"].Name, StancePrompt: CognitiveStances["quant_risk"].Prompt, Temperature: 0.55},
			},
		},
	}
}
