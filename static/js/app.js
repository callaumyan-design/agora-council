/**
 * Main interactive controller for 枢机 · Agora Council v2.2.0
 * Features: Streamlined AI chip picker, automatic role assignment, dedicated Settings page with native file picker.
 */

import {
  fetchCatalog,
  fetchSessionById,
  fetchSessions,
  fetchSettings,
  fetchSubscriptionStatus,
  pickLocalFile,
  removeSession,
  saveSettings,
  streamSSEPost,
  submitManualRelay,
  testProvider,
  testSubscriptionCli,
} from "./api.js";
import { SAMPLE_SCENARIOS } from "./presets_data.js";
import {
  escapeHtml,
  renderBordaLeaderboard,
  renderConvergenceSVG,
  renderMarkdown,
} from "./render.js";

const state = {
  catalog: { providers: {}, stances: {}, templates: [] },
  settings: null,
  subStatus: null,
  health: {},
  activeSeats: [],
  autoAssignRoles: true,
  selectedMode: "deep_debate",
  selectedRounds: 2,
  sessionsList: [],
  currentSessionId: null,
  currentView: "compose", // 'compose' | 'deliberation' | 'settings'
  isRunning: false,
  abortController: null,
  timerHandle: null,
  startTimeMs: 0,
  liveProposalStreams: {},
  liveRebuttalStreams: {},
  liveSynthesisRaw: "",
  convergenceCurve: [],
  latestScoreboard: null,
};

const PHASE_LABELS = {
  propose: "独立立论",
  critique: "匿名质询",
  rebuttal: "多轮交锋",
  vote: "博达表决",
  synthesize: "最优裁决",
};

const MODE_NAMES = {
  deep_debate: "深度思辨",
  fast_council: "快速合议",
  red_blue: "红蓝对抗",
};

const SUB_PROVIDER_IDS = new Set(["chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay"]);
const PRIMARY_API_IDS = ["openrouter", "openai", "anthropic", "gemini", "deepseek"];
const SECONDARY_API_IDS = ["siliconflow", "qwen", "moonshot", "zhipu", "xai"];

// Quick-toggle curated AI chips shown directly on the Compose screen
const QUICK_AI_CANDIDATES = [
  { key: "chatgpt_sub", display_name: "ChatGPT 订阅", provider: "chatgpt_sub", model: "default", tag: "本机" },
  { key: "claude_sub", display_name: "Claude 订阅", provider: "claude_sub", model: "default", tag: "本机" },
  { key: "antigravity_sub", display_name: "Antigravity 订阅", provider: "antigravity_sub", model: "default", tag: "本机" },
  { key: "openai", display_name: "GPT-4o", provider: "openai", model: "gpt-4o", tag: "API" },
  { key: "anthropic", display_name: "Claude Sonnet 4", provider: "anthropic", model: "claude-sonnet-4-20250514", tag: "API" },
  { key: "gemini", display_name: "Gemini 2.5 Pro", provider: "gemini", model: "gemini-2.5-pro", tag: "API" },
  { key: "deepseek", display_name: "DeepSeek-R1", provider: "deepseek", model: "deepseek-reasoner", tag: "API" },
  { key: "qwen", display_name: "通义千问 Max", provider: "qwen", model: "qwen-max", tag: "API" },
  { key: "moonshot", display_name: "Kimi K2", provider: "moonshot", model: "kimi-k2-0711-preview", tag: "API" },
  { key: "zhipu", display_name: "智谱 GLM-4", provider: "zhipu", model: "glm-4-plus", tag: "API" },
  { key: "ollama", display_name: "本地 Ollama", provider: "ollama", model: "qwen2.5:32b", tag: "本地" },
  { key: "manual_relay", display_name: "网页粘贴接力", provider: "manual_relay", model: "网页窗口", tag: "免CLI" },
];

const el = (id) => document.getElementById(id);

async function copyTextSafe(text, btnNode, doneLabel = "已复制 ✓") {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  if (btnNode) {
    const prev = btnNode.textContent;
    btnNode.textContent = doneLabel;
    setTimeout(() => {
      btnNode.textContent = prev;
    }, 1500);
  }
}

async function init() {
  initTheme();
  bindStaticEvents();
  renderSampleScenarios();

  try {
    const [catalog, settings, sessData, subStatus, healthRes] = await Promise.all([
      fetchCatalog(),
      fetchSettings(),
      fetchSessions(),
      fetchSubscriptionStatus(),
      fetch("/api/health").then((r) => r.json()).catch(() => ({})),
    ]);
    state.catalog = catalog;
    state.settings = settings;
    state.subStatus = subStatus;
    state.health = healthRes || {};
    state.sessionsList = sessData.sessions || [];

    if (state.health.version && el("app-version-tag")) {
      el("app-version-tag").textContent = `v${state.health.version}`;
    }

    // Show download card in settings ONLY when running in non-standalone web server mode
    const isDesktopOrStandalone = Boolean(state.health.desktop_app || state.health.standalone_exe);
    if (el("web-downloads-card")) {
      el("web-downloads-card").hidden = isDesktopOrStandalone;
    }

    initDefaultActiveSeats();
    populateCustomAIProviderSelect();
    updateEngineStatusPill();
    renderAIPicker();
    renderSessionList();

    if (window.location.hash === "#/settings") {
      openSettingsPage();
    }
  } catch (err) {
    el("engine-status-text").textContent = `初始化异常: ${err.message}`;
  }
}

function isProviderReady(providerId) {
  if (providerId === "manual_relay") return true;
  if (SUB_PROVIDER_IDS.has(providerId)) {
    const info = state.subStatus?.subscriptions?.[providerId];
    return Boolean(info?.installed || info?.bridged);
  }
  if (providerId === "ollama") return Boolean(state.settings?.ollama_enabled);
  if (providerId === "custom") return Boolean(state.settings?.custom_base_url);
  return Boolean(state.settings?.providers?.[providerId]?.configured);
}

function initDefaultActiveSeats() {
  const saved = state.settings?.default_seats;
  if (Array.isArray(saved) && saved.length >= 2) {
    // Deduplicate identical provider+model seats from legacy 4-seat defaults if needed
    state.activeSeats = structuredClone(saved);
  } else {
    state.activeSeats = [
      { seat_id: "seat_1", display_name: "ChatGPT 订阅", provider: "chatgpt_sub", model: "default", stance_id: "auto", stance_name: "自动分配", stance_prompt: "", temperature: 0.6 },
      { seat_id: "seat_2", display_name: "Claude 订阅", provider: "claude_sub", model: "default", stance_id: "auto", stance_name: "自动分配", stance_prompt: "", temperature: 0.65 },
      { seat_id: "seat_3", display_name: "Antigravity 订阅", provider: "antigravity_sub", model: "default", stance_id: "auto", stance_name: "自动分配", stance_prompt: "", temperature: 0.6 },
    ];
  }
  normalizeSeatIds();
}

function normalizeSeatIds() {
  state.activeSeats.forEach((s, idx) => {
    s.seat_id = `seat_${idx + 1}`;
  });
}

/* ==========================================================================
   Theme & View Navigation
   ========================================================================== */

function initTheme() {
  const saved = localStorage.getItem("agora_theme") || "light";
  applyTheme(saved);
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("agora_theme", theme);
  const lbl = el("theme-toggle-label");
  if (lbl) lbl.textContent = theme === "dark" ? "亮色" : "暗色";
}

