"""Built-in mainstream AI provider catalog, cognitive stances, and council presets."""

from __future__ import annotations

from typing import Any, Dict, List

ALIASES = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Eta", "Theta"]

PROVIDER_CATALOG: Dict[str, Dict[str, Any]] = {
    "chatgpt_sub": {
        "id": "chatgpt_sub",
        "name": "本机 ChatGPT Plus/Pro 订阅 (Codex CLI)",
        "badge": "本机订阅 · 零API费",
        "env_var": "",
        "base_url": "",
        "protocol": "subscription_cli",
        "requires_key": False,
        "recommended_models": ["default", "gpt-5", "o3"],
    },
    "claude_sub": {
        "id": "claude_sub",
        "name": "本机 Claude Pro/Max 订阅 (Claude Code CLI)",
        "badge": "本机订阅 · 零API费",
        "env_var": "",
        "base_url": "",
        "protocol": "subscription_cli",
        "requires_key": False,
        "recommended_models": ["default", "sonnet", "opus"],
    },
    "antigravity_sub": {
        "id": "antigravity_sub",
        "name": "本机 Antigravity / Google AI 订阅 (agy / gemini CLI)",
        "badge": "本机订阅 · 零API费",
        "env_var": "",
        "base_url": "",
        "protocol": "subscription_cli",
        "requires_key": False,
        "recommended_models": ["default", "gemini-2.5-pro", "gemini-2.5-flash"],
    },
    "manual_relay": {
        "id": "manual_relay",
        "name": "桌面/网页订阅客户端接力 (免安装 CLI · 复制粘贴协同)",
        "badge": "网页/App 订阅接力",
        "env_var": "",
        "base_url": "",
        "protocol": "manual_relay",
        "requires_key": False,
        "recommended_models": ["ChatGPT Plus/Pro 窗口", "Claude Pro/Max 窗口", "Antigravity 对话窗口"],
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter (单 Key 通行全球模型)",
        "badge": "推荐网关",
        "env_var": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": [
            "openai/gpt-4o",
            "anthropic/claude-sonnet-4",
            "google/gemini-2.5-pro",
            "deepseek/deepseek-r1",
            "x-ai/grok-3",
            "qwen/qwen-2.5-72b-instruct",
        ],
    },
    "openai": {
        "id": "openai",
        "name": "OpenAI 官方",
        "badge": "国际旗舰",
        "env_var": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["gpt-4o", "gpt-4.1", "o3-mini", "gpt-4o-mini"],
    },
    "anthropic": {
        "id": "anthropic",
        "name": "Anthropic Claude 官方",
        "badge": "国际旗舰",
        "env_var": "ANTHROPIC_API_KEY",
        "base_url": "https://api.anthropic.com/v1",
        "protocol": "anthropic",
        "requires_key": True,
        "recommended_models": [
            "claude-sonnet-4-20250514",
            "claude-3-7-sonnet-latest",
            "claude-3-5-haiku-latest",
        ],
    },
    "gemini": {
        "id": "gemini",
        "name": "Google Gemini 官方",
        "badge": "国际旗舰",
        "env_var": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
    },
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek 深度求索",
        "badge": "国产旗舰",
        "env_var": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "siliconflow": {
        "id": "siliconflow",
        "name": "SiliconFlow 硅基流动 (单 Key 多模型)",
        "badge": "国内聚合",
        "env_var": "SILICONFLOW_API_KEY",
        "base_url": "https://api.siliconflow.cn/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": [
            "deepseek-ai/DeepSeek-R1",
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen2.5-72B-Instruct",
            "THUDM/glm-4-9b-chat",
        ],
    },
    "qwen": {
        "id": "qwen",
        "name": "阿里云百炼 · 通义千问 Qwen",
        "badge": "国产旗舰",
        "env_var": "DASHSCOPE_API_KEY",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["qwen-max", "qwen-plus", "qwq-32b"],
    },
    "moonshot": {
        "id": "moonshot",
        "name": "Moonshot · Kimi 月之暗面",
        "badge": "国产旗舰",
        "env_var": "MOONSHOT_API_KEY",
        "base_url": "https://api.moonshot.cn/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["kimi-k2-0711-preview", "moonshot-v1-32k"],
    },
    "zhipu": {
        "id": "zhipu",
        "name": "智谱清言 GLM",
        "badge": "国产旗舰",
        "env_var": "ZHIPU_API_KEY",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["glm-4-plus", "glm-4-air", "glm-z1-air"],
    },
    "xai": {
        "id": "xai",
        "name": "xAI Grok",
        "badge": "国际旗舰",
        "env_var": "XAI_API_KEY",
        "base_url": "https://api.x.ai/v1",
        "protocol": "openai",
        "requires_key": True,
        "recommended_models": ["grok-3", "grok-3-mini"],
    },
    "ollama": {
        "id": "ollama",
        "name": "Ollama 本地模型",
        "badge": "本地零成本",
        "env_var": "OLLAMA_BASE_URL",
        "base_url": "http://localhost:11434/v1",
        "protocol": "openai",
        "requires_key": False,
        "recommended_models": ["qwen2.5:14b", "llama3.1:8b", "deepseek-r1:14b", "mistral:latest"],
    },
    "custom": {
        "id": "custom",
        "name": "自定义 OpenAI 兼容网关 (OneAPI / vLLM / LiteLLM)",
        "badge": "自定义",
        "env_var": "CUSTOM_OPENAI_API_KEY",
        "base_url": "",
        "protocol": "openai",
        "requires_key": False,
        "recommended_models": ["gpt-4o", "claude-3-7-sonnet", "deepseek-v3"],
    },
}


