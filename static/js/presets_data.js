/**
 * Curated high-stakes decision scenarios for one-click exploration.
 */

export const SAMPLE_SCENARIOS = [
  {
    id: "saas_gtm",
    domain: "商业战略 · 路径抉择",
    mode: "deep_debate",
    rounds: 2,
    question: "初创团队做企业级 AI 产品，应优先切入高客单价私有化部署大客户，还是坚持公有云标准化 PLG 订阅？",
    context: "核心研发与产品团队共 9 人，账面现金流可支撑 14 个月；已有 2 家传统大型国企表达百万级私有化定制意向，同时公有云海外内测周自然增长约 12%。",
  },
  {
    id: "db_arch",
    domain: "技术架构 · 核心演进",
    mode: "deep_debate",
    rounds: 2,
    question: "日订单峰值突破 1500 万的核心清结算系统，应继续沿用 PostgreSQL 分库分表中间件演进，还是整体迁移至分布式 NewSQL 数据库（如 TiDB）？",
    context: "DBA 与基础设施团队仅 4 人，业务要求全年可用性 ≥ 99.99%，未来 18 个月存在跨区域多活与实时对账查询强需求。",
  },
  {
    id: "career_fork",
    domain: "个人重大抉择 · 风险赔率",
    mode: "fast_council",
    rounds: 1,
    question: "手握头部科技大厂核心大模型部门资深技术专家 Offer 与早期 AI 应用创业公司联合创始人（12% 期权）Offer，未来三年周期下该如何抉择？",
    context: "有房贷等固定家庭支出，个人储蓄可覆盖 18 个月家庭开支；创业公司已完成一线基金 500 万美元天使轮融资，创始人背景互补。",
  },
  {
    id: "model_bet",
    domain: "资本预算 · 红蓝军极限压测",
    mode: "red_blue",
    rounds: 2,
    question: "是否应该抽调公司 40% 的年度研发预算与算力储备，自研训练垂直行业专属微调底座模型，还是完全基于主流商业闭源/开源 API 构建应用层护城河？",
    context: "所处医疗/法律合规场景对数据隐私和低幻觉率要求极严，但通用基础模型每季度迭代极快，自研模型存在刚训完即落后的风险。",
  },
];