function switchView(viewName) {
  state.currentView = viewName;
  el("compose-view").hidden = viewName !== "compose";
  el("deliberation-view").hidden = viewName !== "deliberation";
  el("settings-view").hidden = viewName !== "settings";
  el("btn-back-compose").hidden = viewName !== "settings";
  el("btn-open-settings").classList.toggle("active", viewName === "settings");
  if (viewName !== "deliberation") {
    el("topbar-export-actions").hidden = true;
  }
  el("archive-rail").classList.remove("open");

  if (viewName === "settings") {
    if (window.location.hash !== "#/settings") {
      history.replaceState(null, "", "#/settings");
    }
  } else if (window.location.hash === "#/settings") {
    history.replaceState(null, "", "#");
  }
}

async function openSettingsPage() {
  switchView("settings");
  try {
    state.subStatus = await fetchSubscriptionStatus();
  } catch {
    // Keep cached subStatus
  }
  renderSettingsPage();
}

function bindStaticEvents() {
  el("btn-theme-toggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(cur === "dark" ? "light" : "dark");
  });

  el("btn-mobile-rail").addEventListener("click", () => {
    el("archive-rail").classList.toggle("open");
  });

  el("btn-new-session").addEventListener("click", () => {
    if (state.isRunning && state.abortController) {
      state.abortController.abort();
    }
    state.currentSessionId = null;
    switchView("compose");
    renderSessionList();
  });

  el("btn-open-settings").addEventListener("click", () => openSettingsPage());
  el("btn-engine-pill").addEventListener("click", () => openSettingsPage());
  el("btn-goto-settings-inline").addEventListener("click", () => openSettingsPage());
  el("btn-back-compose").addEventListener("click", () => switchView("compose"));

  // Collapsible context drawer
  el("btn-toggle-context").addEventListener("click", () => {
    const drawer = el("context-drawer");
    drawer.hidden = !drawer.hidden;
    el("btn-toggle-context").textContent = drawer.hidden
      ? "＋ 补充背景、预算或约束条件（可选）"
      : "－ 收起背景与约束条件";
    if (!drawer.hidden) el("input-context").focus();
  });

  // Role assignment mode toggle (Auto vs Manual)
  el("btn-role-auto").addEventListener("click", () => {
    state.autoAssignRoles = true;
    renderAIPicker();
  });
  el("btn-role-manual").addEventListener("click", () => {
    state.autoAssignRoles = false;
    renderAIPicker();
  });

  // Inline custom AI bar
  el("btn-toggle-custom-ai").addEventListener("click", () => {
    const bar = el("custom-ai-bar");
    bar.hidden = !bar.hidden;
  });

  el("custom-ai-provider").addEventListener("change", () => {
    const pid = el("custom-ai-provider").value;
    const rec = state.catalog.providers?.[pid]?.recommended_models?.[0] || "default";
    el("custom-ai-model").value = rec;
  });

  el("btn-add-custom-ai").addEventListener("click", () => {
    if (state.activeSeats.length >= 6) {
      el("auto-role-hint").textContent = "最多同时选择 6 位 AI 参会。";
      return;
    }
    const provider = el("custom-ai-provider").value;
    const model = el("custom-ai-model").value.trim() || "default";
    const provName = (state.catalog.providers?.[provider]?.name || provider).split(" (")[0];
    const displayName = el("custom-ai-name").value.trim() || `${provName} · ${model}`;
    state.activeSeats.push({
      seat_id: `seat_${state.activeSeats.length + 1}`,
      display_name: displayName,
      provider,
      model,
      stance_id: "auto",
      stance_name: "自动分配",
      stance_prompt: "",
      temperature: 0.6,
    });
    normalizeSeatIds();
    el("custom-ai-name").value = "";
    el("custom-ai-bar").hidden = true;
    renderAIPicker();
    updateEngineStatusPill();
  });

  // Protocol mode pills
  document.querySelectorAll(".protocol-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".protocol-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.selectedMode = btn.dataset.mode;
      el("rounds-wrapper").style.display =
        state.selectedMode === "fast_council" ? "none" : "inline-flex";
    });
  });

  el("select-rounds").addEventListener("change", (e) => {
    state.selectedRounds = Number(e.target.value) || 2;
  });

  // Deliberation phase inspector tabs
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchInspectorTab(btn.dataset.tab));
  });

  // Start deliberation submit
  el("deliberation-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.isRunning) return;
    const question = el("input-question").value.trim();
    const context = el("input-context").value.trim();
    if (question.length < 2) return;
    if (state.activeSeats.length < 2) {
      el("auto-role-hint").textContent = "请至少选择 2 位 AI 参会。";
      return;
    }

    normalizeSeatIds();
    const seatsPayload = state.activeSeats.map((s) => ({
      ...s,
      stance_id: state.autoAssignRoles ? "auto" : (s.stance_id || "auto"),
    }));

    await launchDeliberation({
      question,
      context,
      mode: state.selectedMode,
      rebuttal_rounds: state.selectedRounds,
      auto_assign_roles: state.autoAssignRoles,
      seats: seatsPayload,
    });
  });

  // Follow-up constraint injection
  el("followup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.isRunning || !state.currentSessionId) return;
    const constraint = el("input-followup").value.trim();
    if (constraint.length < 2) return;
    el("input-followup").value = "";
    await launchFollowUp(state.currentSessionId, constraint);
  });

  // Settings page actions
  el("btn-save-settings").addEventListener("click", handleSaveSettings);

  el("btn-rescan-subs").addEventListener("click", async () => {
    const btn = el("btn-rescan-subs");
    btn.disabled = true;
    btn.textContent = "扫描中…";
    try {
      state.subStatus = await fetchSubscriptionStatus();
      state.settings = await fetchSettings();
      renderSettingsPage();
      updateEngineStatusPill();
      renderAIPicker();
      el("settings-save-feedback").textContent = "✓ 本机环境扫描完成";
    } finally {
      btn.disabled = false;
      btn.textContent = "重新扫描";
    }
  });

  el("btn-test-ollama").addEventListener("click", async () => {
    const btn = el("btn-test-ollama");
    btn.disabled = true;
    btn.textContent = "测试中…";
    try {
      const res = await testProvider({
        provider: "ollama",
        base_url: el("input-ollama-url").value.trim(),
      });
      el("settings-save-feedback").textContent = res.ok ? `✓ Ollama: ${res.message}` : `✕ Ollama: ${res.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = "测试连接";
    }
  });

  el("btn-test-custom").addEventListener("click", async () => {
    const btn = el("btn-test-custom");
    btn.disabled = true;
    btn.textContent = "测试中…";
    try {
      const res = await testProvider({
        provider: "custom",
        api_key: el("input-custom-key").value.trim() || undefined,
        base_url: el("input-custom-url").value.trim(),
        model: el("input-custom-model").value.trim() || undefined,
      });
      el("settings-save-feedback").textContent = res.ok ? `✓ 自定义网关: ${res.message}` : `✕ 自定义网关: ${res.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = "测试连接";
    }
  });

  el("btn-copy-bridge-cmd").addEventListener("click", (e) => {
    copyTextSafe(el("bridge-cmd-text").textContent, e.currentTarget);
  });

  el("btn-copy-mcp-json").addEventListener("click", (e) => {
    copyTextSafe(el("mcp-json-preview").textContent, e.currentTarget);
  });
}

function switchInspectorTab(tabKey) {
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabKey);
  });
  ["propose", "critique", "rebuttal", "vote"].forEach((k) => {
    el(`panel-${k}`).hidden = k !== tabKey;
  });
}

/* ==========================================================================
   Engine Status Pill & Simplified AI Picker
   ========================================================================== */