COGNITIVE_STANCES: Dict[str, Dict[str, str]] = {
    "first_principles": {
        "id": "first_principles",
        "name": "核心问题拆解",
        "short": "抓住关键条件与核心因果",
        "prompt": (
            "剥离表面焦虑和从众说法，把问题还原成最关键的几个现实条件和因果关系，"
            "直接判断哪条路更符合用户的真实目标。"
        ),
    },
    "devils_advocate": {
        "id": "devils_advocate",
        "name": "风险与盲点质疑",
        "short": "挑出隐含漏洞与容易踩的坑",
        "prompt": (
            "专门找主流想法和乐观假设里的漏洞、隐性成本和容易踩的坑，"
            "提出刺耳但有根据的反面提醒，不随大流附和。"
        ),
    },
    "pragmatic_operator": {
        "id": "pragmatic_operator",
        "name": "现实落地与执行",
        "short": "紧盯时间、短板与可执行路径",
        "prompt": (
            "紧盯当前的时间窗口、预算、能力短板和现实门槛，"
            "给出不依赖理想化前提、眼下就能一步步验证和推进的具体做法。"
        ),
    },
    "quant_risk": {
        "id": "quant_risk",
        "name": "成本收益与容错评估",
        "short": "算清时间账、经济账与退路",
        "prompt": (
            "算清楚时间账、经济账、退路和最坏情况的承受能力，"
            "区分哪些选择一旦走错代价很高、哪些可以低成本试错调整。"
        ),
    },
    "long_term_strategist": {
        "id": "long_term_strategist",
        "name": "中长期走势与后手",
        "short": "看清 3-5 年变化与反转条件",
        "prompt": (
            "往后看 3-5 年的行业变化、连锁影响和不同选择的长期上限，"
            "指出在哪些具体条件变化下结论会反转。"
        ),
    },
    "user_humanist": {
        "id": "user_humanist",
        "name": "个人适配与心理动机",
        "short": "关注真实意愿与可持续性",
        "prompt": (
            "从当事人的真实意愿、抗压能力、生活节奏和相关方关系出发，"
            "指出纸面上看似合理、但实际很难坚持或违背人性的地方。"
        ),
    },
    "blue_proponent": {
        "id": "blue_proponent",
        "name": "正方主推",
        "short": "论证主动推进的收益与窗口",
        "prompt": (
            "作为正方主推视角，全力论证主动出击、把握机会的收益和错过窗口的代价，"
            "给出最有说服力的推进理由与方案。"
        ),
    },
    "red_prosecutor": {
        "id": "red_prosecutor",
        "name": "反方施压",
        "short": "压力测试与守住安全底线",
        "prompt": (
            "作为反方施压视角，对激进方案做极限压力测试，"
            "模拟最坏情况和前提落空时的后果，帮用户守住安全底线。"
        ),
    },
}


def get_default_seats() -> List[Dict[str, Any]]:
    """Default 4-seat heterogeneous flagship council."""
    return [
        {
            "seat_id": "seat_1",
            "display_name": "GPT-4o",
            "provider": "openai",
            "model": "gpt-4o",
            "stance_id": "first_principles",
            "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
            "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
            "temperature": 0.6,
        },
        {
            "seat_id": "seat_2",
            "display_name": "Claude Sonnet 4",
            "provider": "anthropic",
            "model": "claude-sonnet-4-20250514",
            "stance_id": "devils_advocate",
            "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
            "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
            "temperature": 0.65,
        },
        {
            "seat_id": "seat_3",
            "display_name": "Gemini 2.5 Pro",
            "provider": "gemini",
            "model": "gemini-2.5-pro",
            "stance_id": "long_term_strategist",
            "stance_name": COGNITIVE_STANCES["long_term_strategist"]["name"],
            "stance_prompt": COGNITIVE_STANCES["long_term_strategist"]["prompt"],
            "temperature": 0.6,
        },
        {
            "seat_id": "seat_4",
            "display_name": "DeepSeek-R1",
            "provider": "deepseek",
            "model": "deepseek-reasoner",
            "stance_id": "pragmatic_operator",
            "stance_name": COGNITIVE_STANCES["pragmatic_operator"]["name"],
            "stance_prompt": COGNITIVE_STANCES["pragmatic_operator"]["prompt"],
            "temperature": 0.55,
        },
    ]


