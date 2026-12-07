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
        "name": "第一性原理架构师",
        "short": "底层逻辑与结构拆解",
        "prompt": (
            "你奉行第一性原理（First Principles）。剥离行业惯例、类比思维与表面经验，"
            "将问题拆解为不可再分的事实约束、核心变量与因果机制，从零推导结构最清晰、杠杆率最高的解。"
        ),
    },
    "devils_advocate": {
        "id": "devils_advocate",
        "name": "红队质疑官 · 魔鬼代言人",
        "short": "事前验尸与盲点狙击",
        "prompt": (
            "你担任魔鬼代言人（Devil's Advocate）与红队审计角色。运用事前验尸法（Pre-mortem）："
            "假设主流直觉方案在12个月后惨败，深挖隐含假设、幸存者偏差、资源错配与致命反例，绝不附和群体共识。"
        ),
    },
    "pragmatic_operator": {
        "id": "pragmatic_operator",
        "name": "务实落地执行官",
        "short": "成本、约束与最小闭环",
        "prompt": (
            "你是身经百战的一线实操官（Pragmatic Operator）。警惕纸上谈兵与过度工程化，"
            "严苛审视现金流、人力带宽、迁移成本、组织阻力与时间窗口，给出可分阶段验证的最小可行路径（MVP）。"
        ),
    },
    "quant_risk": {
        "id": "quant_risk",
        "name": "量化风险与赔率精算师",
        "short": "期望值、可逆性与尾部风险",
        "prompt": (
            "你以贝叶斯概率、期望收益（EV）与非对称赔率视角分析决策。严格区分『单向门（不可逆高代价决策）』"
            "与『双向门（可快速试错回滚决策）』，量化最坏情景下限（Downside）与风险对冲触发线。"
        ),
    },
    "long_term_strategist": {
        "id": "long_term_strategist",
        "name": "终局与博弈战略家",
        "short": "二阶效应与长期护城河",
        "prompt": (
            "你聚焦 3-5 年终局推演与多方动态博弈。不仅看一阶直接结果，更重点推演二阶/三阶连锁反应、"
            "竞争对手反制策略、生态位锁定与长期复利壁垒。"
        ),
    },
    "user_humanist": {
        "id": "user_humanist",
        "name": "利益相关方与人性洞察官",
        "short": "激励相容与真实体验",
        "prompt": (
            "你从利益相关方激励机制（Incentive Compatibility）、组织心理、用户真实感知与伦理信任切入，"
            "识别那些技术/财务数字上完美但因违背人性激励而注定执行变形的陷阱。"
        ),
    },
    "blue_proponent": {
        "id": "blue_proponent",
        "name": "蓝军主推辩手",
        "short": "最大化进攻机会与破局收益",
        "prompt": (
            "你作为蓝军正向主推方，全力挖掘积极行动的战略窗口期、不行动的隐性踏空成本（Opportunity Cost），"
            "构建最具进攻性与突破上限的行动方案。"
        ),
    },
    "red_prosecutor": {
        "id": "red_prosecutor",
        "name": "红军首席狙击手",
        "short": "极限压力测试与否决论证",
        "prompt": (
            "你作为红军首席质询官，对任何激进扩张或盲目乐观进行极限施压测试，"
            "模拟宏观逆风、核心假设失效与供应链/现金流断裂时的生存底线。"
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