function updateEngineStatusPill() {
  const dot = el("engine-status-dot");
  const txt = el("engine-status-text");
  const badge = el("rail-conn-badge");
  const s = state.settings;
  if (!s) return;

  const subs = state.subStatus?.subscriptions || {};
  const readySubs = Object.values(subs).filter((x) => x.installed || x.bridged);
  const configuredApis = Object.entries(s.providers || {}).filter(
    ([pid, p]) => p.configured && !SUB_PROVIDER_IDS.has(pid)
  );
  const totalConnected = readySubs.length + configuredApis.length;

  if (badge) {
    badge.textContent = String(totalConnected);
    badge.classList.toggle("live", totalConnected > 0 && !s.force_demo_mode);
  }

  const hasManualSeat = state.activeSeats.some((seat) => seat.provider === "manual_relay");

  if (s.force_demo_mode) {
    dot.classList.remove("live");
    txt.textContent = "演示沙盒模式 · 点此配置";
    return;
  }
  if (readySubs.length > 0 && configuredApis.length > 0) {
    dot.classList.add("live");
    txt.textContent = `已连接 ${readySubs.length} 项本机订阅 + ${configuredApis.length} 个 API`;
  } else if (readySubs.length > 0) {
    dot.classList.add("live");
    txt.textContent = `已连接本机订阅：${readySubs.map((x) => x.binary_name || x.id).join(" · ")}`;
  } else if (configuredApis.length > 0) {
    dot.classList.add("live");
    txt.textContent = `已连接 ${configuredApis.length} 个模型 API`;
  } else if (hasManualSeat) {
    dot.classList.add("live");
    txt.textContent = "网页粘贴接力模式";
  } else {
    dot.classList.remove("live");
    txt.textContent = "未连接模型（当前沙盒演示）· 点此设置";
  }
}