SUBSCRIPTION_TRIO_SEATS: List[Dict[str, Any]] = [
    {
        "seat_id": "seat_1",
        "display_name": "ChatGPT 订阅 (Codex)",
        "provider": "chatgpt_sub",
        "model": "default",
        "stance_id": "first_principles",
        "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
        "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
        "temperature": 0.6,
    },
    {
        "seat_id": "seat_2",
        "display_name": "Claude 订阅 (Claude Code)",
        "provider": "claude_sub",
        "model": "default",
        "stance_id": "devils_advocate",
        "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
        "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
        "temperature": 0.65,
    },
    {
        "seat_id": "seat_3",
        "display_name": "Antigravity 订阅 (agy)",
        "provider": "antigravity_sub",
        "model": "default",
        "stance_id": "long_term_strategist",
        "stance_name": COGNITIVE_STANCES["long_term_strategist"]["name"],
        "stance_prompt": COGNITIVE_STANCES["long_term_strategist"]["prompt"],
        "temperature": 0.6,
    },
    {
        "seat_id": "seat_4",
        "display_name": "Antigravity 实操席",
        "provider": "antigravity_sub",
        "model": "default",
        "stance_id": "pragmatic_operator",
        "stance_name": COGNITIVE_STANCES["pragmatic_operator"]["name"],
        "stance_prompt": COGNITIVE_STANCES["pragmatic_operator"]["prompt"],
        "temperature": 0.55,
    },
]


