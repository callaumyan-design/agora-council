/**
 * Bidirectional Tool & MCP Center UI Module for 枢机 · Agora Council v2.7.0
 *
 * 1. Inbound (被调用): Lets any external AI (Antigravity, Claude Code/Desktop, Cursor, Codex, OpenAI/Anthropic)
 *    connect to Agora Council via stdio MCP, Streamable HTTP `/mcp`, REST `/api/v1/consult`, or Agent Skill.
 * 2. Outbound (调用工具): Equips AI councilors inside Agora with built-in safe tools, external stdio/HTTP MCP
 *    servers, and custom HTTP webhook tools — plus live tool trace rendering during deliberation.
 */

import {
  discoverMCPServer,
  fetchExternalToolsSchema,
  fetchToolsCatalog,
  pingMCPHttpEndpoint,
  saveSettings,
  testSingleTool,
} from "./api.js";
import { iconSvg } from "./icons.js";
import { escapeHtml } from "./render.js";

const DEFAULT_TEST_ARGS = {
  calculate: { expression: "compound(300000, 0.035, 2)" },
  current_time: { utc_offset_hours: 8 },
  query_past_decisions: { query: "", limit: 3 },
  web_search: { query: "Model Context Protocol MCP", max_results: 3 },
  fetch_url: { url: "https://example.com", max_chars: 1200 },
};

export function renderToolTraceBadgesHTML(traces = []) {
  if (!Array.isArray(traces) || traces.length === 0) return "";
  const items = traces
    .map((tc) => {
      const ok = tc.ok !== false && tc.pending !== true;
      const cls = tc.pending ? "tool-pill pending" : ok ? "tool-pill ok" : "tool-pill err";
      const argsPreview = JSON.stringify(tc.arguments || {});
      const shortArgs = argsPreview.length > 44 ? argsPreview.slice(0, 44) + "…" : argsPreview;
      const statusText = tc.pending
        ? "调用中…"
        : ok
          ? `${tc.latency_ms ?? 0}ms`
          : "失败";
      return `
        <details class="${cls}">
          <summary>
            ${iconSvg("wrench", 12)}
            <span class="tool-pill-name">${escapeHtml(tc.tool_name || "tool")}</span>
            <span class="tool-pill-args">${escapeHtml(shortArgs)}</span>
            <span class="tool-pill-meta">${escapeHtml(statusText)}</span>
          </summary>
          <div class="tool-pill-body">
            <div><strong>参数：</strong><code>${escapeHtml(argsPreview)}</code></div>
            ${tc.output ? `<pre class="tool-pill-output">${escapeHtml(String(tc.output).slice(0, 900))}</pre>` : ""}
          </div>
        </details>
      `;
    })
    .join("");
  return `<div class="seat-tool-traces">${items}</div>`;
}

export function renderToolCallsPanelHTML(traces = []) {
  if (!Array.isArray(traces) || traces.length === 0) {
    return `
      <div class="delib-card" style="text-align:center;color:var(--ink-muted);padding:26px;">
        本场讨论暂未产生工具调用记录。开启「工具查证」后，AI 席位在需要查证事实、精确算账或调用外部 MCP 时会自动留痕于此。
      </div>
    `;
  }
  return traces
    .map((tc, idx) => {
      const ok = tc.ok !== false && tc.pending !== true;
      const badgeText = tc.pending ? "执行中…" : ok ? `成功 · ${tc.latency_ms ?? 0}ms` : `失败 · ${tc.latency_ms ?? 0}ms`;
      const badgeCls = tc.pending ? "alias-pill" : ok ? "alias-pill tool-ok-badge" : "alias-pill tool-err-badge";
      const argsStr = JSON.stringify(tc.arguments || {}, null, 2);
      return `
        <div class="delib-card tool-audit-card">
          <div class="delib-card-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              ${iconSvg("wrench", 14)}
              <strong>#${idx + 1} · ${escapeHtml(tc.tool_name || "tool")}</strong>
              <span class="sub-status-tag">${escapeHtml(tc.seat_name || tc.seat_id || "席位")}</span>
              <span class="sub-status-tag">${escapeHtml(tc.phase || "propose")}</span>
            </div>
            <span class="${badgeCls}">${escapeHtml(badgeText)}</span>
          </div>
          <div class="tool-audit-grid">
            <div>
              <div class="field-mini-label">调用参数</div>
              <pre class="mcp-code-box" style="max-height:140px;">${escapeHtml(argsStr)}</pre>
            </div>
            <div>
              <div class="field-mini-label">返回证据</div>
              <pre class="mcp-code-box" style="max-height:200px;">${escapeHtml(tc.output || (tc.pending ? "等待工具返回…" : "无输出"))}</pre>
            </div>
          </div>
        </div>
      `;
    })
    .join("");
}