function populateCustomAIProviderSelect() {
  const sel = el("custom-ai-provider");
  if (!sel) return;
  const providers = Object.values(state.catalog.providers || {});
  sel.innerHTML = providers
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name.split(" (")[0])}</option>`)
    .join("");
  const firstPid = providers[0]?.id;
  if (firstPid) {
    el("custom-ai-model").value = state.catalog.providers[firstPid]?.recommended_models?.[0] || "default";
  }
}

function findMatchingSeatIndex(cand) {
  return state.activeSeats.findIndex(
    (s) => s.provider === cand.provider && (cand.model === "default" || s.model === cand.model)
  );
}

function renderAIPicker() {
  el("btn-role-auto").classList.toggle("active", state.autoAssignRoles);
  el("btn-role-manual").classList.toggle("active", !state.autoAssignRoles);
  el("ai-selected-count").textContent = `已选 ${state.activeSeats.length} 位`;

  // Sort candidates so already-connected local apps / configured APIs appear first
  const sorted = [...QUICK_AI_CANDIDATES].sort((a, b) => {
    const ar = isProviderReady(a.provider) && a.provider !== "manual_relay" ? 1 : 0;
    const br = isProviderReady(b.provider) && b.provider !== "manual_relay" ? 1 : 0;
    return br - ar;
  });

  // Also include any custom seats not in QUICK_AI_CANDIDATES as removable selected chips
  const customExtras = state.activeSeats.filter(
    (s) => !QUICK_AI_CANDIDATES.some((c) => c.provider === s.provider && (c.model === "default" || c.model === s.model))
  );

  const chipsHtml = sorted
    .map((cand) => {
      const selected = findMatchingSeatIndex(cand) !== -1;
      const ready = isProviderReady(cand.provider);
      return `
        <button
          type="button"
          class="ai-chip ${selected ? "selected" : ""}"
          data-cand-key="${escapeHtml(cand.key)}"
          title="${ready ? "已就绪" : "尚未配置（可在设置页填入路径或密钥，未配置时将自动路由或沙盒兜底）"}"
        >
          <span class="ai-chip-dot ${ready ? "ready" : ""}"></span>
          <span>${escapeHtml(cand.display_name)}</span>
          <span class="ai-chip-sub">${escapeHtml(cand.tag)}</span>
        </button>
      `;
    })
    .join("");

  const customHtml = customExtras
    .map((s) => `
      <button type="button" class="ai-chip selected" data-remove-custom-seat="${escapeHtml(s.seat_id)}" title="点击移除此自定义席位">
        <span class="ai-chip-dot ${isProviderReady(s.provider) ? "ready" : ""}"></span>
        <span>${escapeHtml(s.display_name)}</span>
        <span class="ai-chip-sub">✕</span>
      </button>
    `)
    .join("");

  el("ai-picker-chips").innerHTML = chipsHtml + customHtml;

  el("ai-picker-chips").querySelectorAll("[data-cand-key]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cand = QUICK_AI_CANDIDATES.find((c) => c.key === btn.dataset.candKey);
      if (!cand) return;
      const idx = findMatchingSeatIndex(cand);
      if (idx !== -1) {
        if (state.activeSeats.length <= 2) {
          el("auto-role-hint").textContent = "至少保留 2 位 AI 才能开展交叉思辨。";
          return;
        }
        state.activeSeats.splice(idx, 1);
      } else {
        if (state.activeSeats.length >= 6) {
          el("auto-role-hint").textContent = "最多同时选择 6 位 AI 参会。";
          return;
        }
        state.activeSeats.push({
          seat_id: `seat_${state.activeSeats.length + 1}`,
          display_name: cand.display_name,
          provider: cand.provider,
          model: cand.model,
          stance_id: "auto",
          stance_name: "自动分配",
          stance_prompt: "",
          temperature: 0.6,
        });
      }
      normalizeSeatIds();
      renderAIPicker();
      updateEngineStatusPill();
    });
  });

  el("ai-picker-chips").querySelectorAll("[data-remove-custom-seat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.activeSeats.length <= 2) return;
      const sid = btn.dataset.removeCustomSeat;
      state.activeSeats = state.activeSeats.filter((s) => s.seat_id !== sid);
      normalizeSeatIds();
      renderAIPicker();
      updateEngineStatusPill();
    });
  });

  // Render auto-role hint OR manual role rows
  const hint = el("auto-role-hint");
  const manualPanel = el("manual-roles-panel");
  if (state.autoAssignRoles) {
    const names = state.activeSeats.map((s) => s.display_name).join(" · ");
    hint.textContent = `当前阵容：${names} — 发起讨论时，系统会根据议题自动为每位 AI 分配互补视角与职责。`;
    hint.hidden = false;
    manualPanel.hidden = true;
  } else {
    hint.hidden = true;
    manualPanel.hidden = false;
    renderManualRoleRows();
  }
}

function renderManualRoleRows() {
  const stances = Object.values(state.catalog.stances || {});
  el("manual-roles-panel").innerHTML = state.activeSeats
    .map((s, idx) => {
      const stanceOpts = [
        `<option value="auto" ${!s.stance_id || s.stance_id === "auto" ? "selected" : ""}>✨ 自动分配职责</option>`,
        ...stances.map(
          (st) => `<option value="${escapeHtml(st.id)}" ${st.id === s.stance_id ? "selected" : ""}>${escapeHtml(st.name)}</option>`
        ),
      ].join("");

      return `
        <div class="manual-role-row" data-mr-idx="${idx}">
          <span style="font-weight:600;font-size:12.5px;">${escapeHtml(s.display_name)}</span>
          <input type="text" data-mr-field="model" value="${escapeHtml(s.model)}" placeholder="模型 ID" />
          <select data-mr-field="stance_id">${stanceOpts}</select>
          <button type="button" class="btn-secondary" data-mr-remove="${idx}" ${state.activeSeats.length <= 2 ? "disabled" : ""} style="padding:4px 8px;font-size:11.5px;">移除</button>
        </div>
      `;
    })
    .join("");

  el("manual-roles-panel").querySelectorAll(".manual-role-row").forEach((row) => {
    const idx = Number(row.dataset.mrIdx);
    row.querySelectorAll("[data-mr-field]").forEach((ctrl) => {
      ctrl.addEventListener("change", () => {
        const f = ctrl.dataset.mrField;
        state.activeSeats[idx][f] = ctrl.value.trim();
        if (f === "stance_id") {
          const st = state.catalog.stances?.[ctrl.value];
          if (st) {
            state.activeSeats[idx].stance_name = st.name;
            state.activeSeats[idx].stance_prompt = st.prompt;
          } else {
            state.activeSeats[idx].stance_name = "自动分配";
            state.activeSeats[idx].stance_prompt = "";
          }
        }
      });
    });
  });

  el("manual-roles-panel").querySelectorAll("[data-mr-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.activeSeats.length <= 2) return;
      state.activeSeats.splice(Number(btn.dataset.mrRemove), 1);
      normalizeSeatIds();
      renderAIPicker();
    });
  });
}

function renderSampleScenarios() {
  const grid = el("scenarios-grid");
  grid.innerHTML = SAMPLE_SCENARIOS.map(
    (sc) => `
    <button type="button" class="scenario-card" data-sc="${escapeHtml(sc.id)}">
      <span class="scenario-domain">${escapeHtml(sc.domain)}</span>
      <span class="scenario-q">${escapeHtml(sc.question)}</span>
    </button>
  `
  ).join("");

  grid.querySelectorAll("[data-sc]").forEach((card) => {
    card.addEventListener("click", () => {
      const sc = SAMPLE_SCENARIOS.find((x) => x.id === card.dataset.sc);
      if (!sc) return;
      el("input-question").value = sc.question;
      el("input-context").value = sc.context;
      if (sc.context) {
        el("context-drawer").hidden = false;
        el("btn-toggle-context").textContent = "－ 收起背景与约束条件";
      }
      state.selectedMode = sc.mode;
      state.selectedRounds = sc.rounds;
      el("select-rounds").value = String(sc.rounds);
      document.querySelectorAll(".protocol-pill").forEach((b) => {
        b.classList.toggle("active", b.dataset.mode === sc.mode);
      });
      el("rounds-wrapper").style.display = sc.mode === "fast_council" ? "none" : "inline-flex";
      el("input-question").focus();
    });
  });
}

/* ==========================================================================
   Session Archive Rail
   ========================================================================== */

async function refreshSessionsList() {
  const data = await fetchSessions();
  state.sessionsList = data.sessions || [];
  renderSessionList();
}

function renderSessionList() {
  const nav = el("session-list");
  if (!state.sessionsList.length) {
    nav.innerHTML = `<div style="padding:12px 8px;font-size:12px;color:var(--ink-muted);">暂无历史决策记录。</div>`;
    return;
  }

  nav.innerHTML = state.sessionsList
    .map((s) => {
      const activeCls = s.session_id === state.currentSessionId && state.currentView === "deliberation" ? "active" : "";
      const modeTag = MODE_NAMES[s.mode] || s.mode;
      return `
        <div class="session-item ${activeCls}" data-sid="${escapeHtml(s.session_id)}" role="button" tabindex="0">
          <div class="session-item-title">${escapeHtml(s.title)}</div>
          <div class="session-item-meta">
            <span>${escapeHtml(modeTag)}</span>
            <span>·</span>
            <span>共识 ${s.consensus_index || 0}%</span>
          </div>
          <button type="button" class="session-delete-btn" data-del="${escapeHtml(s.session_id)}" title="删除此档案">✕</button>
        </div>
      `;
    })
    .join("");

  nav.querySelectorAll("[data-sid]").forEach((item) => {
    item.addEventListener("click", async (e) => {
      if (e.target.closest("[data-del]")) return;
      await loadHistoricalSession(item.dataset.sid);
    });
  });

  nav.querySelectorAll("[data-del]").forEach((delBtn) => {
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const sid = delBtn.dataset.del;
      await removeSession(sid);
      if (state.currentSessionId === sid) {
        state.currentSessionId = null;
        switchView("compose");
      }
      await refreshSessionsList();
    });
  });
}

/* ==========================================================================
   Live Deliberation Execution & Manual Subscription Relay
   ========================================================================== */

function resetDeliberationDOM(question, context, mode) {
  switchView("deliberation");
  state.liveProposalStreams = {};
  state.liveRebuttalStreams = {};
  state.liveSynthesisRaw = "";
  state.convergenceCurve = [];
  state.latestScoreboard = null;

  el("active-question-title").textContent = question;
  if (context) {
    el("active-question-context").hidden = false;
    el("active-question-context").textContent = `背景与约束：${context}`;
  } else {
    el("active-question-context").hidden = true;
  }
  el("active-session-meta").innerHTML = `<span>模式：${escapeHtml(MODE_NAMES[mode] || mode)}</span>`;
  el("deliberation-roster-strip").hidden = true;
  el("deliberation-roster-strip").innerHTML = "";

  el("manual-relay-zone").hidden = true;
  el("manual-relay-zone").innerHTML = "";
  el("dossier-container").hidden = true;
  el("dossier-kpis").hidden = true;
  el("dossier-markdown").innerHTML = "";
  el("telemetry-section").hidden = true;
  el("followup-form").hidden = true;
  el("topbar-export-actions").hidden = true;

  el("panel-propose").innerHTML = "";
  el("panel-critique").innerHTML = "";
  el("panel-rebuttal").innerHTML = "";
  el("panel-vote").innerHTML = "";
  el("count-propose").textContent = "0";
  el("count-critique").textContent = "0";
  el("count-rebuttal").textContent = "0";
  el("count-vote").textContent = "0";

  const isFast = mode === "fast_council";
  el("tab-rebuttal").hidden = isFast;
  el("tab-vote").hidden = isFast;
  switchInspectorTab("propose");
}

function renderAssignedRosterStrip(seats) {
  const strip = el("deliberation-roster-strip");
  if (!seats || !seats.length) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  strip.innerHTML = seats
    .map(
      (s) => `
      <div class="delib-roster-chip" title="${escapeHtml(s.role_reason || s.stance_name || "")}">
        <div class="delib-roster-chip-top">
          <span>${escapeHtml(s.display_name)}</span>
          ${s.alias ? `<span class="alias-pill" style="font-size:10.5px;padding:1px 5px;">${escapeHtml(s.alias)}</span>` : ""}
        </div>
        <div class="delib-roster-role">${escapeHtml(s.stance_name || "")}</div>
        ${s.role_reason ? `<div class="delib-roster-reason">${escapeHtml(s.role_reason)}</div>` : ""}
      </div>
    `
    )
    .join("");
}

function renderPhaseStepper(phases, currentPhase, allDone = false) {
  const bar = el("phase-stepper");
  const curIdx = phases.indexOf(currentPhase);

  const nodesHtml = phases
    .map((p, idx) => {
      let cls = "";
      if (allDone || (curIdx !== -1 && idx < curIdx)) cls = "done";
      else if (idx === curIdx) cls = "running";
      const prefix = cls === "done" ? "✓" : `0${idx + 1}`;
      const sep = idx < phases.length - 1 ? `<span class="step-divider">→</span>` : "";
      return `
        <div class="step-node ${cls}">
          <span class="step-index">${prefix}</span>
          <span>${escapeHtml(PHASE_LABELS[p] || p)}</span>
        </div>
        ${sep}
      `;
    })
    .join("");

  bar.innerHTML = `${nodesHtml}<span id="live-elapsed-timer" class="stepper-timer">0.0s</span>`;
}

function startElapsedTimer() {
  stopElapsedTimer();
  state.startTimeMs = performance.now();
  state.timerHandle = setInterval(() => {
    const node = el("live-elapsed-timer");
    if (node) {
      node.textContent = `${((performance.now() - state.startTimeMs) / 1000).toFixed(1)}s`;
    }
  }, 100);
}

function stopElapsedTimer(finalSec) {
  if (state.timerHandle) {
    clearInterval(state.timerHandle);
    state.timerHandle = null;
  }
  const node = el("live-elapsed-timer");
  if (node && typeof finalSec === "number") {
    node.textContent = `总耗时 ${finalSec.toFixed(1)}s`;
  }
}

function appendManualRelayCard(relay) {
  const zone = el("manual-relay-zone");
  zone.hidden = false;

  const card = document.createElement("div");
  card.id = `relay-card-${relay.relay_id}`;
  card.className = "relay-card";
  card.innerHTML = `
    <div class="sub-card-head">
      <div>
        <span class="sub-status-tag ready" style="background:var(--accent-warm-soft);color:var(--accent-warm);">网页粘贴接力</span>
        <strong style="margin-left:6px;">${escapeHtml(relay.phase_label)} · 请使用【${escapeHtml(relay.seat_name)}】作答</strong>
      </div>
      <div style="display:flex;gap:6px;">
        <button type="button" class="btn-secondary" data-copy-prompt>复制提示词</button>
        <button type="button" class="btn-secondary" data-skip-relay>此步自动代答</button>
      </div>
    </div>
    <details style="font-size:12px;color:var(--ink-secondary);">
      <summary style="cursor:pointer;">查看发给 ${escapeHtml(relay.target_app)} 的脱敏提示词</summary>
      <pre style="margin-top:6px;padding:10px;background:var(--bg-subtle);border-radius:6px;white-space:pre-wrap;max-height:180px;overflow-y:auto;">${escapeHtml(relay.prompt)}</pre>
    </details>
    <textarea class="relay-textarea" placeholder="将对应 AI 窗口生成的完整回复粘贴在此处…"></textarea>
    <div style="display:flex;justify-content:flex-end;">
      <button type="button" class="btn-primary" data-submit-relay style="padding:7px 16px;font-size:13px;">提交并继续</button>
    </div>
  `;

  card.querySelector("[data-copy-prompt]").addEventListener("click", (e) => {
    copyTextSafe(relay.prompt, e.currentTarget, "已复制 ✓");
  });
  card.querySelector("[data-skip-relay]").addEventListener("click", async (e) => {
    e.currentTarget.disabled = true;
    await submitManualRelay(relay.relay_id, { content: "", use_demo_fallback: true });
    removeManualRelayCard(relay.relay_id);
  });
  card.querySelector("[data-submit-relay]").addEventListener("click", async (e) => {
    const val = card.querySelector("textarea").value.trim();
    if (!val) {
      card.querySelector("textarea").focus();
      return;
    }
    e.currentTarget.disabled = true;
    e.currentTarget.textContent = "提交中…";
    await submitManualRelay(relay.relay_id, { content: val, use_demo_fallback: false });
    removeManualRelayCard(relay.relay_id);
  });

  zone.appendChild(card);
}

function removeManualRelayCard(relayId) {
  const node = el(`relay-card-${relayId}`);
  if (node) node.remove();
  const zone = el("manual-relay-zone");
  if (!zone.children.length) zone.hidden = true;
}

async function launchDeliberation(payload) {
  state.isRunning = true;
  state.abortController = new AbortController();
  el("btn-start-deliberation").disabled = true;

  resetDeliberationDOM(payload.question, payload.context, payload.mode);
  const defaultPhases =
    payload.mode === "fast_council"
      ? ["propose", "critique", "synthesize"]
      : ["propose", "critique", "rebuttal", "vote", "synthesize"];
  renderPhaseStepper(defaultPhases, "propose", false);
  startElapsedTimer();

  let activePhases = defaultPhases;
  try {
    await streamSSEPost(
      "/api/deliberate/stream",
      payload,
      (evt) => {
        activePhases = handleStreamEvent(evt, activePhases);
      },
      state.abortController.signal
    );
  } catch (err) {
    if (err.name !== "AbortError") {
      el("dossier-container").hidden = false;
      el("dossier-markdown").innerHTML = `<p style="color:var(--status-danger);">执行中断：${escapeHtml(err.message)}</p>`;
    }
  } finally {
    state.isRunning = false;
    el("btn-start-deliberation").disabled = false;
    stopElapsedTimer();
    await refreshSessionsList();
  }
}

async function launchFollowUp(parentSessionId, constraint) {
  state.isRunning = true;
  state.abortController = new AbortController();
  resetDeliberationDOM(`【追问重审】${constraint}`, `继承会话 ${parentSessionId} 前序结论`, "deep_debate");
  const phases = ["propose", "critique", "rebuttal", "vote", "synthesize"];
  renderPhaseStepper(phases, "propose", false);
  startElapsedTimer();

  let activePhases = phases;
  try {
    await streamSSEPost(
      `/api/sessions/${encodeURIComponent(parentSessionId)}/followup/stream`,
      { constraint, mode: "deep_debate", rebuttal_rounds: 1 },
      (evt) => {
        activePhases = handleStreamEvent(evt, activePhases);
      },
      state.abortController.signal
    );
  } finally {
    state.isRunning = false;
    stopElapsedTimer();
    await refreshSessionsList();
  }
}

function handleStreamEvent(evt, activePhases) {
  switch (evt.type) {
    case "session_init": {
      state.currentSessionId = evt.session_id;
      activePhases = evt.phases || activePhases;
      const engineBadge = evt.live_mode ? "真实模型思辨" : "沙盒演练模式";
      const roleBadge = evt.roles_auto_assigned ? `<span class="alias-pill">✨ 已自动分配职责</span>` : "";
      el("active-session-meta").innerHTML = `
        <span class="alias-pill">${escapeHtml(MODE_NAMES[evt.mode] || evt.mode)}</span>
        <span class="alias-pill">${escapeHtml(engineBadge)}</span>
        ${roleBadge}
      `;
      renderAssignedRosterStrip(evt.seats || []);
      el("panel-propose").innerHTML = (evt.seats || [])
        .map(
          (s) => `
          <div id="prop-card-${escapeHtml(s.seat_id)}" class="delib-card">
            <div class="delib-card-head">
              <div>
                <strong>${escapeHtml(s.display_name)}</strong>
                <div style="font-size:12px;color:var(--accent-primary);">
                  ${escapeHtml(s.stance_name)} ${s.routed_note ? `· <span style="color:var(--ink-muted);">${escapeHtml(s.routed_note)}</span>` : ""}
                </div>
              </div>
              <span class="alias-pill">方案 ${escapeHtml(s.alias)}</span>
            </div>
            <div id="prop-body-${escapeHtml(s.seat_id)}" class="md-prose streaming-cursor">正在独立推导立论…</div>
          </div>
        `
        )
        .join("");
      return activePhases;
    }

    case "roles_assigned": {
      renderAssignedRosterStrip(evt.seats || []);
      return activePhases;
    }

    case "manual_relay_needed":
      appendManualRelayCard(evt.relay);
      return activePhases;

    case "manual_relay_done":
      removeManualRelayCard(evt.relay_id);
      return activePhases;

    case "phase_start": {
      renderPhaseStepper(activePhases, evt.phase, false);
      if (evt.phase === "propose") switchInspectorTab("propose");
      else if (evt.phase === "critique") switchInspectorTab("critique");
      else if (evt.phase === "rebuttal") switchInspectorTab("rebuttal");
      else if (evt.phase === "vote") switchInspectorTab("vote");
      else if (evt.phase === "synthesize") {
        el("dossier-container").hidden = false;
        el("dossier-markdown").classList.add("streaming-cursor");
      }
      return activePhases;
    }

    case "seat_stream": {
      if (evt.phase === "propose") {
        state.liveProposalStreams[evt.seat_id] = (state.liveProposalStreams[evt.seat_id] || "") + evt.delta;
        const bodyNode = el(`prop-body-${evt.seat_id}`);
        if (bodyNode) bodyNode.innerHTML = renderMarkdown(state.liveProposalStreams[evt.seat_id]);
      } else if (evt.phase.startsWith("rebuttal_")) {
        const key = `${evt.phase}_${evt.seat_id}`;
        state.liveRebuttalStreams[key] = (state.liveRebuttalStreams[key] || "") + evt.delta;
        const rNode = el(`reb-stream-${key}`);
        if (rNode) rNode.innerHTML = renderMarkdown(state.liveRebuttalStreams[key]);
      }
      return activePhases;
    }

    case "proposal_ready": {
      const p = evt.proposal;
      const bodyNode = el(`prop-body-${p.seat_id}`);
      if (bodyNode) {
        bodyNode.classList.remove("streaming-cursor");
        bodyNode.innerHTML = renderMarkdown(p.content);
      }
      el("count-propose").textContent = String(Number(el("count-propose").textContent || 0) + 1);
      return activePhases;
    }

    case "review_ready": {
      el("panel-critique").insertAdjacentHTML("beforeend", buildReviewCardHTML(evt.review));
      el("count-critique").textContent = String(Number(el("count-critique").textContent || 0) + 1);
      return activePhases;
    }

    case "scoreboard_update": {
      const sb = evt.scoreboard;
      state.latestScoreboard = sb;
      const stageLabel = evt.stage === "final" ? "终局表决" : "盲评初筛";
      state.convergenceCurve.push({ stage: stageLabel, consensus_index: sb.consensus_index, kendalls_w: sb.kendalls_w });
      renderTelemetryPanels(sb, stageLabel);
      return activePhases;
    }

    case "rebuttal_round_start": {
      const rNum = evt.round_num;
      const roundWrap = document.createElement("div");
      roundWrap.id = `rebuttal-round-box-${rNum}`;
      roundWrap.innerHTML = `
        <div class="section-caption" style="margin-bottom:8px;">第 ${rNum} 轮正面对抗与方案修正</div>
        <div id="rebuttal-grid-${rNum}" class="proposals-grid"></div>
      `;
      el("panel-rebuttal").appendChild(roundWrap);
      return activePhases;
    }

    case "rebuttal_ready": {
      const grid = el(`rebuttal-grid-${evt.round_num}`);
      if (grid) grid.insertAdjacentHTML("beforeend", buildRebuttalCardHTML(evt.turn));
      el("count-rebuttal").textContent = String(Number(el("count-rebuttal").textContent || 0) + 1);
      return activePhases;
    }

    case "vote_ready": {
      el("panel-vote").insertAdjacentHTML("beforeend", buildVoteCardHTML(evt.vote));
      el("count-vote").textContent = String(Number(el("count-vote").textContent || 0) + 1);
      return activePhases;
    }

    case "synthesis_stream": {
      state.liveSynthesisRaw += evt.delta;
      el("dossier-container").hidden = false;
      el("dossier-markdown").innerHTML = renderMarkdown(state.liveSynthesisRaw);
      return activePhases;
    }

    case "synthesis_ready": {
      const syn = evt.synthesis;
      el("dossier-container").hidden = false;
      el("dossier-arbiter-title").textContent = `共同最优决策白皮书 · ${syn.arbiter_name}`;
      el("dossier-markdown").classList.remove("streaming-cursor");
      el("dossier-markdown").innerHTML = renderMarkdown(syn.content);
      return activePhases;
    }

    case "session_complete": {
      renderPhaseStepper(activePhases, "synthesize", true);
      stopElapsedTimer(evt.metrics?.duration_sec);
      if (evt.metrics?.convergence_curve) {
        state.convergenceCurve = evt.metrics.convergence_curve;
        if (state.latestScoreboard) renderTelemetryPanels(state.latestScoreboard, "最终共识");
      }
      enablePostSessionActions(evt.session_id, evt.consensus_index, evt.kendalls_w);
      return activePhases;
    }

    default:
      return activePhases;
  }
}

function renderTelemetryPanels(scoreboard, badgeText) {
  el("telemetry-section").hidden = false;
  el("scoreboard-stage-badge").textContent = badgeText;
  el("consensus-status-badge").textContent = `${scoreboard.consensus_index}%`;
  el("borda-leaderboard").innerHTML = renderBordaLeaderboard(scoreboard);
  el("convergence-chart-box").innerHTML = renderConvergenceSVG(state.convergenceCurve, scoreboard);
  el("dossier-kpis").hidden = false;
  el("kpi-consensus-val").textContent = `${scoreboard.consensus_index}%`;
  el("kpi-kendall-val").textContent = String(scoreboard.kendalls_w);
}

function enablePostSessionActions(sessionId, consensusIdx, kendallsW) {
  el("followup-form").hidden = false;
  el("topbar-export-actions").hidden = false;
  el("link-export-md").href = `/api/sessions/${encodeURIComponent(sessionId)}/export.md`;
  el("link-export-json").href = `/api/sessions/${encodeURIComponent(sessionId)}/export.json`;
  if (typeof consensusIdx === "number") {
    el("dossier-kpis").hidden = false;
    el("kpi-consensus-val").textContent = `${consensusIdx}%`;
    el("kpi-kendall-val").textContent = String(kendallsW ?? "--");
  }
}

/* ==========================================================================
   Audit Card Builders & Historical Session Hydration
   ========================================================================== */

function buildReviewCardHTML(rev) {
  const rankStr = (rev.ranking || []).map((a) => `方案 ${escapeHtml(a)}`).join(" › ");
  const itemsHtml = (rev.critiques || [])
    .map((c) => {
      const sc = c.scores || {};
      return `
        <div class="callout-strip" style="margin-top:6px;">
          <div style="display:flex;justify-content:space-between;margin-bottom:4px;">
            <strong>审视方案 ${escapeHtml(c.target_alias)}</strong>
            <span style="font-family:var(--font-mono);font-size:11.5px;">
              逻辑 ${sc.logic} · 可行 ${sc.feasibility} · 风控 ${sc.risk_control} · 洞察 ${sc.insight}
            </span>
          </div>
          <div><span style="color:var(--accent-primary);font-weight:600;">亮点：</span>${escapeHtml(c.merit)}</div>
          <div style="margin-top:3px;"><span style="color:var(--accent-warm);font-weight:600;">质询：</span>${escapeHtml(c.flaw)}</div>
        </div>
      `;
    })
    .join("");

  return `
    <div class="delib-card">
      <div class="delib-card-head">
        <div>
          <strong>评审席 · ${escapeHtml(rev.reviewer_name)}</strong>
          <div style="font-size:12px;color:var(--ink-muted);">${escapeHtml(rev.reviewer_stance || "")}</div>
        </div>
        <span class="alias-pill">${escapeHtml(rankStr)}</span>
      </div>
      <div>${itemsHtml}</div>
    </div>
  `;
}

function buildRebuttalCardHTML(t) {
  const actionLabels = {
    DEFEND: "DEFEND · 坚守反驳",
    INTEGRATE: "INTEGRATE · 吸收融合",
    PIVOT: "PIVOT · 转向修正",
  };
  return `
    <div class="delib-card">
      <div class="delib-card-head">
        <div>
          <strong>${escapeHtml(t.seat_name)}（方案 ${escapeHtml(t.alias)}）</strong>
          <div style="font-size:12px;color:var(--ink-muted);">更新置信度：${t.confidence}%</div>
        </div>
        <span class="stance-action-tag ${escapeHtml(t.stance_action)}">
          ${escapeHtml(actionLabels[t.stance_action] || t.stance_action)}
        </span>
      </div>
      <div class="callout-strip">
        <div><strong>正面反驳：</strong>${escapeHtml(t.key_rebuttal)}</div>
        <div style="margin-top:4px;"><strong>吸收共识：</strong>${escapeHtml(t.concessions)}</div>
      </div>
      <div class="md-prose">${renderMarkdown(t.refined_proposal)}</div>
    </div>
  `;
}

function buildVoteCardHTML(v) {
  const rankStr = (v.ranking || []).map((a) => `方案 ${escapeHtml(a)}`).join(" › ");
  return `
    <div class="delib-card">
      <div class="delib-card-head">
        <strong>表决委员 · ${escapeHtml(v.voter_name)}</strong>
        <span class="alias-pill">首推：方案 ${escapeHtml(v.endorsed_alias)}</span>
      </div>
      <div style="font-size:12.5px;color:var(--ink-secondary);font-family:var(--font-mono);">排序票：${rankStr}</div>
      <div class="callout-strip">
        <div><strong>投票依据：</strong>${escapeHtml(v.rationale)}</div>
        ${v.caveat ? `<div style="margin-top:4px;"><strong>保留前提：</strong>${escapeHtml(v.caveat)}</div>` : ""}
      </div>
    </div>
  `;
}

async function loadHistoricalSession(sessionId) {
  const sess = await fetchSessionById(sessionId);
  state.currentSessionId = sess.session_id;
  resetDeliberationDOM(sess.question, sess.context, sess.mode);
  renderSessionList();

  const phases =
    sess.mode === "fast_council"
      ? ["propose", "critique", "synthesize"]
      : ["propose", "critique", "rebuttal", "vote", "synthesize"];
  renderPhaseStepper(phases, "synthesize", true);
  stopElapsedTimer(sess.metrics?.duration_sec);

  const engineBadge = sess.live_mode ? "真实模型思辨" : "沙盒演练模式";
  el("active-session-meta").innerHTML = `
    <span class="alias-pill">${escapeHtml(MODE_NAMES[sess.mode] || sess.mode)}</span>
    <span class="alias-pill">${escapeHtml(engineBadge)}</span>
  `;
  renderAssignedRosterStrip(sess.seats || []);

  const proposals = sess.proposals || [];
  el("count-propose").textContent = String(proposals.length);
  el("panel-propose").innerHTML = proposals
    .map(
      (p) => `
      <div class="delib-card">
        <div class="delib-card-head">
          <div>
            <strong>${escapeHtml(p.display_name)}</strong>
            <div style="font-size:12px;color:var(--accent-primary);">${escapeHtml(p.stance_name)}</div>
          </div>
          <span class="alias-pill">方案 ${escapeHtml(p.alias)}</span>
        </div>
        <div class="md-prose">${renderMarkdown(p.content)}</div>
      </div>
    `
    )
    .join("");

  const reviews = sess.peer_reviews || [];
  el("count-critique").textContent = String(reviews.length);
  el("panel-critique").innerHTML = reviews.map(buildReviewCardHTML).join("");

  const rebRounds = sess.rebuttal_rounds || [];
  let rebCount = 0;
  el("panel-rebuttal").innerHTML = rebRounds
    .map((r) => {
      const turns = r.turns || [];
      rebCount += turns.length;
      return `
        <div>
          <div class="section-caption" style="margin-bottom:8px;">第 ${r.round_num} 轮正面对抗与方案修正</div>
          <div class="proposals-grid">${turns.map(buildRebuttalCardHTML).join("")}</div>
        </div>
      `;
    })
    .join("");
  el("count-rebuttal").textContent = String(rebCount);

  const votes = sess.final_votes || [];
  el("count-vote").textContent = String(votes.length);
  el("panel-vote").innerHTML = votes.map(buildVoteCardHTML).join("");

  const sb = sess.final_scoreboard || sess.initial_scoreboard;
  state.convergenceCurve = sess.metrics?.convergence_curve || [];
  if (sb) {
    state.latestScoreboard = sb;
    renderTelemetryPanels(sb, sess.final_scoreboard ? "终局表决" : "盲评初筛");
  }

  if (sess.synthesis?.content) {
    el("dossier-container").hidden = false;
    el("dossier-arbiter-title").textContent = `共同最优决策白皮书 · ${sess.synthesis.arbiter_name}`;
    el("dossier-markdown").innerHTML = renderMarkdown(sess.synthesis.content);
  }

  enablePostSessionActions(sess.session_id, sb?.consensus_index, sb?.kendalls_w);
}

/* ==========================================================================
   Dedicated Full Settings Page
   ========================================================================== */

function renderSettingsPage() {
  renderSubscriptionCards();
  renderAPIKeySections();
  renderAdvancedBridgeMCP();
}

function renderSubscriptionCards() {
  const subs = state.subStatus?.subscriptions || {};
  const cliPaths = state.settings?.cli_paths || {};

  el("subscription-cards-list").innerHTML = Object.values(subs)
    .map((info) => {
      const isReady = info.installed || info.bridged;
      const statusText = info.installed
        ? `● 本机已就绪 (${info.binary_name})`
        : info.bridged
          ? `● 远程桥接在线 (${(info.bridged_hosts || []).join(", ")})`
          : "未检出 · 可手动填写路径";

      const detectedNote = info.binary_path
        ? `<div style="font-size:11.5px;color:var(--ink-muted);font-family:var(--font-mono);word-break:break-all;">自动检测路径：${escapeHtml(info.binary_path)} ${info.version ? `(${escapeHtml(info.version)})` : ""}</div>`
        : "";

      return `
        <div class="sub-card">
          <div class="sub-card-head">
            <strong>${escapeHtml(info.title)}</strong>
            <span class="sub-status-tag ${isReady ? "ready" : ""}">${escapeHtml(statusText)}</span>
          </div>
          ${detectedNote}
          <div class="path-input-row">
            <input
              type="text"
              class="provider-input"
              data-cli-path="${escapeHtml(info.id)}"
              value="${escapeHtml(cliPaths[info.id] || "")}"
              placeholder="留空自动搜索，或手动填写/选择本地可执行文件路径（如 C:\\...\\codex.cmd）"
            />
            <button type="button" class="btn-secondary" data-pick-cli="${escapeHtml(info.id)}">浏览…</button>
            <button type="button" class="btn-secondary" data-test-sub="${escapeHtml(info.id)}">测试</button>
          </div>
          <div class="sub-card-feedback" data-sub-fb="${escapeHtml(info.id)}"></div>
          <details class="sub-install-details">
            <summary>查看安装与登录方式</summary>
            <div style="margin-top:6px;display:flex;flex-direction:column;gap:6px;">
              <div style="font-size:12px;color:var(--ink-secondary);">${escapeHtml(info.login_hint)}</div>
              <div class="code-cmd-bar">
                <code>${escapeHtml(info.install_cmd)}</code>
                <button type="button" class="btn-secondary" data-copy-subcmd="${escapeHtml(info.install_cmd)}" style="padding:2px 8px;font-size:11px;">复制</button>
              </div>
            </div>
          </details>
        </div>
      `;
    })
    .join("");

  // Native OS file picker button
  el("subscription-cards-list").querySelectorAll("[data-pick-cli]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const subId = btn.dataset.pickCli;
      const inp = document.querySelector(`[data-cli-path="${subId}"]`);
      const fb = document.querySelector(`[data-sub-fb="${subId}"]`);
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "选择中…";
      try {
        const res = await pickLocalFile(`选择 ${subId} 本地可执行文件`);
        if (res.ok && res.path) {
          if (inp) inp.value = res.path;
          if (fb) fb.textContent = `已选择路径：${res.path}（点击右上角「保存设置」或直接点「测试」）`;
        } else if (res.unsupported) {
          if (fb) fb.textContent = res.detail || "当前环境不支持文件选择框，请直接手动粘贴路径。";
        }
      } catch (err) {
        if (fb) fb.textContent = `选择文件失败：${err.message}`;
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  });

  // Test subscription CLI button
  el("subscription-cards-list").querySelectorAll("[data-test-sub]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const subId = btn.dataset.testSub;
      const inp = document.querySelector(`[data-cli-path="${subId}"]`);
      const fb = document.querySelector(`[data-sub-fb="${subId}"]`);
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "测试中…";
      try {
        const res = await testSubscriptionCli({
          sub_id: subId,
          binary_path: inp ? inp.value.trim() : undefined,
        });
        if (fb) {
          fb.style.color = res.ok ? "var(--accent-primary)" : "var(--status-danger)";
          fb.textContent = res.ok ? `✓ ${res.message}` : `✕ ${res.message}`;
        }
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  });

  el("subscription-cards-list").querySelectorAll("[data-copy-subcmd]").forEach((btn) => {
    btn.addEventListener("click", () => copyTextSafe(btn.dataset.copySubcmd, btn));
  });
}

function buildProviderRowHTML(p) {
  const pStat = state.settings?.providers?.[p.id] || {};
  const placeholder = pStat.configured
    ? `已保存 (${pStat.masked_key}) · 留空保持不变`
    : `粘贴 ${p.env_var || "API Key"}…`;

  return `
    <div class="provider-row">
      <div>
        <div style="font-weight:600;font-size:13px;">${escapeHtml(p.name.split(" (")[0])}</div>
        <div style="font-size:11.5px;color:var(--ink-muted);">
          ${pStat.configured ? '<span style="color:var(--accent-primary);">● 已配置</span>' : "未配置"} · ${escapeHtml(p.badge)}
        </div>
      </div>
      <input
        type="password"
        class="provider-input"
        data-key-input="${escapeHtml(p.id)}"
        placeholder="${escapeHtml(placeholder)}"
        autocomplete="off"
      />
      <div style="display:flex;gap:6px;">
        <button type="button" class="btn-secondary" data-test-prov="${escapeHtml(p.id)}">测试</button>
        ${pStat.configured ? `<button type="button" class="btn-secondary" data-clear-prov="${escapeHtml(p.id)}">清除</button>` : ""}
      </div>
    </div>
  `;
}

function renderAPIKeySections() {
  const s = state.settings || {};
  el("chk-force-demo").checked = Boolean(s.force_demo_mode);
  el("input-ollama-url").value = s.ollama_base_url || "http://localhost:11434/v1";
  el("chk-ollama-enabled").checked = Boolean(s.ollama_enabled);
  el("input-custom-url").value = s.custom_base_url || "";
  el("input-custom-model").value = s.custom_model_hint || "gpt-4o";
  const customStat = s.providers?.custom || {};
  el("input-custom-key").placeholder = customStat.configured
    ? `已保存 (${customStat.masked_key}) · 留空保持不变`
    : "粘贴自定义网关密钥（可选）…";

  const providers = state.catalog.providers || {};
  const primaryList = PRIMARY_API_IDS.map((id) => providers[id]).filter(Boolean);
  const secondaryList = SECONDARY_API_IDS.map((id) => providers[id]).filter(Boolean);

  el("providers-primary-list").innerHTML = primaryList.map(buildProviderRowHTML).join("");
  el("providers-secondary-list").innerHTML = secondaryList.map(buildProviderRowHTML).join("");

  // Auto-open secondary accordion if any secondary provider is already configured
  const anySecConfigured = secondaryList.some((p) => s.providers?.[p.id]?.configured);
  if (anySecConfigured) el("providers-more-details").open = true;

  const bindProviderButtons = (container) => {
    container.querySelectorAll("[data-test-prov]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.testProv;
        const inp = document.querySelector(`[data-key-input="${pid}"]`);
        const orig = btn.textContent;
        btn.disabled = true;
        btn.textContent = "测试中…";
        try {
          const res = await testProvider({
            provider: pid,
            api_key: inp ? inp.value.trim() || undefined : undefined,
          });
          el("settings-save-feedback").textContent = res.ok ? `✓ ${pid}: ${res.message}` : `✕ ${pid}: ${res.message}`;
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    });

    container.querySelectorAll("[data-clear-prov]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.clearProv;
        state.settings = await saveSettings({ keys: { [pid]: "" } });
        updateEngineStatusPill();
        renderAIPicker();
        renderAPIKeySections();
        el("settings-save-feedback").textContent = `已清除 ${pid} 密钥`;
      });
    });
  };

  bindProviderButtons(el("providers-primary-list"));
  bindProviderButtons(el("providers-secondary-list"));
}

function renderAdvancedBridgeMCP() {
  const subData = state.subStatus || {};
  const bridge = subData.bridge || {};
  const workers = bridge.active_workers || [];
  const badge = el("bridge-workers-badge");
  if (workers.length > 0) {
    badge.classList.add("ready");
    badge.textContent = `● 已连接 ${workers.length} 台 (${workers.map((w) => w.hostname).join(", ")})`;
  } else {
    badge.classList.remove("ready");
    badge.textContent = "无远程节点";
  }
  const originUrl = window.location.origin || "http://127.0.0.1:8000";
  el("bridge-cmd-text").textContent = `python3 agora_local_bridge.py --server ${originUrl} --token ${bridge.pairing_token || ""}`;
  el("mcp-json-preview").textContent = JSON.stringify(subData.mcp_configs?.antigravity_and_claude || {}, null, 2);
}

async function handleSaveSettings() {
  const keysDelta = {};
  document.querySelectorAll("[data-key-input]").forEach((inp) => {
    const val = inp.value.trim();
    if (val) keysDelta[inp.dataset.keyInput] = val;
  });

  const cliPathsDelta = {};
  document.querySelectorAll("[data-cli-path]").forEach((inp) => {
    cliPathsDelta[inp.dataset.cliPath] = inp.value.trim();
  });

  const payload = {
    keys: keysDelta,
    cli_paths: cliPathsDelta,
    force_demo_mode: el("chk-force-demo").checked,
    custom_base_url: el("input-custom-url").value.trim(),
    custom_model_hint: el("input-custom-model").value.trim() || "gpt-4o",
    ollama_base_url: el("input-ollama-url").value.trim(),
    ollama_enabled: el("chk-ollama-enabled").checked,
    default_seats: state.activeSeats,
  };

  const btn = el("btn-save-settings");
  btn.disabled = true;
  btn.textContent = "保存中…";
  try {
    state.settings = await saveSettings(payload);
    state.subStatus = await fetchSubscriptionStatus();
    updateEngineStatusPill();
    renderAIPicker();
    renderSettingsPage();
    el("settings-save-feedback").textContent = "✓ 设置已保存生效";
  } catch (err) {
    el("settings-save-feedback").textContent = `✕ 保存失败：${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "保存设置";
  }
}

init();