COUNCIL_LINEUP_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "local_subscription_trio",
        "name": "本机三大订阅联席 (ChatGPT 订阅 + Claude 订阅 + Antigravity 订阅)",
        "description": "零 API 扣费：直接调用本机已登录的 Codex CLI、Claude Code CLI 与 Antigravity (agy/gemini) CLI 展开多轮激辩（支持本机直跑或远程桥接）。",
        "seats": SUBSCRIPTION_TRIO_SEATS,
    },
    {
        "id": "manual_desktop_relay",
        "name": "网页/桌面订阅免 CLI 接力 (ChatGPT + Claude + Antigravity 窗口协同)",
        "description": "无需安装任何命令行或配置密钥：自动生成每轮匿名质询提示词，一键复制到你电脑打开的 ChatGPT / Claude / Antigravity 窗口并粘贴回传。",
        "seats": [
            {
                "seat_id": "seat_1",
                "display_name": "ChatGPT 桌面/网页版",
                "provider": "manual_relay",
                "model": "ChatGPT Plus/Pro 窗口",
                "stance_id": "first_principles",
                "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
                "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_2",
                "display_name": "Claude 桌面/网页版",
                "provider": "manual_relay",
                "model": "Claude Pro/Max 窗口",
                "stance_id": "devils_advocate",
                "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
                "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
                "temperature": 0.65,
            },
            {
                "seat_id": "seat_3",
                "display_name": "Google Antigravity 窗口",
                "provider": "manual_relay",
                "model": "Antigravity 对话窗口",
                "stance_id": "long_term_strategist",
                "stance_name": COGNITIVE_STANCES["long_term_strategist"]["name"],
                "stance_prompt": COGNITIVE_STANCES["long_term_strategist"]["prompt"],
                "temperature": 0.6,
            },
        ],
    },
    {
        "id": "global_flagship",
        "name": "全球四大旗舰联席 (GPT + Claude + Gemini + DeepSeek)",
        "description": "四大主流模型各执不同认知透镜，兼顾第一性原理、红队质疑、终局战略与务实落地。",
        "seats": get_default_seats(),
    },
    {
        "id": "openrouter_allstar",
        "name": "OpenRouter 单钥全明星 (仅需 1 个 OpenRouter Key)",
        "description": "通过单一 OpenRouter 密钥同时驱动 OpenAI、Anthropic、Google 与 DeepSeek 四大异构模型。",
        "seats": [
            {
                "seat_id": "seat_1",
                "display_name": "GPT-4o (OR)",
                "provider": "openrouter",
                "model": "openai/gpt-4o",
                "stance_id": "first_principles",
                "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
                "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_2",
                "display_name": "Claude Sonnet 4 (OR)",
                "provider": "openrouter",
                "model": "anthropic/claude-sonnet-4",
                "stance_id": "devils_advocate",
                "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
                "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
                "temperature": 0.65,
            },
            {
                "seat_id": "seat_3",
                "display_name": "Gemini 2.5 Pro (OR)",
                "provider": "openrouter",
                "model": "google/gemini-2.5-pro",
                "stance_id": "long_term_strategist",
                "stance_name": COGNITIVE_STANCES["long_term_strategist"]["name"],
                "stance_prompt": COGNITIVE_STANCES["long_term_strategist"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_4",
                "display_name": "DeepSeek R1 (OR)",
                "provider": "openrouter",
                "model": "deepseek/deepseek-r1",
                "stance_id": "quant_risk",
                "stance_name": COGNITIVE_STANCES["quant_risk"]["name"],
                "stance_prompt": COGNITIVE_STANCES["quant_risk"]["prompt"],
                "temperature": 0.55,
            },
        ],
    },
    {
        "id": "cn_flagship",
        "name": "国产四大主力联席 (DeepSeek + 通义千问 + Kimi + 智谱 GLM)",
        "description": "国内主流大模型直连阵容，本土商业语境理解深刻、响应迅速。",
        "seats": [
            {
                "seat_id": "seat_1",
                "display_name": "DeepSeek-R1",
                "provider": "deepseek",
                "model": "deepseek-reasoner",
                "stance_id": "first_principles",
                "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
                "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_2",
                "display_name": "通义千问 Qwen-Max",
                "provider": "qwen",
                "model": "qwen-max",
                "stance_id": "pragmatic_operator",
                "stance_name": COGNITIVE_STANCES["pragmatic_operator"]["name"],
                "stance_prompt": COGNITIVE_STANCES["pragmatic_operator"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_3",
                "display_name": "Kimi K2",
                "provider": "moonshot",
                "model": "kimi-k2-0711-preview",
                "stance_id": "devils_advocate",
                "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
                "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
                "temperature": 0.65,
            },
            {
                "seat_id": "seat_4",
                "display_name": "智谱 GLM-4-Plus",
                "provider": "zhipu",
                "model": "glm-4-plus",
                "stance_id": "quant_risk",
                "stance_name": COGNITIVE_STANCES["quant_risk"]["name"],
                "stance_prompt": COGNITIVE_STANCES["quant_risk"]["prompt"],
                "temperature": 0.55,
            },
        ],
    },
    {
        "id": "siliconflow_hub",
        "name": "硅基流动单钥异构席位 (仅需 1 个 SiliconFlow Key)",
        "description": "国内单 Key 聚合方案：同时调度 DeepSeek-R1、DeepSeek-V3、Qwen-72B 与 GLM-4 展开辩论。",
        "seats": [
            {
                "seat_id": "seat_1",
                "display_name": "DeepSeek-R1 (SF)",
                "provider": "siliconflow",
                "model": "deepseek-ai/DeepSeek-R1",
                "stance_id": "first_principles",
                "stance_name": COGNITIVE_STANCES["first_principles"]["name"],
                "stance_prompt": COGNITIVE_STANCES["first_principles"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_2",
                "display_name": "Qwen2.5-72B (SF)",
                "provider": "siliconflow",
                "model": "Qwen/Qwen2.5-72B-Instruct",
                "stance_id": "devils_advocate",
                "stance_name": COGNITIVE_STANCES["devils_advocate"]["name"],
                "stance_prompt": COGNITIVE_STANCES["devils_advocate"]["prompt"],
                "temperature": 0.65,
            },
            {
                "seat_id": "seat_3",
                "display_name": "DeepSeek-V3 (SF)",
                "provider": "siliconflow",
                "model": "deepseek-ai/DeepSeek-V3",
                "stance_id": "pragmatic_operator",
                "stance_name": COGNITIVE_STANCES["pragmatic_operator"]["name"],
                "stance_prompt": COGNITIVE_STANCES["pragmatic_operator"]["prompt"],
                "temperature": 0.6,
            },
            {
                "seat_id": "seat_4",
                "display_name": "GLM-4 (SF)",
                "provider": "siliconflow",
                "model": "THUDM/glm-4-9b-chat",
                "stance_id": "quant_risk",
                "stance_name": COGNITIVE_STANCES["quant_risk"]["name"],
                "stance_prompt": COGNITIVE_STANCES["quant_risk"]["prompt"],
                "temperature": 0.55,
            },
        ],
    },
]