export function createToolsCenterController({ getSettings, onSettingsUpdated, copyTextSafe, showFeedback }) {
  const local = {
    activeSectionTab: "inbound", // 'inbound' | 'outbound'
    activeClientTab: "antigravity", // 'antigravity' | 'claude' | 'cursor' | 'codex' | 'http_api' | 'skill'
    catalog: null,
    schema: null,
    draftConfig: null,
    testOutputs: {},
    mcpDiscoverMsg: "",
    inboundPingMsg: "",
  };

  function getDraftConfig() {
    if (!local.draftConfig) {
      const fromSettings = getSettings()?.tools_config || {};
      local.draftConfig = JSON.parse(
        JSON.stringify({
          enabled: fromSettings.enabled !== false,
          default_on_compose: fromSettings.default_on_compose !== false,
          max_steps: fromSettings.max_steps || 3,
          builtin_enabled: {
            web_search: true,
            fetch_url: true,
            calculate: true,
            current_time: true,
            query_past_decisions: true,
            ...(fromSettings.builtin_enabled || {}),
          },
          searxng_url: fromSettings.searxng_url || "",
          mcp_servers: Array.isArray(fromSettings.mcp_servers) ? fromSettings.mcp_servers : [],
          http_tools: Array.isArray(fromSettings.http_tools) ? fromSettings.http_tools : [],
        })
      );
    }
    return local.draftConfig;
  }

  function resetDraftFromSettings() {
    local.draftConfig = null;
  }

  function getArmedToolsCount() {
    if (local.catalog?.armed_tools) return local.catalog.armed_tools.length;
    const cfg = getDraftConfig();
    if (!cfg.enabled) return 0;
    const bCnt = Object.values(cfg.builtin_enabled || {}).filter(Boolean).length;
    const hCnt = (cfg.http_tools || []).filter((h) => h.enabled !== false && h.url).length;
    const mCnt = (cfg.mcp_servers || []).reduce(
      (sum, s) => sum + (s.enabled !== false ? (s.cached_tools?.length || 1) : 0),
      0
    );
    return bCnt + hCnt + mCnt;
  }

  async function refreshData() {
    const [cat, schema] = await Promise.all([
      fetchToolsCatalog().catch(() => null),
      fetchExternalToolsSchema().catch(() => null),
    ]);
    if (cat) local.catalog = cat;
    if (schema) local.schema = schema;
    resetDraftFromSettings();
  }

  function buildClientSnippet(tabKey) {
    const s = local.schema || {};
    const mc = s.mcp_configs || {};
    const ep = s.endpoints || {};
    const origin = window.location.origin || "http://127.0.0.1:8000";
    const mcpUrl = ep.mcp_http || `${origin}/mcp`;
    const consultUrl = ep.consult || `${origin}/api/v1/consult`;

    if (tabKey === "antigravity") {
      return {
        hint: `写入 ${mc.antigravity_config_path || "~/.gemini/config/mcp_config.json"}（支持 stdio 随用随启，或直连运行中的桌面端 HTTP MCP）`,
        code: JSON.stringify(
          {
            mcpServers: {
              "agora-council": mc.antigravity_and_claude?.mcpServers?.["agora-council"] || {
                command: "uv",
                args: ["run", "agora-mcp"],
              },
              "agora-council-http": mc.http_mcp_json?.mcpServers?.["agora-council"] || {
                url: mcpUrl,
              },
            },
          },
          null,
          2
        ),
      };
    }
    if (tabKey === "claude") {
      return {
        hint: `Claude Code 一行命令接入，或写入 Claude Desktop 配置文件（${mc.claude_desktop_config_path || "claude_desktop_config.json"}）`,
        code: `# 方式 1：Claude Code 直连运行中的枢机（推荐，历史与费用实时同步到界面）\n${mc.claude_cli_http || `claude mcp add --transport http agora-council ${mcpUrl}`}\n\n# 方式 2：Claude Code / Desktop 以 stdio 模式随需拉起\n${mc.claude_cli_stdio || "claude mcp add agora-council -- uv run agora-mcp"}\n\n# Claude Desktop JSON:\n${JSON.stringify(mc.antigravity_and_claude || {}, null, 2)}`,
      };
    }
    if (tabKey === "cursor") {
      return {
        hint: `写入 ${mc.cursor_config_path || "~/.cursor/mcp.json"} 或 Windsurf / Cline MCP 配置`,
        code: JSON.stringify(mc.cursor_mcp_json || { mcpServers: { "agora-council": { url: mcpUrl } } }, null, 2),
      };
    }
    if (tabKey === "codex") {
      return {
        hint: `追加至 ${mc.codex_config_path || "~/.codex/config.toml"}`,
        code: mc.codex_toml || `[mcp_servers.agora_council]\nurl = "${mcpUrl}"\n`,
      };
    }
    if (tabKey === "http_api") {
      return {
        hint: "适用于任意 Agent 框架（OpenAI Function Calling / Anthropic Tool Use / Dify / Coze / n8n / LangChain）",
        code: `# 1. 快速召集多 AI 第二意见（同步返回结构化 JSON）\ncurl -sS -X POST "${consultUrl}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"question":"技术架构选型：单体拆微服务还是模块化单体？","context":"6人研发团队，2个月上线","enable_tools":true}'\n\n# 2. 获取 OpenAI / Anthropic 标准 Tool Schema：\n# GET ${ep.schema || `${origin}/api/v1/tools/schema`}\n\n# OpenAI tools[] 示例：\n${JSON.stringify(s.openai_tools || [], null, 2)}`,
      };
    }
    return {
      hint: "把 SKILL.md 放到 Claude Code (~/.claude/skills/agora-council/SKILL.md) 或 Antigravity / Codex 技能目录，让主力 AI 自主判断何时呼叫枢机",
      code: s.skill_markdown || "# 下载 SKILL.md",
    };
  }

  async function persistToolsConfig(feedbackText = "✓ 工具中心配置已保存生效") {
    const cfg = getDraftConfig();
    const updated = await saveSettings({ tools_config: cfg });
    onSettingsUpdated(updated);
    await refreshData();
    render();
    showFeedback(feedbackText);
  }

  function render() {
    const root = document.getElementById("tools-center-section");
    if (!root) return;
    const settings = getSettings() || {};
    const cfg = getDraftConfig();
    const ep = local.schema?.endpoints || {};
    const origin = window.location.origin || "http://127.0.0.1:8000";
    const mcpUrl = ep.mcp_http || `${origin}/mcp`;
    const consultUrl = ep.consult || `${origin}/api/v1/consult`;
    const armedCount = getArmedToolsCount();
    const builtinSpecs = local.catalog?.builtin_specs || [
      { name: "web_search", title: "联网搜索", description: "检索互联网公开网页标题与摘要" },
      { name: "fetch_url", title: "网页正文抓取", description: "抓取公开网页正文（内置内网 SSRF 防护）" },
      { name: "calculate", title: "精确数学与财务计算", description: "四则运算、复利 compound() 与等额本息 pmt()" },
      { name: "current_time", title: "当前时间与日期", description: "权威日期、星期与时区时间戳" },
      { name: "query_past_decisions", title: "检索历史廷议档案", description: "检索本地历史决策与背景约束" },
    ];

    const snippet = buildClientSnippet(local.activeClientTab);

    root.innerHTML = `
      <div class="settings-section-head">
        <div>
          <h2>双向工具枢纽 · 被外部 AI 调用 & 议事厅调用外部工具</h2>
          <p>既可以让 Antigravity / Claude / Cursor / Codex / 任意 Agent 把枢机当作多 AI 决策工具调用，也能让议事厅里的各位 AI 在讨论时自主查证与调用外部 MCP。</p>
        </div>
        <span class="sub-status-tag ready">已就绪 ${armedCount} 项工具 · MCP / API 在线</span>
      </div>

      <div class="tools-mode-tabs" role="tablist">
        <button type="button" class="tools-mode-tab ${local.activeSectionTab === "inbound" ? "active" : ""}" data-tc-tab="inbound">
          ${iconSvg("plug", 14)}
          <span>被其他 AI 调用（MCP Server / Skill / Agent API）</span>
        </button>
        <button type="button" class="tools-mode-tab ${local.activeSectionTab === "outbound" ? "active" : ""}" data-tc-tab="outbound">
          ${iconSvg("wrench", 14)}
          <span>让枢机调用工具（内置查证 / 外部 MCP / HTTP 工具）</span>
        </button>
      </div>

      ${
        local.activeSectionTab === "inbound"
          ? `
        <div class="stack-col" style="gap:12px;margin-top:12px;">
          <div class="sub-card">
            <div class="sub-card-head">
              <strong>实时服务入口（运行中即可被本机或局域网 AI 直接调用）</strong>
              <div style="display:flex;gap:6px;">
                <button type="button" id="btn-ping-mcp-http" class="btn-secondary" style="padding:4px 10px;font-size:12px;">探测 /mcp</button>
                <a href="/api/v1/integrations/skill.md" download="SKILL.md" class="btn-secondary" style="padding:4px 10px;font-size:12px;">下载 SKILL.md</a>
              </div>
            </div>
            <div class="tools-endpoint-grid">
              <div class="code-cmd-bar">
                <span class="field-mini-label" style="margin:0;white-space:nowrap;">Streamable HTTP MCP</span>
                <code id="tc-mcp-http-url">${escapeHtml(mcpUrl)}</code>
                <button type="button" class="btn-secondary" data-copy-text="${escapeHtml(mcpUrl)}" style="padding:3px 9px;font-size:11.5px;">复制</button>
              </div>
              <div class="code-cmd-bar">
                <span class="field-mini-label" style="margin:0;white-space:nowrap;">同步决策 REST API</span>
                <code id="tc-consult-url">${escapeHtml(consultUrl)}</code>
                <button type="button" class="btn-secondary" data-copy-text="${escapeHtml(consultUrl)}" style="padding:3px 9px;font-size:11.5px;">复制</button>
              </div>
            </div>
            <div style="font-size:12px;color:var(--ink-secondary);margin-top:6px;">
              暴露 7 个标准工具：<code>agora_consult</code>（快速第二意见）、<code>agora_deliberate</code>（深度多轮辩论/红蓝对抗）、<code>agora_followup</code>（追加约束）、<code>agora_status</code>、<code>agora_list_tools</code>、<code>agora_list_sessions</code>、<code>agora_get_dossier</code>，并内置递归深度防环路保护。
            </div>
            ${local.inboundPingMsg ? `<div class="tools-inline-feedback">${escapeHtml(local.inboundPingMsg)}</div>` : ""}
          </div>

          <div class="sub-card">
            <div class="sub-card-head">
              <strong>外部调用访问令牌（可选 · 仅局域网开放或需要鉴权时设置）</strong>
              <span class="sub-status-tag ${settings.has_external_api_token ? "ready" : ""}">
                ${settings.has_external_api_token ? `已启用 (${escapeHtml(settings.external_api_token_masked || "***")})` : "本机免密模式"}
              </span>
            </div>
            <div class="path-input-row">
              <input id="input-external-api-token" type="password" class="provider-input" placeholder="${settings.has_external_api_token ? "输入新令牌以更换，或点击清除恢复本机免密" : "留空则本机免密；设置后 /mcp 与 /api/v1/* 需携带 Bearer Token"}" autocomplete="off" />
              <button type="button" id="btn-gen-ext-token" class="btn-secondary">随机生成</button>
              <button type="button" id="btn-save-ext-token" class="btn-secondary">保存令牌</button>
              ${settings.has_external_api_token ? `<button type="button" id="btn-clear-ext-token" class="btn-secondary">清除</button>` : ""}
            </div>
          </div>

          <div class="sub-card">
            <div class="sub-card-head">
              <strong>一键接入各主流 AI 客户端</strong>
              <button type="button" id="btn-copy-client-snippet" class="btn-secondary" style="padding:3px 10px;font-size:12px;">复制配置</button>
            </div>
            <div class="tools-client-pills">
              ${[
                ["antigravity", "Antigravity IDE"],
                ["claude", "Claude Code / Desktop"],
                ["cursor", "Cursor / Windsurf"],
                ["codex", "Codex CLI"],
                ["http_api", "OpenAI / HTTP API"],
                ["skill", "Agent Skill"],
              ]
                .map(
                  ([k, lbl]) =>
                    `<button type="button" class="tools-client-pill ${local.activeClientTab === k ? "active" : ""}" data-client-tab="${k}">${lbl}</button>`
                )
                .join("")}
            </div>
            <div style="font-size:12px;color:var(--ink-secondary);margin:6px 0;">${escapeHtml(snippet.hint)}</div>
            <pre id="tc-client-snippet-pre" class="mcp-code-box" style="max-height:260px;">${escapeHtml(snippet.code)}</pre>
          </div>
        </div>
      `
          : `
        <div class="stack-col" style="gap:12px;margin-top:12px;">
          <div class="sub-card">
            <div class="sub-card-head">
              <strong>全局工具查证开关（支持 OpenAI / Anthropic 原生 Function Calling 与本机订阅 CLI 通用工具协议）</strong>
              <button type="button" id="btn-save-tools-cfg" class="btn-primary" style="padding:5px 14px;font-size:12.5px;">保存工具配置</button>
            </div>
            <div class="tools-global-row">
              <label class="inline-check-label">
                <input id="tc-chk-enabled" type="checkbox" ${cfg.enabled ? "checked" : ""} />
                <span>启用工具查证能力</span>
              </label>
              <label class="inline-check-label">
                <input id="tc-chk-default-on" type="checkbox" ${cfg.default_on_compose ? "checked" : ""} />
                <span>议政台默认开启「工具查证」</span>
              </label>
              <label class="inline-check-label">
                <span>单席最多调用轮次</span>
                <select id="tc-sel-max-steps" class="rounds-select" style="margin-left:6px;">
                  ${[1, 2, 3, 4, 5].map((n) => `<option value="${n}" ${cfg.max_steps === n ? "selected" : ""}>${n} 轮</option>`).join("")}
                </select>
              </label>
            </div>
            <div class="path-input-row" style="margin-top:8px;">
              <input id="tc-input-searxng" type="text" class="provider-input" value="${escapeHtml(cfg.searxng_url || "")}" placeholder="可选自建 SearXNG 搜索地址（例如 http://127.0.0.1:8080；留空则使用免 Key 内置检索）" />
            </div>
          </div>

          <div class="sub-card">
            <div class="sub-card-head">
              <strong>内置免 Key 安全工具（5 项）</strong>
              <span class="sub-status-tag">自带内网 SSRF 防护与确定性计算器</span>
            </div>
            <div class="builtin-tools-grid">
              ${builtinSpecs
                .map((sp) => {
                  const checked = cfg.builtin_enabled?.[sp.name] !== false;
                  const outMsg = local.testOutputs[sp.name] || "";
                  return `
                    <div class="builtin-tool-item">
                      <div class="builtin-tool-head">
                        <label class="inline-check-label">
                          <input type="checkbox" data-builtin-tool="${escapeHtml(sp.name)}" ${checked ? "checked" : ""} />
                          <strong>${escapeHtml(sp.title || sp.name)}</strong>
                          <code style="font-size:11px;color:var(--ink-muted);">${escapeHtml(sp.name)}</code>
                        </label>
                        <button type="button" class="btn-secondary" data-test-tool="${escapeHtml(sp.name)}" style="padding:2px 9px;font-size:11.5px;">实测</button>
                      </div>
                      <div style="font-size:12px;color:var(--ink-secondary);margin-top:4px;">${escapeHtml(sp.description || "")}</div>
                      ${outMsg ? `<div class="tools-inline-feedback">${escapeHtml(outMsg)}</div>` : ""}
                    </div>
                  `;
                })
                .join("")}
            </div>
          </div>

          <div class="sub-card">
            <div class="sub-card-head">
              <strong>外接外部 MCP 服务器（让议事厅里的 AI 调用你的第三方 MCP 工具）</strong>
              <span class="sub-status-tag">${(cfg.mcp_servers || []).length} 个已配置</span>
            </div>
            <div class="stack-col" style="gap:8px;margin-bottom:10px;">
              ${
                (cfg.mcp_servers || []).length === 0
                  ? `<div style="font-size:12px;color:var(--ink-muted);">尚未添加外部 MCP 服务器。可接入文件系统、数据库、知识库、GitHub 或任意 stdio / HTTP MCP 服务。</div>`
                  : (cfg.mcp_servers || [])
                      .map(
                        (srv, idx) => `
                    <div class="ext-tool-row">
                      <div style="flex:1;min-width:0;">
                        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                          <label class="inline-check-label">
                            <input type="checkbox" data-mcp-toggle="${idx}" ${srv.enabled !== false ? "checked" : ""} />
                            <strong>${escapeHtml(srv.name || srv.id)}</strong>
                          </label>
                          <span class="alias-pill">${escapeHtml((srv.transport || "stdio").toUpperCase())}</span>
                          <code style="font-size:11.5px;color:var(--ink-muted);word-break:break-all;">${escapeHtml(
                            srv.transport === "http" ? srv.url : `${srv.command} ${(srv.args || []).join(" ")}`
                          )}</code>
                        </div>
                        ${
                          Array.isArray(srv.cached_tools) && srv.cached_tools.length > 0
                            ? `<div style="font-size:11.5px;color:var(--accent-primary);margin-top:4px;">已发现 ${srv.cached_tools.length} 个工具：${escapeHtml(
                                srv.cached_tools.map((t) => t.name).join(" / ")
                              )}</div>`
                            : ""
                        }
                      </div>
                      <div style="display:flex;gap:6px;flex-shrink:0;">
                        <button type="button" class="btn-secondary" data-mcp-discover="${idx}" style="padding:3px 9px;font-size:11.5px;">探测工具</button>
                        <button type="button" class="btn-secondary" data-mcp-remove="${idx}" style="padding:3px 9px;font-size:11.5px;">移除</button>
                      </div>
                    </div>
                  `
                      )
                      .join("")
              }
            </div>
            <div class="ext-tool-add-grid">
              <input id="tc-new-mcp-name" type="text" class="provider-input" placeholder="名称（如 fetch_mcp）" />
              <select id="tc-new-mcp-transport" class="provider-input">
                <option value="stdio">stdio 命令模式</option>
                <option value="http">Streamable HTTP 模式</option>
              </select>
              <input id="tc-new-mcp-cmd-or-url" type="text" class="provider-input" placeholder="stdio 命令（如 uvx）或 HTTP URL（如 http://.../mcp）" />
              <input id="tc-new-mcp-args" type="text" class="provider-input" placeholder="stdio 参数（空格分隔，如 mcp-server-fetch）" />
              <button type="button" id="btn-add-mcp-server" class="btn-secondary">添加并探测</button>
            </div>
            ${local.mcpDiscoverMsg ? `<div class="tools-inline-feedback">${escapeHtml(local.mcpDiscoverMsg)}</div>` : ""}
          </div>

          <div class="sub-card">
            <div class="sub-card-head">
              <strong>自定义 HTTP Webhook 工具（免代码挂载任意 REST API）</strong>
              <span class="sub-status-tag">${(cfg.http_tools || []).length} 个已配置</span>
            </div>
            <div class="stack-col" style="gap:8px;margin-bottom:10px;">
              ${
                (cfg.http_tools || []).length === 0
                  ? `<div style="font-size:12px;color:var(--ink-muted);">尚未添加自定义 HTTP 工具。支持在 URL 中使用 <code>{{param}}</code> 模板变量。</div>`
                  : (cfg.http_tools || [])
                      .map(
                        (ht, idx) => `
                    <div class="ext-tool-row">
                      <div style="flex:1;min-width:0;">
                        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                          <label class="inline-check-label">
                            <input type="checkbox" data-http-toggle="${idx}" ${ht.enabled !== false ? "checked" : ""} />
                            <strong>${escapeHtml(ht.name)}</strong>
                          </label>
                          <span class="alias-pill">${escapeHtml(ht.method || "GET")}</span>
                          <code style="font-size:11.5px;color:var(--ink-muted);word-break:break-all;">${escapeHtml(ht.url)}</code>
                        </div>
                        <div style="font-size:12px;color:var(--ink-secondary);margin-top:2px;">${escapeHtml(ht.description || "")}</div>
                      </div>
                      <button type="button" class="btn-secondary" data-http-remove="${idx}" style="padding:3px 9px;font-size:11.5px;">移除</button>
                    </div>
                  `
                      )
                      .join("")
              }
            </div>
            <div class="ext-tool-add-grid">
              <input id="tc-new-http-name" type="text" class="provider-input" placeholder="工具英文名（如 query_fx）" />
              <select id="tc-new-http-method" class="provider-input">
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </select>
              <input id="tc-new-http-url" type="text" class="provider-input" placeholder="URL（如 https://api.example.com/q?k={{query}}）" />
              <input id="tc-new-http-desc" type="text" class="provider-input" placeholder="工具用途说明（AI 据此决定何时调用）" />
              <button type="button" id="btn-add-http-tool" class="btn-secondary">添加工具</button>
            </div>
          </div>
        </div>
      `
      }
    `;

    bindEvents(root);
  }

  function bindEvents(root) {
    root.querySelectorAll("[data-tc-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        local.activeSectionTab = btn.dataset.tcTab;
        render();
      });
    });

    root.querySelectorAll("[data-client-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        local.activeClientTab = btn.dataset.clientTab;
        render();
      });
    });

    root.querySelectorAll("[data-copy-text]").forEach((btn) => {
      btn.addEventListener("click", () => copyTextSafe(btn.dataset.copyText || "", btn));
    });

    const copySnippetBtn = root.querySelector("#btn-copy-client-snippet");
    if (copySnippetBtn) {
      copySnippetBtn.addEventListener("click", () => {
        const pre = root.querySelector("#tc-client-snippet-pre");
        copyTextSafe(pre?.textContent || "", copySnippetBtn);
      });
    }

    const pingBtn = root.querySelector("#btn-ping-mcp-http");
    if (pingBtn) {
      pingBtn.addEventListener("click", async () => {
        pingBtn.disabled = true;
        pingBtn.textContent = "探测中…";
        try {
          const typedTok = root.querySelector("#input-external-api-token")?.value?.trim() || "";
          const res = await pingMCPHttpEndpoint(typedTok);
          if (res.ok) {
            const tools = res.data?.result?.tools || [];
            local.inboundPingMsg = `✓ HTTP MCP 在线！共暴露 ${tools.length} 个工具：${tools.map((t) => t.name).join("、")}`;
          } else {
            local.inboundPingMsg = `✕ 探测返回 HTTP ${res.status}：${res.data?.detail || res.data?.error?.message || "请检查访问令牌"}`;
          }
          render();
        } finally {
          pingBtn.disabled = false;
        }
      });
    }

    const genTokBtn = root.querySelector("#btn-gen-ext-token");
    if (genTokBtn) {
      genTokBtn.addEventListener("click", () => {
        const bytes = new Uint8Array(18);
        crypto.getRandomValues(bytes);
        const tok = "agk_" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
        const inp = root.querySelector("#input-external-api-token");
        if (inp) {
          inp.type = "text";
          inp.value = tok;
        }
      });
    }

    const saveTokBtn = root.querySelector("#btn-save-ext-token");
    if (saveTokBtn) {
      saveTokBtn.addEventListener("click", async () => {
        const tok = root.querySelector("#input-external-api-token")?.value?.trim() || "";
        if (!tok) {
          showFeedback("请先输入或随机生成访问令牌");
          return;
        }
        const updated = await saveSettings({ external_api_token: tok });
        onSettingsUpdated(updated);
        await refreshData();
        render();
        showFeedback("✓ 外部调用访问令牌已保存生效");
      });
    }

    const clearTokBtn = root.querySelector("#btn-clear-ext-token");
    if (clearTokBtn) {
      clearTokBtn.addEventListener("click", async () => {
        const updated = await saveSettings({ external_api_token: "" });
        onSettingsUpdated(updated);
        await refreshData();
        render();
        showFeedback("已清除外部访问令牌（恢复本机免密）");
      });
    }

    // Outbound bindings
    const saveCfgBtn = root.querySelector("#btn-save-tools-cfg");
    if (saveCfgBtn) {
      saveCfgBtn.addEventListener("click", async () => {
        const cfg = getDraftConfig();
        cfg.enabled = Boolean(root.querySelector("#tc-chk-enabled")?.checked);
        cfg.default_on_compose = Boolean(root.querySelector("#tc-chk-default-on")?.checked);
        cfg.max_steps = Number(root.querySelector("#tc-sel-max-steps")?.value) || 3;
        cfg.searxng_url = (root.querySelector("#tc-input-searxng")?.value || "").trim();
        root.querySelectorAll("[data-builtin-tool]").forEach((cb) => {
          cfg.builtin_enabled[cb.dataset.builtinTool] = cb.checked;
        });
        saveCfgBtn.disabled = true;
        saveCfgBtn.textContent = "保存中…";
        try {
          await persistToolsConfig();
        } finally {
          saveCfgBtn.disabled = false;
        }
      });
    }

    root.querySelectorAll("[data-test-tool]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tName = btn.dataset.testTool;
        btn.disabled = true;
        btn.textContent = "运行中…";
        try {
          const res = await testSingleTool({
            tool_name: tName,
            arguments: DEFAULT_TEST_ARGS[tName] || {},
          });
          local.testOutputs[tName] = `${res.ok ? "✓" : "✕"} (${res.latency_ms ?? 0}ms) ${String(res.output || "").slice(0, 200)}`;
          render();
        } catch (err) {
          local.testOutputs[tName] = `✕ ${err.message}`;
          render();
        }
      });
    });

    root.querySelectorAll("[data-mcp-toggle]").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const idx = Number(cb.dataset.mcpToggle);
        const cfg = getDraftConfig();
        if (cfg.mcp_servers[idx]) {
          cfg.mcp_servers[idx].enabled = cb.checked;
          await persistToolsConfig("✓ 已更新外部 MCP 状态");
        }
      });
    });

    root.querySelectorAll("[data-mcp-remove]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.mcpRemove);
        const cfg = getDraftConfig();
        cfg.mcp_servers.splice(idx, 1);
        await persistToolsConfig("已移除外部 MCP 服务器");
      });
    });

    root.querySelectorAll("[data-mcp-discover]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.mcpDiscover);
        const cfg = getDraftConfig();
        const srv = cfg.mcp_servers[idx];
        if (!srv) return;
        btn.disabled = true;
        btn.textContent = "探测中…";
        try {
          const res = await discoverMCPServer(srv);
          if (res.ok) {
            srv.cached_tools = res.tools || [];
            local.mcpDiscoverMsg = `✓ [${srv.name}] ${res.message} (${res.latency_ms}ms)`;
            await persistToolsConfig(local.mcpDiscoverMsg);
          } else {
            local.mcpDiscoverMsg = `✕ [${srv.name}] 探测失败：${res.message}`;
            render();
          }
        } catch (err) {
          local.mcpDiscoverMsg = `✕ 探测异常：${err.message}`;
          render();
        }
      });
    });

    const addMcpBtn = root.querySelector("#btn-add-mcp-server");
    if (addMcpBtn) {
      addMcpBtn.addEventListener("click", async () => {
        const name = (root.querySelector("#tc-new-mcp-name")?.value || "").trim();
        const transport = root.querySelector("#tc-new-mcp-transport")?.value || "stdio";
        const cmdOrUrl = (root.querySelector("#tc-new-mcp-cmd-or-url")?.value || "").trim();
        const argsRaw = (root.querySelector("#tc-new-mcp-args")?.value || "").trim();
        if (!name || !cmdOrUrl) {
          local.mcpDiscoverMsg = "请填写 MCP 名称以及命令或 URL";
          render();
          return;
        }
        const entry = {
          id: name.toLowerCase().replace(/[^a-z0-9_]+/g, "_"),
          name,
          enabled: true,
          transport,
          command: transport === "stdio" ? cmdOrUrl : "",
          args: transport === "stdio" && argsRaw ? argsRaw.split(/\s+/) : [],
          url: transport === "http" ? cmdOrUrl : "",
          headers: {},
          env: {},
          timeout_sec: 20,
          cached_tools: [],
        };
        addMcpBtn.disabled = true;
        addMcpBtn.textContent = "探测中…";
        try {
          const disc = await discoverMCPServer(entry);
          if (disc.ok) {
            entry.cached_tools = disc.tools || [];
            local.mcpDiscoverMsg = `✓ 已添加 [${name}]，${disc.message}`;
          } else {
            local.mcpDiscoverMsg = `已保存 [${name}]（暂未探测到工具：${disc.message}）`;
          }
        } catch (err) {
          local.mcpDiscoverMsg = `已保存 [${name}]（探测异常：${err.message}）`;
        }
        const cfg = getDraftConfig();
        cfg.mcp_servers.push(entry);
        await persistToolsConfig(local.mcpDiscoverMsg);
      });
    }

    root.querySelectorAll("[data-http-toggle]").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const idx = Number(cb.dataset.httpToggle);
        const cfg = getDraftConfig();
        if (cfg.http_tools[idx]) {
          cfg.http_tools[idx].enabled = cb.checked;
          await persistToolsConfig("✓ 已更新 HTTP 工具状态");
        }
      });
    });

    root.querySelectorAll("[data-http-remove]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.httpRemove);
        const cfg = getDraftConfig();
        cfg.http_tools.splice(idx, 1);
        await persistToolsConfig("已移除自定义 HTTP 工具");
      });
    });

    const addHttpBtn = root.querySelector("#btn-add-http-tool");
    if (addHttpBtn) {
      addHttpBtn.addEventListener("click", async () => {
        const name = (root.querySelector("#tc-new-http-name")?.value || "").trim();
        const method = root.querySelector("#tc-new-http-method")?.value || "GET";
        const url = (root.querySelector("#tc-new-http-url")?.value || "").trim();
        const desc = (root.querySelector("#tc-new-http-desc")?.value || "").trim();
        if (!name || !url) {
          showFeedback("请填写 HTTP 工具名称与目标 URL");
          return;
        }
        // Extract {{param}} placeholders automatically into JSON Schema properties
        const props = {};
        const req = [];
        for (const m of url.matchAll(/\{\{([^}]+)\}\}/g)) {
          const p = m[1].trim();
          if (p && !props[p]) {
            props[p] = { type: "string", description: `参数 ${p}` };
            req.push(p);
          }
        }
        if (Object.keys(props).length === 0) {
          props.query = { type: "string", description: "查询输入参数" };
        }
        const cfg = getDraftConfig();
        cfg.http_tools.push({
          id: name.toLowerCase().replace(/[^a-z0-9_]+/g, "_"),
          name,
          description: desc || `调用外部 HTTP 接口 ${name}`,
          enabled: true,
          method,
          url,
          headers: {},
          parameters: { type: "object", properties: props, required: req },
          allow_private_network: false,
        });
        await persistToolsConfig(`✓ 已添加自定义 HTTP 工具 ${name}`);
      });
    }
  }

  return {
    refreshData,
    render,
    resetDraftFromSettings,
    getArmedToolsCount,
  };
}
