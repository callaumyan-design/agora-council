/**
 * Main interactive controller for 枢机 · Agora Council v2.6.0
 * Features: UI-A2 Top Imperial Plaque layout, slide-over archive drawer, bespoke SVG icons,
 * live provider model discovery, background deliberation persistence, and token cost metering.
 */

import { iconSvg } from "./icons.js";

import {
  fetchCatalog,
  fetchProviderModels,
  fetchSessionById,
  fetchSessions,
  fetchSettings,
  fetchSubscriptionStatus,
  pickLocalFile,
  removeSession,
  saveSettings,
  skipSessionPhase,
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
import {
  createTokenCostController,
  formatCompactTokens,
  formatMoney,
  getPreferredCurrency,
} from "./token_cost.js";
import {
  createToolsCenterController,
  renderToolCallsPanelHTML,
  renderToolTraceBadgesHTML,
} from "./tools_ui.js";

let tokenCostCtrl = null;
let toolsCenterCtrl = null;

const state = {
  catalog: { providers: {}, stances: {}, templates: [] },
  settings: null,
  subStatus: null,
  health: {},
  activeSeats: [],
  autoAssignRoles: true,
  enableTools: true,
  selectedMode: "deep_debate",
  selectedRounds: 1,
  sessionsList: [],
  currentSessionId: null,
  currentView: "compose", // 'compose' | 'deliberation' | 'settings'
  isRunning: false,
  abortController: null,
  timerHandle: null,
  startTimeMs: 0,
  liveRun: null,
  viewingLive: false,
  lastNonSettingsView: { view: "compose", viewingLive: false, sessionId: null },
  liveProposalStreams: {},
  liveRebuttalStreams: {},
  liveSynthesisRaw: "",
  convergenceCurve: [],
  latestScoreboard: null,
  // Live fetched model objects per provider: { [pid]: [{id, name, is_chat}] }
  liveModelCatalog: {},
  openModelDrawers: new Set(),
  modelSearchTerms: {},
  showAllNonChat: {},
};

const PHASE_LABELS = {
  assign_roles: "视角分工",
  fact_check: "会前查证",
  propose: "独立观点",
  critique: "留一盲评",
  rebuttal: "回应修正",
  vote: "终局投票",
  synthesize: "综合建议",
};

const MODE_NAMES = {
  deep_debate: "深度讨论",
  fast_council: "快速合议",
  red_blue: "正反对抗",
};

const SUB_PROVIDER_IDS = new Set(["chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay"]);
const LOCAL_SUB_IDS = ["chatgpt_sub", "claude_sub", "antigravity_sub"];
const PRIMARY_API_IDS = ["openrouter", "openai", "anthropic", "gemini", "deepseek"];
const SECONDARY_API_IDS = ["siliconflow", "qwen", "moonshot", "zhipu", "xai"];

const PROVIDER_SHORT_LABELS = {
  chatgpt_sub: "ChatGPT 订阅",
  claude_sub: "Claude 订阅",
  antigravity_sub: "Antigravity 订阅",
  manual_relay: "网页接力",
  openrouter: "OpenRouter",
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Gemini",
  deepseek: "DeepSeek",
  siliconflow: "硅基流动",
  qwen: "通义千问",
  moonshot: "Kimi",
  zhipu: "智谱",
  xai: "xAI",
  ollama: "Ollama",
  custom: "自定义",
  demo: "沙盒",
};

const SUB_CHIP_TAGS = {
  chatgpt_sub: "Codex",
  claude_sub: "Claude",
  antigravity_sub: "Antigravity",
};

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

function hydrateCachedModelsFromSettings() {
  const fetched = state.settings?.fetched_models || {};
  const labels = state.settings?.model_labels || {};
  for (const [pid, ids] of Object.entries(fetched)) {
    if (!state.liveModelCatalog[pid] && Array.isArray(ids) && ids.length > 0) {
      state.liveModelCatalog[pid] = ids.map((id) => ({ id, name: labels[id] || id, is_chat: true }));
    }
  }
}

function getFriendlyModelLabel(pid, modelId) {
  if (modelId === "default") return "订阅默认模型";
  const inLive = (state.liveModelCatalog[pid] || []).find((m) => m.id === modelId);
  if (inLive && inLive.name && inLive.name !== modelId) return inLive.name;
  const saved = state.settings?.model_labels?.[modelId];
  if (saved) return saved;
  if (modelId.includes("/")) return modelId.split("/").pop();
  return modelId;
}

function syncToolsToggleUI() {
  const btn = el("btn-toggle-tools");
  const badge = el("tools-toggle-badge");
  const label = el("tools-toggle-label");
  if (!btn) return;
  const tc = state.settings?.tools_config || {};
  const globallyEnabled = tc.enabled !== false;
  const armedCnt = toolsCenterCtrl ? toolsCenterCtrl.getArmedToolsCount() : 5;
  const active = Boolean(state.enableTools && globallyEnabled && armedCnt > 0);
  btn.classList.toggle("active", active);
  if (label) label.textContent = active ? "工具查证" : "工具已关";
  if (badge) badge.textContent = String(armedCnt);
}

async function init() {
  initTheme();
  bindStaticEvents();
  renderSampleScenarios();

  toolsCenterCtrl = createToolsCenterController({
    getSettings: () => state.settings,
    onSettingsUpdated: (updated) => {
      state.settings = updated;
      const tc = updated?.tools_config || {};
      state.enableTools = Boolean(tc.enabled !== false && tc.default_on_compose !== false);
      syncToolsToggleUI();
    },
    copyTextSafe,
    showFeedback: (msg) => {
      const fb = el("settings-save-feedback");
      if (fb) fb.textContent = msg;
    },
  });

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
    const tc = settings?.tools_config || {};
    state.enableTools = Boolean(tc.enabled !== false && tc.default_on_compose !== false);
    hydrateCachedModelsFromSettings();
    await toolsCenterCtrl.refreshData().catch(() => {});

    if (state.health.version && el("app-version-tag")) {
      el("app-version-tag").textContent = `v${state.health.version}`;
    }

    const isDesktopOrStandalone = Boolean(state.health.desktop_app || state.health.standalone_exe);
    if (el("web-downloads-card")) {
      el("web-downloads-card").hidden = isDesktopOrStandalone;
    }

    syncActiveSeatsWithValidModels(true);
    populateCustomAIProviderSelect();
    updateEngineStatusPill();
    syncToolsToggleUI();
    renderAIPicker();
    renderSessionList();

    if (window.location.hash === "#/settings") {
      openSettingsPage();
    } else if (window.location.hash === "#/usage") {
      openUsagePage();
    }
  } catch (err) {
    el("engine-status-text").textContent = `初始化异常: ${err.message}`;
  }
}

function isProviderReady(providerId) {
  if (providerId === "manual_relay") return true;
  if (LOCAL_SUB_IDS.includes(providerId)) {
    const info = state.subStatus?.subscriptions?.[providerId];
    return Boolean(info?.installed || info?.bridged);
  }
  if (providerId === "ollama") return Boolean(state.settings?.ollama_enabled);
  if (providerId === "custom") return Boolean(state.settings?.custom_base_url);
  return Boolean(state.settings?.providers?.[providerId]?.configured);
}

function getEnabledModelsForProvider(pid) {
  const enMap = state.settings?.enabled_models || {};
  if (Object.prototype.hasOwnProperty.call(enMap, pid)) {
    return Array.isArray(enMap[pid]) ? enMap[pid] : [];
  }
  // Detected local subscriptions default to ["default"] automatically until customized
  if (LOCAL_SUB_IDS.includes(pid) && isProviderReady(pid)) {
    return ["default"];
  }
  return [];
}

function formatModelDisplayName(pid, modelId) {
  if (LOCAL_SUB_IDS.includes(pid)) {
    if (modelId === "default") return PROVIDER_SHORT_LABELS[pid] || pid;
    return getFriendlyModelLabel(pid, modelId);
  }
  return getFriendlyModelLabel(pid, modelId);
}

/**
 * Compute ONLY genuinely valid and user-activated models available for deliberation.
 */
function getAvailableValidModels() {
  if (state.settings?.force_demo_mode) {
    return [
      { key: "demo::demo_a", display_name: "演练席 A", provider: "demo", model: "sandbox-a", tag: "沙盒" },
      { key: "demo::demo_b", display_name: "演练席 B", provider: "demo", model: "sandbox-b", tag: "沙盒" },
      { key: "demo::demo_c", display_name: "演练席 C", provider: "demo", model: "sandbox-c", tag: "沙盒" },
    ];
  }

  const out = [];
  // 1. Detected local subscriptions
  for (const subId of LOCAL_SUB_IDS) {
    if (!isProviderReady(subId)) continue;
    const models = getEnabledModelsForProvider(subId);
    for (const mid of models) {
      out.push({
        key: `${subId}::${mid}`,
        display_name: formatModelDisplayName(subId, mid),
        provider: subId,
        model: mid,
        tag: mid === "default" ? "本机" : (SUB_CHIP_TAGS[subId] || "本机"),
      });
    }
  }

  // 2. Configured HTTP APIs, Ollama, and Custom Gateway — strictly user-activated models
  const httpIds = [...PRIMARY_API_IDS, ...SECONDARY_API_IDS, "ollama", "custom"];
  for (const pid of httpIds) {
    if (!isProviderReady(pid)) continue;
    const models = getEnabledModelsForProvider(pid);
    const tag = PROVIDER_SHORT_LABELS[pid] || pid;
    for (const mid of models) {
      out.push({
        key: `${pid}::${mid}`,
        display_name: formatModelDisplayName(pid, mid),
        provider: pid,
        model: mid,
        tag,
      });
    }
  }

  return out;
}

function getConfiguredButNoActivatedProviders() {
  const list = [];
  const httpIds = [...PRIMARY_API_IDS, ...SECONDARY_API_IDS, "ollama", "custom"];
  for (const pid of httpIds) {
    if (isProviderReady(pid) && getEnabledModelsForProvider(pid).length === 0) {
      list.push(PROVIDER_SHORT_LABELS[pid] || pid);
    }
  }
  return list;
}

function syncActiveSeatsWithValidModels(isInitial = false) {
  const valid = getAvailableValidModels();
  const validKeySet = new Set(valid.map((m) => `${m.provider}::${m.model}`));

  if (state.settings?.force_demo_mode) {
    state.activeSeats = valid.map((m, idx) => ({
      seat_id: `seat_${idx + 1}`,
      display_name: m.display_name,
      provider: "demo",
      model: m.model,
      stance_id: "auto",
      stance_name: "自动分配",
      stance_prompt: "",
      temperature: 0.6,
    }));
    return;
  }

  // Filter out invalid/stale seats while keeping valid seats and explicit manual_relay seats
  const sourceSeats = isInitial && Array.isArray(state.settings?.default_seats)
    ? structuredClone(state.settings.default_seats)
    : state.activeSeats;

  const kept = sourceSeats.filter(
    (s) => s.provider === "manual_relay" || validKeySet.has(`${s.provider}::${s.model}`)
  );

  // If fewer than 2 seats remain, auto-fill from valid models (up to 4 distinct models)
  if (kept.length < 2 && valid.length > 0) {
    const existingKeys = new Set(kept.map((s) => `${s.provider}::${s.model}`));
    for (const m of valid) {
      if (kept.length >= 4) break;
      const k = `${m.provider}::${m.model}`;
      if (!existingKeys.has(k)) {
        kept.push({
          seat_id: `seat_${kept.length + 1}`,
          display_name: m.display_name,
          provider: m.provider,
          model: m.model,
          stance_id: "auto",
          stance_name: "自动分配",
          stance_prompt: "",
          temperature: 0.6,
        });
        existingKeys.add(k);
      }
    }
  }

  state.activeSeats = kept;
  normalizeSeatIds();
}

function normalizeSeatIds() {
  state.activeSeats.forEach((s, idx) => {
    s.seat_id = `seat_${idx + 1}`;
  });
}

/* ==========================================================================
   Theme, Archive Drawer & View Navigation (UI-A2 Top Imperial Plaque)
   ========================================================================== */

const THEME_STORAGE_KEY = "agora_theme_v26";

function initTheme() {
  const saved = localStorage.getItem(THEME_STORAGE_KEY) || "dark";
  applyTheme(saved);
}

function applyTheme(theme) {
  const normalized = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", normalized);
  localStorage.setItem(THEME_STORAGE_KEY, normalized);
  const lbl = el("theme-toggle-label");
  if (lbl) lbl.textContent = normalized === "dark" ? "昼色" : "玄漆";
  tokenCostCtrl?.rerender?.();
}

function setArchiveDrawerOpen(open) {
  const rail = el("archive-rail");
  const backdrop = el("archive-backdrop");
  const toggleBtn = el("btn-toggle-archive");
  if (rail) rail.classList.toggle("open", Boolean(open));
  if (backdrop) backdrop.hidden = !open;
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    toggleBtn.classList.toggle("active", Boolean(open));
  }
}

function syncSubbarVisibility() {
  const subbar = el("workspace-subbar");
  if (!subbar) return;
  const backHidden = el("btn-back-compose")?.hidden ?? true;
  const expHidden = el("topbar-export-actions")?.hidden ?? true;
  subbar.hidden = backHidden && expHidden;
}

function isViewingLive() {
  return Boolean(state.liveRun && state.currentView === "deliberation" && state.viewingLive);
}

function stopCurrentLiveDeliberation() {
  if (state.isRunning && state.abortController) {
    const stopBtn = el("btn-stop-deliberation");
    if (stopBtn) {
      stopBtn.disabled = true;
      stopBtn.innerHTML = `${iconSvg("octagonStop", 14)}<span>正在停止…</span>`;
    }
    const bannerStop = el("btn-banner-stop-live");
    if (bannerStop) {
      bannerStop.disabled = true;
      bannerStop.innerHTML = `${iconSvg("octagonStop", 14)}<span>正在停止…</span>`;
    }
    state.abortController.abort();
  }
}

function switchView(viewName) {
  const isAux = viewName === "settings" || viewName === "usage";
  const wasAux = state.currentView === "settings" || state.currentView === "usage";
  if (isAux && !wasAux) {
    state.lastNonSettingsView = {
      view: state.currentView,
      viewingLive: state.viewingLive,
      sessionId: state.currentSessionId,
    };
  }
  state.currentView = viewName;
  el("compose-view").hidden = viewName !== "compose";
  el("deliberation-view").hidden = viewName !== "deliberation";
  el("settings-view").hidden = viewName !== "settings";
  const usageView = el("usage-view");
  if (usageView) usageView.hidden = viewName !== "usage";
  el("btn-back-compose").hidden = !isAux;
  el("btn-nav-chamber")?.classList.toggle("active", viewName === "compose" || viewName === "deliberation");
  el("btn-open-settings")?.classList.toggle("active", viewName === "settings");
  el("btn-open-usage")?.classList.toggle("active", viewName === "usage");
  if (viewName !== "deliberation") {
    el("topbar-export-actions").hidden = true;
  } else if (state.viewingLive && state.liveRun?.done && state.liveRun?.sessionId) {
    el("topbar-export-actions").hidden = false;
  } else if (!state.viewingLive && state.currentSessionId) {
    el("topbar-export-actions").hidden = false;
  }
  setArchiveDrawerOpen(false);
  syncSubbarVisibility();

  if (viewName === "settings") {
    if (window.location.hash !== "#/settings") {
      history.replaceState(null, "", "#/settings");
    }
  } else if (viewName === "usage") {
    if (window.location.hash !== "#/usage") {
      history.replaceState(null, "", "#/usage");
    }
  } else {
    if (window.location.hash === "#/settings" || window.location.hash === "#/usage") {
      history.replaceState(null, "", "#");
    }
    if (viewName === "compose") {
      syncActiveSeatsWithValidModels(false);
      populateCustomAIProviderSelect();
      renderAIPicker();
    }
  }
  syncLiveNavigationUI();
}

function openUsagePage(force = false) {
  switchView("usage");
  if (!tokenCostCtrl && el("usage-view")) {
    tokenCostCtrl = createTokenCostController(el("usage-view"));
  }
  tokenCostCtrl?.open(force);
}

async function openSettingsPage() {
  switchView("settings");
  try {
    const [subRes] = await Promise.all([
      fetchSubscriptionStatus(),
      toolsCenterCtrl?.refreshData(),
    ]);
    state.subStatus = subRes;
  } catch {
    // Keep cached subStatus
  }
  renderSettingsPage();

  // Quietly auto-discover real models for installed local subscriptions that haven't been fetched yet
  const subs = state.subStatus?.subscriptions || {};
  for (const subId of LOCAL_SUB_IDS) {
    const info = subs[subId];
    if ((info?.installed || info?.bridged) && !(state.liveModelCatalog[subId]?.length > 1)) {
      fetchProviderModels({ provider: subId })
        .then(async (res) => {
          if (res?.ok && Array.isArray(res.models) && res.models.length > 0) {
            state.liveModelCatalog[subId] = res.models;
            state.settings = await fetchSettings();
            hydrateCachedModelsFromSettings();
            if (state.currentView === "settings") {
              renderProviderModelSlot(subId);
            }
          }
        })
        .catch(() => {});
    }
  }
}

function bindStaticEvents() {
  el("btn-theme-toggle")?.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(cur === "dark" ? "light" : "dark");
  });

  el("btn-mobile-rail")?.addEventListener("click", () => {
    setArchiveDrawerOpen(!el("archive-rail")?.classList.contains("open"));
  });

  el("btn-toggle-archive")?.addEventListener("click", () => {
    const isOpen = el("archive-rail")?.classList.contains("open");
    setArchiveDrawerOpen(!isOpen);
  });

  el("btn-close-archive")?.addEventListener("click", () => setArchiveDrawerOpen(false));
  el("archive-backdrop")?.addEventListener("click", () => setArchiveDrawerOpen(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && el("archive-rail")?.classList.contains("open")) {
      setArchiveDrawerOpen(false);
    }
  });

  const navigateToMainChamber = () => {
    if (state.liveRun && state.liveRun.active) {
      returnToLiveRun();
      return;
    }
    if (state.currentView === "settings" || state.currentView === "usage") {
      const prev = state.lastNonSettingsView || { view: "compose", viewingLive: false, sessionId: null };
      if (prev.view === "deliberation" && prev.sessionId) {
        state.viewingLive = false;
        switchView("deliberation");
        renderSessionList();
        return;
      }
    }
    state.viewingLive = false;
    switchView("compose");
    renderSessionList();
  };

  el("btn-nav-chamber")?.addEventListener("click", navigateToMainChamber);
  el("btn-brand-home")?.addEventListener("click", navigateToMainChamber);

  el("btn-new-session")?.addEventListener("click", () => {
    // Never silently abort an active deliberation when switching to Compose!
    state.viewingLive = false;
    state.currentSessionId = null;
    switchView("compose");
    renderSessionList();
  });

  el("btn-open-settings").addEventListener("click", () => openSettingsPage());
  el("btn-open-usage")?.addEventListener("click", () => openUsagePage(false));
  el("kpi-cost-btn")?.addEventListener("click", () => openUsagePage(false));
  el("btn-engine-pill").addEventListener("click", () => openSettingsPage());
  el("btn-goto-settings-inline").addEventListener("click", () => openSettingsPage());
  el("btn-back-compose").addEventListener("click", () => {
    const prev = state.lastNonSettingsView || { view: "compose", viewingLive: false, sessionId: null };
    if (prev.viewingLive && state.liveRun) {
      returnToLiveRun();
      return;
    }
    if (prev.view === "deliberation" && prev.sessionId) {
      state.viewingLive = false;
      switchView("deliberation");
      renderSessionList();
      return;
    }
    state.viewingLive = false;
    switchView("compose");
    renderSessionList();
  });

  const livePillBtn = el("btn-live-run-pill");
  if (livePillBtn) {
    livePillBtn.addEventListener("click", () => returnToLiveRun());
  }
  const bannerReturnBtn = el("btn-banner-return-live");
  if (bannerReturnBtn) {
    bannerReturnBtn.addEventListener("click", () => returnToLiveRun());
  }
  const bannerStopBtn = el("btn-banner-stop-live");
  if (bannerStopBtn) {
    bannerStopBtn.addEventListener("click", () => stopCurrentLiveDeliberation());
  }

  // Collapsible context drawer
  el("btn-toggle-context").addEventListener("click", () => {
    const drawer = el("context-drawer");
    drawer.hidden = !drawer.hidden;
    el("btn-toggle-context").innerHTML = drawer.hidden
      ? `${iconSvg("plus", 13)}<span>补充你的背景、预算或现实限制（强烈推荐，越具体回答越实在）</span>`
      : `${iconSvg("minus", 13)}<span>收起背景与约束条件</span>`;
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

  // Inline temporary custom AI bar (restricted to configured providers + manual_relay)
  el("btn-toggle-custom-ai").addEventListener("click", () => {
    populateCustomAIProviderSelect();
    const bar = el("custom-ai-bar");
    bar.hidden = !bar.hidden;
  });

  el("custom-ai-provider").addEventListener("change", () => {
    const pid = el("custom-ai-provider").value;
    const enabled = getEnabledModelsForProvider(pid);
    el("custom-ai-model").value = enabled[0] || (pid === "manual_relay" ? "ChatGPT / Claude 窗口" : "");
  });

  el("btn-add-custom-ai").addEventListener("click", () => {
    if (state.activeSeats.length >= 6) {
      el("auto-role-hint").textContent = "最多同时选择 6 位 AI 参会。";
      return;
    }
    const provider = el("custom-ai-provider").value;
    const model = el("custom-ai-model").value.trim() || "default";
    const displayName = el("custom-ai-name").value.trim() || formatModelDisplayName(provider, model);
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
    state.selectedRounds = Number(e.target.value) || 1;
  });

  const toolsToggleBtn = el("btn-toggle-tools");
  if (toolsToggleBtn) {
    toolsToggleBtn.addEventListener("click", () => {
      state.enableTools = !state.enableTools;
      syncToolsToggleUI();
    });
  }

  const stopBtn = el("btn-stop-deliberation");
  if (stopBtn) {
    stopBtn.addEventListener("click", () => stopCurrentLiveDeliberation());
  }

  const skipBtn = el("btn-skip-stragglers");
  if (skipBtn) {
    skipBtn.addEventListener("click", async () => {
      const sid = state.liveRun?.sessionId;
      if (!sid) return;
      skipBtn.disabled = true;
      try {
        await skipSessionPhase(sid);
      } catch {
        // Ignore transient UI race
      } finally {
        setTimeout(() => {
          if (skipBtn) skipBtn.disabled = false;
        }, 1200);
      }
    });
  }

  // Deliberation phase inspector tabs
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isViewingLive() && state.liveRun) {
        state.liveRun.activeTab = btn.dataset.tab;
      }
      switchInspectorTab(btn.dataset.tab);
    });
  });

  // Start deliberation submit
  el("deliberation-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.isRunning) {
      syncLiveNavigationUI();
      return;
    }
    const question = el("input-question").value.trim();
    const context = el("input-context").value.trim();
    if (question.length < 2) return;
    if (state.activeSeats.length < 2) {
      el("auto-role-hint").hidden = false;
      el("auto-role-hint").textContent = "请至少选择 2 位有效 AI 参会（可先在设置页激活模型，或点上方加开分身 / 开启演示沙盒）。";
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
      enable_tools: state.enableTools,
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
      el("settings-save-feedback").textContent = "✓ 本机环境扫描完成";
    } finally {
      btn.disabled = false;
      btn.textContent = "重新扫描";
    }
  });

  el("btn-fetch-ollama").addEventListener("click", () => {
    handleFetchModelsForProvider("ollama", el("btn-fetch-ollama"), {
      base_url: el("input-ollama-url").value.trim(),
    });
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
      btn.textContent = "测试";
    }
  });

  el("btn-fetch-custom").addEventListener("click", () => {
    handleFetchModelsForProvider("custom", el("btn-fetch-custom"), {
      base_url: el("input-custom-url").value.trim(),
      api_key: el("input-custom-key").value.trim() || undefined,
    });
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
      btn.textContent = "测试";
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
  ["propose", "critique", "rebuttal", "vote", "tools"].forEach((k) => {
    const p = el(`panel-${k}`);
    if (p) p.hidden = k !== tabKey;
  });
}

/* ==========================================================================
   Engine Status Pill & Valid-Only AI Picker
   ========================================================================== */

function updateEngineStatusPill() {
  const dot = el("engine-status-dot");
  const txt = el("engine-status-text");
  const badge = el("rail-conn-badge");
  const s = state.settings;
  if (!s) return;

  const validModels = getAvailableValidModels();
  const validCount = s.force_demo_mode ? 0 : validModels.length;

  if (badge) {
    badge.textContent = String(validCount);
    badge.classList.toggle("live", validCount > 0 && !s.force_demo_mode);
  }

  if (s.force_demo_mode) {
    dot.classList.remove("live");
    txt.textContent = "演示沙盒模式 · 点此配置";
    return;
  }
  if (validCount > 0) {
    dot.classList.add("live");
    txt.textContent = `已激活 ${validCount} 个可用模型 · 设置`;
  } else {
    const unactivated = getConfiguredButNoActivatedProviders();
    dot.classList.remove("live");
    txt.textContent = unactivated.length > 0
      ? `已连 ${unactivated[0]}，点此激活模型`
      : "未激活模型 · 点此设置";
  }
}

function populateCustomAIProviderSelect() {
  const sel = el("custom-ai-provider");
  if (!sel) return;
  const readyProviders = Object.values(state.catalog.providers || {}).filter((p) => isProviderReady(p.id));
  sel.innerHTML = readyProviders
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(PROVIDER_SHORT_LABELS[p.id] || p.name.split(" (")[0])}</option>`)
    .join("");
  const firstPid = readyProviders[0]?.id;
  if (firstPid) {
    const en = getEnabledModelsForProvider(firstPid);
    el("custom-ai-model").value = en[0] || (firstPid === "manual_relay" ? "网页窗口" : "default");
  }
}

function renderAIPicker() {
  el("btn-role-auto").classList.toggle("active", state.autoAssignRoles);
  el("btn-role-manual").classList.toggle("active", !state.autoAssignRoles);
  el("ai-selected-count").textContent = `已选 ${state.activeSeats.length} 位`;

  const validModels = getAvailableValidModels();
  const chipsContainer = el("ai-picker-chips");
  const emptyBox = el("ai-picker-empty");
  const hint = el("auto-role-hint");
  const manualPanel = el("manual-roles-panel");

  const isDemo = Boolean(state.settings?.force_demo_mode);
  const manualSeats = state.activeSeats.filter((s) => s.provider === "manual_relay");

  // Render chips ONLY for valid & activated models (+ any active clone/manual seats)
  if (validModels.length === 0 && manualSeats.length === 0) {
    chipsContainer.innerHTML = "";
    emptyBox.hidden = false;
    const unactivated = getConfiguredButNoActivatedProviders();
    const msg = unactivated.length > 0
      ? `检测到已配置 <strong>${escapeHtml(unactivated.join("、"))}</strong>，但尚未拉取并勾选激活模型。`
      : "尚未连接或激活任何可用 AI 模型。前往设置填写本地应用路径，或填入 API 密钥并获取激活模型。";

    emptyBox.innerHTML = `
      <span>${msg}</span>
      <div class="ai-empty-actions">
        <button type="button" class="btn-primary" id="btn-empty-goto-settings" style="padding:5px 12px;font-size:12.5px;">前往设置并激活模型</button>
        <button type="button" class="btn-secondary" id="btn-empty-enable-demo">使用演示沙盒体验</button>
        <button type="button" class="btn-secondary" id="btn-empty-add-relay">网页粘贴接力</button>
      </div>
    `;

    el("btn-empty-goto-settings")?.addEventListener("click", () => openSettingsPage());
    el("btn-empty-enable-demo")?.addEventListener("click", async () => {
      state.settings = await saveSettings({ force_demo_mode: true });
      syncActiveSeatsWithValidModels(false);
      updateEngineStatusPill();
      renderAIPicker();
    });
    el("btn-empty-add-relay")?.addEventListener("click", () => {
      state.activeSeats = [
        { seat_id: "seat_1", display_name: "ChatGPT 窗口", provider: "manual_relay", model: "ChatGPT 窗口", stance_id: "auto", stance_name: "自动分配", stance_prompt: "", temperature: 0.6 },
        { seat_id: "seat_2", display_name: "Claude 窗口", provider: "manual_relay", model: "Claude 窗口", stance_id: "auto", stance_name: "自动分配", stance_prompt: "", temperature: 0.65 },
      ];
      renderAIPicker();
      updateEngineStatusPill();
    });

    hint.hidden = true;
    manualPanel.hidden = true;
    return;
  }

  // Render valid model chips
  const selectedCounts = {};
  for (const s of state.activeSeats) {
    const k = `${s.provider}::${s.model}`;
    selectedCounts[k] = (selectedCounts[k] || 0) + 1;
  }

  const chipsHtml = validModels
    .map((m) => {
      const k = `${m.provider}::${m.model}`;
      const cnt = selectedCounts[k] || 0;
      const selected = cnt > 0;
      const multiBadge = cnt > 1 ? ` ×${cnt}` : "";
      return `
        <button
          type="button"
          class="ai-chip ${selected ? "selected" : ""}"
          data-valid-prov="${escapeHtml(m.provider)}"
          data-valid-model="${escapeHtml(m.model)}"
          data-valid-name="${escapeHtml(m.display_name)}"
          title="${escapeHtml(m.provider)} · ${escapeHtml(m.model)}"
        >
          <span class="ai-chip-dot ${isDemo ? "" : "ready"}"></span>
          <span>${escapeHtml(m.display_name)}${multiBadge}</span>
          <span class="ai-chip-sub">${escapeHtml(m.tag)}</span>
        </button>
      `;
    })
    .join("");

  const manualHtml = manualSeats
    .map((s) => `
      <button type="button" class="ai-chip selected" data-remove-seat-id="${escapeHtml(s.seat_id)}" title="点击移除此接力席位">
        <span class="ai-chip-dot ready"></span>
        <span>${escapeHtml(s.display_name)}</span>
        <span class="ai-chip-sub">接力 ✕</span>
      </button>
    `)
    .join("");

  chipsContainer.innerHTML = chipsHtml + manualHtml;

  // Bind valid chip toggle
  chipsContainer.querySelectorAll("[data-valid-prov]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prov = btn.dataset.validProv;
      const mod = btn.dataset.validModel;
      const name = btn.dataset.validName;
      const idx = state.activeSeats.findIndex((s) => s.provider === prov && s.model === mod);
      if (idx !== -1) {
        // Remove all matching instances if user unselects
        const remaining = state.activeSeats.filter((s) => !(s.provider === prov && s.model === mod));
        if (remaining.length < 1 && validModels.length <= 1) return;
        state.activeSeats = remaining;
      } else {
        if (state.activeSeats.length >= 6) {
          hint.hidden = false;
          hint.textContent = "最多同时选择 6 位 AI 参会。";
          return;
        }
        state.activeSeats.push({
          seat_id: `seat_${state.activeSeats.length + 1}`,
          display_name: name,
          provider: prov,
          model: mod,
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

  chipsContainer.querySelectorAll("[data-remove-seat-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = btn.dataset.removeSeatId;
      state.activeSeats = state.activeSeats.filter((s) => s.seat_id !== sid);
      normalizeSeatIds();
      renderAIPicker();
      updateEngineStatusPill();
    });
  });

  // Helper strip when only 1 valid model is available (or active seats < 2)
  if (!isDemo && state.activeSeats.length < 2) {
    emptyBox.hidden = false;
    const onlyModel = validModels[0];
    emptyBox.innerHTML = `
      <span>当前仅选中 ${state.activeSeats.length} 位 AI（至少需 2 席展开博弈）。</span>
      <div class="ai-empty-actions">
        ${onlyModel ? `<button type="button" class="btn-secondary" id="btn-clone-single-model">＋ 用 ${escapeHtml(onlyModel.display_name)} 加开不同视角分身</button>` : ""}
        <button type="button" class="btn-secondary" id="btn-add-relay-seat">＋ 添加网页粘贴接力</button>
        <button type="button" class="btn-secondary" id="btn-helper-goto-settings">激活更多模型 →</button>
      </div>
    `;
    el("btn-clone-single-model")?.addEventListener("click", () => {
      if (!onlyModel) return;
      if (state.activeSeats.length === 0) {
        state.activeSeats.push({
          seat_id: "seat_1",
          display_name: `${onlyModel.display_name} · 视角1`,
          provider: onlyModel.provider,
          model: onlyModel.model,
          stance_id: "auto",
          stance_name: "自动分配",
          stance_prompt: "",
          temperature: 0.6,
        });
      }
      state.activeSeats.push({
        seat_id: `seat_${state.activeSeats.length + 1}`,
        display_name: `${onlyModel.display_name} · 视角${state.activeSeats.length + 1}`,
        provider: onlyModel.provider,
        model: onlyModel.model,
        stance_id: "auto",
        stance_name: "自动分配",
        stance_prompt: "",
        temperature: 0.65,
      });
      normalizeSeatIds();
      renderAIPicker();
    });
    el("btn-add-relay-seat")?.addEventListener("click", () => {
      state.activeSeats.push({
        seat_id: `seat_${state.activeSeats.length + 1}`,
        display_name: "网页窗口接力",
        provider: "manual_relay",
        model: "网页窗口",
        stance_id: "auto",
        stance_name: "自动分配",
        stance_prompt: "",
        temperature: 0.6,
      });
      normalizeSeatIds();
      renderAIPicker();
    });
    el("btn-helper-goto-settings")?.addEventListener("click", () => openSettingsPage());
  } else {
    emptyBox.hidden = true;
  }

  // Auto-role hint or inline manual role selector
  if (state.autoAssignRoles) {
    const names = state.activeSeats.map((s) => s.display_name).join(" · ");
    hint.textContent = state.activeSeats.length >= 2
      ? `参会阵容：${names} — 发起讨论时将根据议题自动分配互补职责。`
      : "";
    hint.hidden = !hint.textContent;
    manualPanel.hidden = true;
  } else {
    hint.hidden = true;
    manualPanel.hidden = state.activeSeats.length === 0;
    renderManualRoleRows();
  }
}

function renderManualRoleRows() {
  const stances = Object.values(state.catalog.stances || {});
  el("manual-roles-panel").innerHTML = state.activeSeats
    .map((s, idx) => {
      const stanceOpts = [
        `<option value="auto" ${!s.stance_id || s.stance_id === "auto" ? "selected" : ""}>自动分配职责</option>`,
        ...stances.map(
          (st) => `<option value="${escapeHtml(st.id)}" ${st.id === s.stance_id ? "selected" : ""}>${escapeHtml(st.name)}</option>`
        ),
      ].join("");

      return `
        <div class="manual-role-row" data-mr-idx="${idx}">
          <span style="font-weight:600;font-size:12.5px;">${escapeHtml(s.display_name)}</span>
          <input type="text" data-mr-field="model" value="${escapeHtml(s.model)}" placeholder="模型 ID" />
          <select data-mr-field="stance_id">${stanceOpts}</select>
          <button type="button" class="btn-secondary" data-mr-remove="${idx}" style="padding:4px 8px;font-size:11.5px;">移除</button>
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
        el("btn-toggle-context").innerHTML = `${iconSvg("minus", 13)}<span>收起背景与约束条件</span>`;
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
  const liveRun = state.liveRun && state.liveRun.active ? state.liveRun : null;
  const filteredHistory = state.sessionsList.filter(
    (s) => !liveRun || s.session_id !== liveRun.sessionId
  );

  // Sync Top Imperial Plaque archive badge & live indicator
  const archBadge = el("archive-count-badge");
  if (archBadge) {
    const totalCount = filteredHistory.length + (liveRun ? 1 : 0);
    archBadge.textContent = String(totalCount);
    archBadge.classList.toggle("live", Boolean(liveRun));
  }
  const archLiveDot = el("archive-live-dot");
  if (archLiveDot) archLiveDot.hidden = !liveRun;

  let html = "";
  if (liveRun) {
    const prog = computeLiveProgress(liveRun);
    const liveActiveCls = isViewingLive() ? "active" : "";
    const shortTitle = liveRun.question.length > 34 ? liveRun.question.slice(0, 34) + "…" : liveRun.question;
    html += `
      <div class="session-item live-running ${liveActiveCls}" data-sid="__live_run__" role="button" tabindex="0">
        <div class="session-item-title-row">
          <span class="live-pulse-dot"></span>
          <div class="session-item-title">${escapeHtml(shortTitle)}</div>
        </div>
        <div id="sidebar-live-meta" class="session-item-meta">
          <span>${escapeHtml(prog.shortStatus)}</span>
          <span>·</span>
          <span>${prog.pct}%</span>
          <span>·</span>
          <span>${liveRun.elapsedSec.toFixed(1)}s</span>
        </div>
        <div class="session-mini-progress-track">
          <div id="sidebar-live-bar" class="session-mini-progress-fill" style="width:${prog.pct}%"></div>
        </div>
      </div>
    `;
  }

  if (!filteredHistory.length && !liveRun) {
    nav.innerHTML = `<div style="padding:12px 8px;font-size:12px;color:var(--ink-muted);">暂无历史决策记录。</div>`;
    return;
  }

  html += filteredHistory
    .map((s) => {
      const activeCls =
        !state.viewingLive && s.session_id === state.currentSessionId && state.currentView === "deliberation"
          ? "active"
          : "";
      const modeTag = MODE_NAMES[s.mode] || s.mode;
      const statusSuffix =
        s.status === "cancelled"
          ? "已停止"
          : s.status === "error"
            ? "调用失败"
            : `排序一致 ${s.consensus_index || 0}%`;
      const cur = tokenCostCtrl ? tokenCostCtrl.getCurrency() : getPreferredCurrency();
      const costHint =
        s.live_mode && s.total_tokens > 0
          ? `<span>·</span><span class="session-cost-chip">${escapeHtml(formatCompactTokens(s.total_tokens))}</span>` +
            (s.estimated_cost_usd > 0
              ? `<span class="session-cost-val">${escapeHtml(formatMoney(s.estimated_cost_usd, cur, s.estimated_cost_usd > 0 && s.estimated_cost_cny > 0 ? s.estimated_cost_cny / s.estimated_cost_usd : 7.1))}</span>`
              : "")
          : "";
      return `
        <div class="session-item ${activeCls}" data-sid="${escapeHtml(s.session_id)}" role="button" tabindex="0">
          <div class="session-item-title">${escapeHtml(s.title)}</div>
          <div class="session-item-meta">
            <span>${escapeHtml(modeTag)}</span>
            <span>·</span>
            <span>${escapeHtml(statusSuffix)}</span>
            ${costHint}
          </div>
          <button type="button" class="session-delete-btn" data-del="${escapeHtml(s.session_id)}" title="删除此档案">${iconSvg("close", 13)}</button>
        </div>
      `;
    })
    .join("");

  nav.innerHTML = html;

  nav.querySelectorAll("[data-sid]").forEach((item) => {
    item.addEventListener("click", async (e) => {
      if (e.target.closest("[data-del]")) return;
      const sid = item.dataset.sid;
      setArchiveDrawerOpen(false);
      if (sid === "__live_run__" || (state.liveRun && state.liveRun.active && sid === state.liveRun.sessionId)) {
        returnToLiveRun();
        return;
      }
      await loadHistoricalSession(sid);
    });
  });

  nav.querySelectorAll("[data-del]").forEach((delBtn) => {
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const sid = delBtn.dataset.del;
      await removeSession(sid);
      if (!state.viewingLive && state.currentSessionId === sid) {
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
  const noteNode = el("phase-status-note");
  if (noteNode) {
    noteNode.hidden = true;
    noteNode.classList.remove("warn");
    noteNode.textContent = "";
  }
  el("dossier-container").hidden = true;
  const sealNode = el("dossier-imperial-seal");
  if (sealNode) sealNode.hidden = true;
  el("dossier-kpis").hidden = true;
  const costBtn = el("kpi-cost-btn");
  if (costBtn) costBtn.hidden = true;
  el("dossier-markdown").innerHTML = "";
  el("telemetry-section").hidden = true;
  el("followup-form").hidden = true;
  el("topbar-export-actions").hidden = true;
  syncSubbarVisibility();

  el("panel-propose").innerHTML = "";
  el("panel-critique").innerHTML = "";
  el("panel-rebuttal").innerHTML = "";
  el("panel-vote").innerHTML = "";
  if (el("panel-tools")) el("panel-tools").innerHTML = renderToolCallsPanelHTML([]);
  el("count-propose").textContent = "0";
  el("count-critique").textContent = "0";
  el("count-rebuttal").textContent = "0";
  el("count-vote").textContent = "0";
  if (el("count-tools")) el("count-tools").textContent = "0";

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
  if (!bar) return;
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

  bar.innerHTML = nodesHtml;
}

function createLiveRunState(question, context, mode, autoAssignRoles, defaultPhases) {
  return {
    active: true,
    sessionId: null,
    question,
    context: context || "",
    mode: mode || "deep_debate",
    liveMode: true,
    rolesAutoAssigned: Boolean(autoAssignRoles),
    toolsEnabled: false,
    availableTools: [],
    toolCalls: [],
    phases: [...defaultPhases],
    currentPhase: "assign_roles",
    phaseEnteredAtMs: performance.now(),
    startedAtMs: performance.now(),
    elapsedSec: 0,
    progressPct: 3,
    statusText: "正在初始化参会 AI 并准备讨论…",
    statusWarn: false,
    seats: [],
    proposalsBySeat: {}, // seat_id -> { seat_id, display_name, ..., content, streamText, ready, failed, error }
    proposalOrder: [],
    reviewsBySeat: {}, // reviewer_seat_id -> review
    reviewSeatOrder: [],
    rebuttalRounds: [], // [{ round_num, seats, turnsBySeat }]
    votesBySeat: {},
    voteSeatOrder: [],
    scoreboard: null,
    scoreboardStage: "",
    convergenceCurve: [],
    synthesis: { started: false, arbiter_name: "", content: "", streamText: "", ready: false, failed: false },
    relays: {},
    activeTab: "propose",
    done: false,
    aborted: false,
    errorText: "",
    finalMetrics: null,
    finalConsensus: null,
    finalKendall: null,
  };
}

function computeLiveProgress(run) {
  if (!run) {
    return { pct: 0, label: "准备中…", shortStatus: "准备中", stateKind: "running" };
  }
  if (run.done) {
    return {
      pct: 100,
      label: "✓ 讨论已完成",
      shortStatus: "已完成",
      stateKind: "done",
    };
  }
  if (run.aborted) {
    return {
      pct: Math.max(5, Math.min(99, Math.round(run.progressPct || 10))),
      label: "■ 讨论已手动停止",
      shortStatus: "已停止",
      stateKind: "aborted",
    };
  }
  if (run.errorText) {
    return {
      pct: Math.max(5, Math.min(99, Math.round(run.progressPct || 10))),
      label: "✕ 执行中断",
      shortStatus: "已中断",
      stateKind: "aborted",
    };
  }

  const isFast = run.mode === "fast_council";
  const ranges = isFast
    ? { assign_roles: [0, 6], fact_check: [6, 13], propose: [13, 50], critique: [50, 80], synthesize: [80, 98] }
    : { assign_roles: [0, 5], fact_check: [5, 11], propose: [11, 34], critique: [34, 55], rebuttal: [55, 76], vote: [76, 89], synthesize: [89, 98] };

  const phase = run.currentPhase || "assign_roles";
  const [start, end] = ranges[phase] || [0, 10];
  const span = end - start;
  const phaseSec = Math.max(0, (performance.now() - (run.phaseEnteredAtMs || run.startedAtMs)) / 1000);

  let doneCount = 0;
  let totalCount = Math.max(1, run.seats.length || 3);
  let label = "准备中 · 正在初始化…";
  let shortStatus = "准备中";
  const totalPhases = run.phases.length;
  const pIdx = run.phases.indexOf(phase);
  const pPrefix = pIdx >= 0 ? `阶段 ${pIdx + 1}/${totalPhases} · ` : "";

  if (phase === "assign_roles") {
    const crawl = Math.min(0.85, 1 - Math.exp(-phaseSec / 10));
    const pct = Math.max(run.progressPct, Math.min(end, Math.round(start + span * crawl)));
    run.progressPct = pct;
    return {
      pct,
      label: "准备中 · 正在根据你的问题自动分配讨论视角…",
      shortStatus: "分配视角",
      stateKind: "running",
    };
  }

  if (phase === "propose") {
    totalCount = Math.max(1, run.proposalOrder.length || run.seats.length || 3);
    doneCount = run.proposalOrder.filter((sid) => run.proposalsBySeat[sid]?.ready).length;
    label = `${pPrefix}独立发表观点（已完成 ${doneCount}/${totalCount} 位 AI）`;
    shortStatus = `独立观点 ${doneCount}/${totalCount}`;
  } else if (phase === "critique") {
    totalCount = Math.max(1, run.reviewSeatOrder.length || run.seats.length || 3);
    doneCount = run.reviewSeatOrder.filter((sid) => Boolean(run.reviewsBySeat[sid])).length;
    label = `${pPrefix}匿名互评与挑刺（已完成 ${doneCount}/${totalCount} 位 AI）`;
    shortStatus = `匿名互评 ${doneCount}/${totalCount}`;
  } else if (phase === "rebuttal") {
    const latestR = run.rebuttalRounds[run.rebuttalRounds.length - 1];
    totalCount = Math.max(1, latestR?.seats?.length || run.seats.length || 3);
    doneCount = latestR ? Object.keys(latestR.turnsBySeat || {}).length : 0;
    const rLabel = latestR ? `第 ${latestR.round_num} 轮` : "";
    label = `${pPrefix}${rLabel}正面回应与修正（已完成 ${doneCount}/${totalCount} 位 AI）`;
    shortStatus = `回应修正 ${doneCount}/${totalCount}`;
  } else if (phase === "vote") {
    totalCount = Math.max(1, run.voteSeatOrder.length || run.seats.length || 3);
    doneCount = run.voteSeatOrder.filter((sid) => Boolean(run.votesBySeat[sid])).length;
    label = `${pPrefix}终局排序投票（已完成 ${doneCount}/${totalCount} 位 AI）`;
    shortStatus = `终局投票 ${doneCount}/${totalCount}`;
  } else if (phase === "synthesize") {
    totalCount = 1;
    doneCount = run.synthesis.ready ? 1 : 0;
    label = `${pPrefix}正在综合各位 AI 的观点与分歧，生成最终建议…`;
    shortStatus = "综合结论中";
  }

  const exactFrac = Math.min(1, doneCount / totalCount);
  const remainingFrac = Math.max(0, 1 - exactFrac);
  const perSeatSlice = Math.min(remainingFrac, 1 / totalCount);
  const timeCrawl = perSeatSlice * 0.72 * (1 - Math.exp(-phaseSec / 28));
  const rawPct = Math.min(end, Math.round(start + span * (exactFrac + timeCrawl)));
  const pct = Math.max(run.progressPct, rawPct);
  run.progressPct = pct;

  return { pct, label, shortStatus, stateKind: "running" };
}

function updateProgressPanelDOM({ pct, label, elapsedText, phases, currentPhase, stateKind }) {
  const fill = el("delib-progress-fill");
  const bar = el("delib-progress-bar");
  const pctNode = el("delib-progress-pct");
  const labelNode = el("delib-progress-label");
  const dot = el("delib-live-dot");
  const timer = el("live-elapsed-timer");

  const safePct = Math.max(0, Math.min(100, Math.round(pct)));
  if (fill) {
    fill.style.width = `${safePct}%`;
    fill.classList.toggle("running", stateKind === "running");
    fill.classList.toggle("aborted", stateKind === "aborted");
  }
  if (bar) bar.setAttribute("aria-valuenow", String(safePct));
  if (pctNode) pctNode.textContent = `${safePct}%`;
  if (labelNode && label) labelNode.textContent = label;
  if (dot) {
    dot.classList.toggle("done", stateKind === "done");
    dot.classList.toggle("warn", stateKind === "aborted");
  }
  if (timer && elapsedText) timer.textContent = elapsedText;
  if (phases && phases.length) {
    renderPhaseStepper(phases, currentPhase, stateKind === "done");
  }
}

function syncLiveNavigationUI() {
  const run = state.liveRun;
  const active = Boolean(run && run.active);
  const viewing = isViewingLive();
  const prog = active ? computeLiveProgress(run) : null;

  // Topbar return pill: visible whenever running AND user is on another view/session
  const pill = el("btn-live-run-pill");
  if (pill) {
    pill.hidden = !(active && !viewing);
    if (active && !viewing && prog) {
      const txt = el("live-run-pill-text");
      if (txt) txt.textContent = `讨论进行中 · ${prog.shortStatus} (${prog.pct}%) · ${run.elapsedSec.toFixed(0)}s`;
    }
  }

  // Compose background banner
  const banner = el("compose-live-banner");
  if (banner) {
    banner.hidden = !(active && state.currentView === "compose");
    if (active && prog) {
      const bTxt = el("compose-live-banner-text");
      if (bTxt) {
        const shortQ = run.question.length > 26 ? run.question.slice(0, 26) + "…" : run.question;
        bTxt.textContent = `后台讨论进行中：「${shortQ}」 · ${prog.shortStatus} (${prog.pct}%)`;
      }
      const bStop = el("btn-banner-stop-live");
      if (bStop && !bStop.disabled) bStop.innerHTML = `${iconSvg("octagonStop", 14)}<span>停止讨论</span>`;
    }
  }

  // Topbar stop & skip-stragglers buttons
  const stopBtn = el("btn-stop-deliberation");
  if (stopBtn) {
    stopBtn.hidden = !active;
    if (!active) {
      stopBtn.disabled = false;
      stopBtn.innerHTML = `${iconSvg("octagonStop", 14)}<span>停止讨论</span>`;
    }
  }
  const skipBtn = el("btn-skip-stragglers");
  if (skipBtn) {
    const pp = active ? run?.phaseProgress : null;
    const canShowSkip = Boolean(active && run?.sessionId && pp?.can_skip && (pp.pending_seats?.length || 0) > 0);
    skipBtn.hidden = !canShowSkip;
    if (canShowSkip) {
      const lbl = el("btn-skip-stragglers-label");
      if (lbl) lbl.textContent = `跳过慢席 (${pp.pending_seats.length}未完)`;
    }
  }

  // Start button disabled while a live run is active
  const startBtn = el("btn-start-deliberation");
  if (startBtn) startBtn.disabled = active;

  // Dynamic Settings / Usage back button text
  const backBtn = el("btn-back-compose");
  if (backBtn && (state.currentView === "settings" || state.currentView === "usage")) {
    const prev = state.lastNonSettingsView || {};
    const labelText = active && prev.viewingLive
      ? "返回正在进行的讨论"
      : prev.view === "deliberation" && prev.sessionId
        ? "返回讨论详情"
        : "返回议事台";
    backBtn.innerHTML = `${iconSvg("arrowLeft", 14)}<span>${labelText}</span>`;
  }

  // Lightweight in-place update of sidebar live card meta & mini bar
  if (active && prog) {
    const sbMeta = el("sidebar-live-meta");
    if (sbMeta) {
      sbMeta.innerHTML = `<span>${escapeHtml(prog.shortStatus)}</span><span>·</span><span>${prog.pct}%</span><span>·</span><span>${run.elapsedSec.toFixed(1)}s</span>`;
    }
    const sbBar = el("sidebar-live-bar");
    if (sbBar) sbBar.style.width = `${prog.pct}%`;
  }
}

function startElapsedTimer() {
  stopElapsedTimer();
  state.startTimeMs = performance.now();
  state.timerHandle = setInterval(() => {
    const run = state.liveRun;
    if (!run || !run.active) return;
    run.elapsedSec = (performance.now() - run.startedAtMs) / 1000;
    const prog = computeLiveProgress(run);
    if (isViewingLive()) {
      updateProgressPanelDOM({
        pct: prog.pct,
        label: prog.label,
        elapsedText: `${run.elapsedSec.toFixed(1)}s`,
        stateKind: prog.stateKind,
      });
    }
    syncLiveNavigationUI();
  }, 250);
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
  if (el(`relay-card-${relay.relay_id}`)) return;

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

function setPhaseStatusNote(text, isWarn = false) {
  const node = el("phase-status-note");
  if (!node) return;
  if (!text) {
    node.hidden = true;
    node.textContent = "";
    node.classList.remove("warn");
    return;
  }
  node.hidden = false;
  node.classList.toggle("warn", Boolean(isWarn));
  node.textContent = text;
}

function setRunningUI(running) {
  state.isRunning = running;
  syncLiveNavigationUI();
}

function buildProposalCardHTML(p, isWaiting = false) {
  const cardCls = p.failed ? "delib-card delib-card-error" : "delib-card";
  let bodyHtml = "";
  if (p.failed) {
    bodyHtml = `<div class="delib-error-box"><strong>模型调用失败（未计入本轮讨论）：</strong>${escapeHtml(p.error || "未返回有效内容")}</div>`;
  } else if (p.ready) {
    bodyHtml = renderMarkdown(p.content || "");
  } else if (p.streamText) {
    bodyHtml = renderMarkdown(p.streamText);
  } else {
    bodyHtml = isWaiting ? "等待开始思考…" : "正在独立思考与组织观点…";
  }
  const cursorCls = !p.ready && !p.failed ? "streaming-cursor" : "";
  const toolBadges = renderToolTraceBadgesHTML(p.tool_calls || []);
  return `
    <div id="prop-card-${escapeHtml(p.seat_id)}" class="${cardCls}">
      <div class="delib-card-head">
        <div>
          <strong>${escapeHtml(p.display_name)}</strong>
          <div id="prop-stance-${escapeHtml(p.seat_id)}" style="font-size:12px;color:var(--accent-primary);">
            ${escapeHtml(p.stance_name || "")} ${p.routed_note ? `· <span style="color:var(--ink-muted);">${escapeHtml(p.routed_note)}</span>` : ""}
          </div>
        </div>
        <span class="alias-pill">方案 ${escapeHtml(p.alias || "")}</span>
      </div>
      <div id="prop-tools-${escapeHtml(p.seat_id)}">${toolBadges}</div>
      <div id="prop-body-${escapeHtml(p.seat_id)}" class="md-prose ${cursorCls}">${bodyHtml}</div>
    </div>
  `;
}

function hydrateLiveRunDOM(run) {
  if (!run) return;
  resetDeliberationDOM(run.question, run.context, run.mode);
  const engineBadge = run.liveMode ? "真实模型讨论" : "离线演示沙盒";
  const roleBadge = run.rolesAutoAssigned ? `<span class="alias-pill">${iconSvg("tally", 12)} 自动分配视角</span>` : "";
  const toolsBadge = run.toolsEnabled
    ? `<span class="alias-pill">${iconSvg("wrench", 12)} 工具查证 (${(run.availableTools || []).length})</span>`
    : "";
  el("active-session-meta").innerHTML = `
    <span class="alias-pill">${escapeHtml(MODE_NAMES[run.mode] || run.mode)}</span>
    <span class="alias-pill">${escapeHtml(engineBadge)}</span>
    ${roleBadge}
    ${toolsBadge}
  `;
  renderAssignedRosterStrip(run.seats || []);

  // Manual relays
  for (const rel of Object.values(run.relays || {})) {
    appendManualRelayCard(rel);
  }

  // Progress panel & stepper
  const prog = computeLiveProgress(run);
  const elapsedStr = run.done && typeof run.finalMetrics?.duration_sec === "number"
    ? `总耗时 ${run.finalMetrics.duration_sec.toFixed(1)}s`
    : `${run.elapsedSec.toFixed(1)}s`;
  updateProgressPanelDOM({
    pct: prog.pct,
    label: prog.label,
    elapsedText: elapsedStr,
    phases: run.phases,
    currentPhase: run.currentPhase === "assign_roles" ? run.phases[0] : run.currentPhase,
    stateKind: prog.stateKind,
  });
  setPhaseStatusNote(run.statusText, run.statusWarn);

  // Phase 1 proposals
  const propHtml = run.proposalOrder
    .map((sid) => run.proposalsBySeat[sid])
    .filter(Boolean)
    .map((p) => buildProposalCardHTML(p, run.currentPhase === "assign_roles"))
    .join("");
  el("panel-propose").innerHTML = propHtml;
  const doneProps = run.proposalOrder.filter((sid) => run.proposalsBySeat[sid]?.ready).length;
  el("count-propose").textContent = String(doneProps);

  // Phase 2 reviews
  const revHtml = run.reviewSeatOrder
    .map((sid) => {
      const rev = run.reviewsBySeat[sid];
      if (rev) return buildReviewCardHTML(rev);
      const seat = run.seats.find((s) => s.seat_id === sid) || { seat_id: sid, display_name: sid };
      return `
        <div id="crit-wait-${escapeHtml(seat.seat_id)}" class="delib-card delib-card-waiting">
          <div class="delib-card-head">
            <strong>评审席 · ${escapeHtml(seat.display_name)}</strong>
            <span class="alias-pill">评审中…</span>
          </div>
          <div style="font-size:13px;color:var(--ink-muted);">正在匿名审阅各方观点并挑出盲点…</div>
        </div>
      `;
    })
    .join("");
  el("panel-critique").innerHTML = revHtml;
  el("count-critique").textContent = String(Object.keys(run.reviewsBySeat).length);

  // Phase 3 rebuttals
  let rebCount = 0;
  el("panel-rebuttal").innerHTML = run.rebuttalRounds
    .map((rr) => {
      const cardsHtml = (rr.seats || [])
        .map((seat) => {
          const turn = rr.turnsBySeat?.[seat.seat_id];
          if (turn) {
            rebCount++;
            return buildRebuttalCardHTML(turn);
          }
          return `
            <div id="reb-wait-${rr.round_num}-${escapeHtml(seat.seat_id)}" class="delib-card delib-card-waiting">
              <div class="delib-card-head">
                <strong>${escapeHtml(seat.display_name)}（方案 ${escapeHtml(seat.alias)}）</strong>
                <span class="alias-pill">回应中…</span>
              </div>
              <div style="font-size:13px;color:var(--ink-muted);">正在回应他人质疑并修正观点…</div>
            </div>
          `;
        })
        .join("");
      return `
        <div id="rebuttal-round-box-${rr.round_num}">
          <div class="section-caption" style="margin-bottom:8px;">第 ${rr.round_num} 轮正面回应与观点修正</div>
          <div id="rebuttal-grid-${rr.round_num}" class="proposals-grid">${cardsHtml}</div>
        </div>
      `;
    })
    .join("");
  el("count-rebuttal").textContent = String(rebCount);

  // Phase 4 votes
  const voteHtml = run.voteSeatOrder
    .map((sid) => {
      const v = run.votesBySeat[sid];
      if (v) return buildVoteCardHTML(v);
      const seat = run.seats.find((s) => s.seat_id === sid) || { seat_id: sid, display_name: sid };
      return `
        <div id="vote-wait-${escapeHtml(seat.seat_id)}" class="delib-card delib-card-waiting">
          <div class="delib-card-head">
            <strong>评委 · ${escapeHtml(seat.display_name)}</strong>
            <span class="alias-pill">投票中…</span>
          </div>
          <div style="font-size:13px;color:var(--ink-muted);">正在比较终版方案并给出排序票…</div>
        </div>
      `;
    })
    .join("");
  el("panel-vote").innerHTML = voteHtml;
  el("count-vote").textContent = String(Object.keys(run.votesBySeat).length);

  // Phase 5 tool verification audit log
  if (el("panel-tools")) el("panel-tools").innerHTML = renderToolCallsPanelHTML(run.toolCalls || []);
  if (el("count-tools")) el("count-tools").textContent = String((run.toolCalls || []).length);

  // Scoreboard & Telemetry
  state.convergenceCurve = [...(run.convergenceCurve || [])];
  if (run.scoreboard) {
    state.latestScoreboard = run.scoreboard;
    renderTelemetryPanels(run.scoreboard, run.scoreboardStage || "盲评初筛");
  }

  // Synthesis / Error
  if (run.errorText) {
    el("dossier-container").hidden = false;
    el("dossier-markdown").classList.remove("streaming-cursor");
    el("dossier-markdown").innerHTML = `<div class="delib-error-box">执行中断：${escapeHtml(run.errorText)}</div>`;
  } else if (run.synthesis.started || run.synthesis.ready) {
    el("dossier-container").hidden = false;
    const sealNode = el("dossier-imperial-seal");
    if (sealNode) sealNode.hidden = !(run.synthesis.ready && !run.synthesis.failed);
    el("dossier-arbiter-title").textContent = run.synthesis.ready
      ? (run.synthesis.arbiter_name || "综合决策建议")
      : "正在综合各位 AI 的观点、分歧与风险…";
    el("dossier-markdown").classList.toggle("streaming-cursor", !run.synthesis.ready);
    const synBody = run.synthesis.ready ? run.synthesis.content : run.synthesis.streamText;
    el("dossier-markdown").innerHTML = synBody
      ? renderMarkdown(synBody)
      : `<p style="color:var(--ink-muted);">正在整理最终结论与可执行建议，请稍候…</p>`;
  }

  switchInspectorTab(run.activeTab || "propose");
  if (run.liveMetrics || run.finalMetrics) {
    renderSessionCostBadge(run.finalMetrics || run.liveMetrics, run.liveMode);
  }
  if (run.done && run.sessionId) {
    enablePostSessionActions(run.sessionId, run.finalConsensus, run.finalKendall, run.finalMetrics);
  }
}

function returnToLiveRun() {
  if (!state.liveRun) return;
  state.viewingLive = true;
  state.currentSessionId = state.liveRun.sessionId;
  hydrateLiveRunDOM(state.liveRun);
  renderSessionList();
  syncLiveNavigationUI();
}

async function runStreamPipeline(url, payload, question, context, mode, autoAssignRoles) {
  const defaultPhases =
    mode === "fast_council"
      ? ["propose", "critique", "synthesize"]
      : ["propose", "critique", "rebuttal", "vote", "synthesize"];

  state.liveRun = createLiveRunState(question, context, mode, autoAssignRoles, defaultPhases);
  state.viewingLive = true;
  state.currentSessionId = null;
  state.abortController = new AbortController();

  setRunningUI(true);
  hydrateLiveRunDOM(state.liveRun);
  renderSessionList();
  startElapsedTimer();

  try {
    await streamSSEPost(
      url,
      payload,
      (evt) => {
        handleStreamEvent(evt);
      },
      state.abortController.signal
    );
  } catch (err) {
    const run = state.liveRun;
    if (run) {
      if (err.name === "AbortError") {
        run.aborted = true;
        run.statusText = "讨论已手动停止，已保留停止前的真实内容。";
        run.statusWarn = true;
      } else {
        run.errorText = err.message || String(err);
      }
      if (isViewingLive()) hydrateLiveRunDOM(run);
    }
  } finally {
    if (state.liveRun) {
      state.liveRun.active = false;
      state.liveRun.elapsedSec = (performance.now() - state.liveRun.startedAtMs) / 1000;
    }
    setRunningUI(false);
    stopElapsedTimer(state.liveRun?.finalMetrics?.duration_sec);
    await refreshSessionsList();
    syncLiveNavigationUI();
  }
}

async function launchDeliberation(payload) {
  await runStreamPipeline(
    "/api/deliberate/stream",
    payload,
    payload.question,
    payload.context,
    payload.mode,
    payload.auto_assign_roles
  );
}

async function launchFollowUp(parentSessionId, constraint) {
  await runStreamPipeline(
    `/api/sessions/${encodeURIComponent(parentSessionId)}/followup/stream`,
    { constraint, mode: "deep_debate", rebuttal_rounds: 1, enable_tools: state.enableTools },
    `【补充条件再讨论】${constraint}`,
    `延续前序讨论 ${parentSessionId}`,
    "deep_debate",
    false
  );
}

function handleStreamEvent(evt) {
  const run = state.liveRun;
  if (!run) return;
  const live = isViewingLive();

  switch (evt.type) {
    case "session_init": {
      run.sessionId = evt.session_id;
      run.liveMode = Boolean(evt.live_mode);
      run.rolesAutoAssigned = Boolean(evt.roles_auto_assigned);
      run.toolsEnabled = Boolean(evt.tools_enabled);
      run.availableTools = evt.available_tools || [];
      run.phases = evt.phases || run.phases;
      run.seats = evt.seats || [];
      run.proposalOrder = run.seats.map((s) => s.seat_id);
      for (const s of run.seats) {
        run.proposalsBySeat[s.seat_id] = {
          ...s,
          content: "",
          streamText: "",
          tool_calls: [],
          ready: false,
          failed: false,
          error: "",
        };
      }
      if (live) {
        state.currentSessionId = evt.session_id;
        hydrateLiveRunDOM(run);
      }
      refreshSessionsList().catch(() => {});
      syncLiveNavigationUI();
      return;
    }

    case "tool_call": {
      const rec = {
        call_id: evt.call_id || `tc_${Date.now()}`,
        phase: evt.phase || "propose",
        seat_id: evt.seat_id || "",
        seat_name: evt.seat_name || evt.seat_id || "",
        tool_name: evt.tool_name || "",
        arguments: evt.arguments || {},
        pending: true,
        ok: true,
        output: "",
        latency_ms: 0,
      };
      run.toolCalls.push(rec);
      const seatEntry = run.proposalsBySeat[rec.seat_id];
      if (seatEntry && rec.phase === "propose") {
        seatEntry.tool_calls = [...(seatEntry.tool_calls || []), rec];
      }
      if (live) {
        if (el("count-tools")) el("count-tools").textContent = String(run.toolCalls.length);
        if (el("panel-tools")) el("panel-tools").innerHTML = renderToolCallsPanelHTML(run.toolCalls);
        const slot = el(`prop-tools-${rec.seat_id}`);
        if (slot && seatEntry) slot.innerHTML = renderToolTraceBadgesHTML(seatEntry.tool_calls);
      }
      return;
    }

    case "tool_result": {
      const idx = run.toolCalls.findIndex(
        (t) => t.call_id && t.call_id === evt.call_id && t.seat_id === evt.seat_id
      );
      const updated = {
        call_id: evt.call_id || "",
        phase: evt.phase || "propose",
        seat_id: evt.seat_id || "",
        seat_name: evt.seat_name || evt.seat_id || "",
        tool_name: evt.tool_name || "",
        arguments: evt.arguments || {},
        pending: false,
        ok: evt.ok !== false,
        output: evt.output || "",
        latency_ms: evt.latency_ms || 0,
      };
      if (idx >= 0) run.toolCalls[idx] = updated;
      else run.toolCalls.push(updated);

      const seatEntry = run.proposalsBySeat[updated.seat_id];
      if (seatEntry && updated.phase === "propose") {
        const list = [...(seatEntry.tool_calls || [])];
        const sIdx = list.findIndex((t) => t.call_id === updated.call_id);
        if (sIdx >= 0) list[sIdx] = updated;
        else list.push(updated);
        seatEntry.tool_calls = list;
      }
      if (live) {
        if (el("count-tools")) el("count-tools").textContent = String(run.toolCalls.length);
        if (el("panel-tools")) el("panel-tools").innerHTML = renderToolCallsPanelHTML(run.toolCalls);
        const slot = el(`prop-tools-${updated.seat_id}`);
        if (slot && seatEntry) slot.innerHTML = renderToolTraceBadgesHTML(seatEntry.tool_calls);
      }
      return;
    }

    case "roles_assigned": {
      const seats = evt.seats || [];
      run.seats = seats;
      for (const s of seats) {
        if (run.proposalsBySeat[s.seat_id]) {
          run.proposalsBySeat[s.seat_id].stance_name = s.stance_name;
          run.proposalsBySeat[s.seat_id].role_reason = s.role_reason;
          run.proposalsBySeat[s.seat_id].routed_note = s.routed_note;
        }
      }
      if (live) {
        renderAssignedRosterStrip(seats);
        for (const s of seats) {
          const stNode = el(`prop-stance-${s.seat_id}`);
          if (stNode) {
            stNode.innerHTML = `${escapeHtml(s.stance_name)} ${s.routed_note ? `· <span style="color:var(--ink-muted);">${escapeHtml(s.routed_note)}</span>` : ""}`;
          }
        }
      }
      return;
    }

    case "manual_relay_needed": {
      if (evt.relay?.relay_id) run.relays[evt.relay.relay_id] = evt.relay;
      if (live) appendManualRelayCard(evt.relay);
      return;
    }

    case "manual_relay_done": {
      delete run.relays[evt.relay_id];
      if (live) removeManualRelayCard(evt.relay_id);
      return;
    }

    case "phase_start": {
      run.currentPhase = evt.phase;
      run.phaseEnteredAtMs = performance.now();
      run.phaseProgress = null;
      if (evt.phase === "assign_roles" || evt.phase === "fact_check") {
        run.statusText = evt.subtitle || "正在准备议事背景与分析视角…";
        run.statusWarn = false;
      } else {
        run.statusText = `${evt.title || PHASE_LABELS[evt.phase] || evt.phase}：${evt.subtitle || "正在进行中…"}`;
        run.statusWarn = false;
      }

      if (evt.phase === "propose") {
        run.activeTab = "propose";
      } else if (evt.phase === "critique") {
        run.activeTab = "critique";
        run.reviewSeatOrder = (evt.seats || run.seats || []).map((s) => s.seat_id);
      } else if (evt.phase === "rebuttal") {
        run.activeTab = "rebuttal";
      } else if (evt.phase === "vote") {
        run.activeTab = "vote";
        run.voteSeatOrder = (evt.seats || run.seats || []).map((s) => s.seat_id);
      } else if (evt.phase === "synthesize") {
        run.synthesis.started = true;
      }

      const prog = computeLiveProgress(run);
      if (live) {
        updateProgressPanelDOM({
          pct: prog.pct,
          label: prog.label,
          elapsedText: `${run.elapsedSec.toFixed(1)}s`,
          phases: run.phases,
          currentPhase: (evt.phase === "assign_roles" || evt.phase === "fact_check") ? run.phases[0] : evt.phase,
          stateKind: prog.stateKind,
        });
        setPhaseStatusNote(run.statusText, run.statusWarn);

        if (evt.phase === "propose") {
          switchInspectorTab("propose");
          document.querySelectorAll('[id^="prop-body-"]').forEach((n) => {
            if (n.textContent.includes("等待开始")) n.textContent = "正在独立思考与组织观点…";
          });
        } else if (evt.phase === "critique") {
          switchInspectorTab("critique");
          const seats = evt.seats || run.seats || [];
          if (seats.length && !el("panel-critique").children.length) {
            el("panel-critique").innerHTML = seats
              .map(
                (s) => `
                <div id="crit-wait-${escapeHtml(s.seat_id)}" class="delib-card delib-card-waiting">
                  <div class="delib-card-head">
                    <strong>评审席 · ${escapeHtml(s.display_name)}</strong>
                    <span class="alias-pill">评审中…</span>
                  </div>
                  <div style="font-size:13px;color:var(--ink-muted);">正在匿名审阅各方观点并挑出盲点…</div>
                </div>
              `
              )
              .join("");
          }
        } else if (evt.phase === "rebuttal") {
          switchInspectorTab("rebuttal");
        } else if (evt.phase === "vote") {
          switchInspectorTab("vote");
          const seats = evt.seats || run.seats || [];
          if (seats.length && !el("panel-vote").children.length) {
            el("panel-vote").innerHTML = seats
              .map(
                (s) => `
                <div id="vote-wait-${escapeHtml(s.seat_id)}" class="delib-card delib-card-waiting">
                  <div class="delib-card-head">
                    <strong>评委 · ${escapeHtml(s.display_name)}</strong>
                    <span class="alias-pill">投票中…</span>
                  </div>
                  <div style="font-size:13px;color:var(--ink-muted);">正在比较终版方案并给出排序票…</div>
                </div>
              `
              )
              .join("");
          }
        } else if (evt.phase === "synthesize") {
          el("dossier-container").hidden = false;
          el("dossier-arbiter-title").textContent = "正在综合各位 AI 的观点、分歧与风险…";
          el("dossier-markdown").classList.add("streaming-cursor");
          if (!run.synthesis.streamText) {
            el("dossier-markdown").innerHTML = `<p style="color:var(--ink-muted);">正在整理最终结论与可执行建议，请稍候…</p>`;
          }
        }
      }
      syncLiveNavigationUI();
      return;
    }

    case "seat_stream": {
      if (evt.phase === "propose") {
        const entry = run.proposalsBySeat[evt.seat_id];
        if (entry) entry.streamText = (entry.streamText || "") + evt.delta;
        if (live && entry) {
          const bodyNode = el(`prop-body-${evt.seat_id}`);
          if (bodyNode) bodyNode.innerHTML = renderMarkdown(entry.streamText);
        }
      }
      return;
    }

    case "proposal_ready": {
      const p = evt.proposal;
      run.proposalsBySeat[p.seat_id] = { ...p, ready: true, streamText: p.content || "" };
      if (!run.proposalOrder.includes(p.seat_id)) run.proposalOrder.push(p.seat_id);
      const prog = computeLiveProgress(run);
      if (live) {
        const cardNode = el(`prop-card-${p.seat_id}`);
        const bodyNode = el(`prop-body-${p.seat_id}`);
        if (bodyNode) {
          bodyNode.classList.remove("streaming-cursor");
          if (p.failed) {
            if (cardNode) cardNode.classList.add("delib-card-error");
            bodyNode.innerHTML = `<div class="delib-error-box"><strong>模型调用失败（未计入本轮讨论）：</strong>${escapeHtml(p.error || "未返回有效内容")}</div>`;
          } else {
            bodyNode.innerHTML = renderMarkdown(p.content);
          }
        }
        const doneCnt = run.proposalOrder.filter((sid) => run.proposalsBySeat[sid]?.ready).length;
        el("count-propose").textContent = String(doneCnt);
        updateProgressPanelDOM({ pct: prog.pct, label: prog.label, stateKind: prog.stateKind });
      }
      syncLiveNavigationUI();
      return;
    }

    case "review_ready": {
      const rev = evt.review;
      run.reviewsBySeat[rev.reviewer_seat_id] = rev;
      if (!run.reviewSeatOrder.includes(rev.reviewer_seat_id)) run.reviewSeatOrder.push(rev.reviewer_seat_id);
      const prog = computeLiveProgress(run);
      if (live) {
        const waitNode = el(`crit-wait-${rev.reviewer_seat_id}`);
        if (waitNode) waitNode.outerHTML = buildReviewCardHTML(rev);
        else el("panel-critique").insertAdjacentHTML("beforeend", buildReviewCardHTML(rev));
        el("count-critique").textContent = String(Object.keys(run.reviewsBySeat).length);
        updateProgressPanelDOM({ pct: prog.pct, label: prog.label, stateKind: prog.stateKind });
      }
      syncLiveNavigationUI();
      return;
    }

    case "scoreboard_update": {
      const sb = evt.scoreboard;
      const stageLabel = evt.stage === "final" ? "终局投票" : "盲评初筛";
      run.scoreboard = sb;
      run.scoreboardStage = stageLabel;
      run.convergenceCurve.push({ stage: stageLabel, consensus_index: sb.consensus_index, kendalls_w: sb.kendalls_w });
      if (live) {
        state.latestScoreboard = sb;
        state.convergenceCurve = [...run.convergenceCurve];
        renderTelemetryPanels(sb, stageLabel);
      }
      return;
    }

    case "rebuttal_round_start": {
      const rNum = evt.round_num;
      const seats = evt.seats || run.seats || [];
      run.rebuttalRounds.push({ round_num: rNum, seats, turnsBySeat: {} });
      run.phaseEnteredAtMs = performance.now();
      const prog = computeLiveProgress(run);
      if (live) {
        const roundWrap = document.createElement("div");
        roundWrap.id = `rebuttal-round-box-${rNum}`;
        const waitHtml = seats
          .map(
            (s) => `
            <div id="reb-wait-${rNum}-${escapeHtml(s.seat_id)}" class="delib-card delib-card-waiting">
              <div class="delib-card-head">
                <strong>${escapeHtml(s.display_name)}（方案 ${escapeHtml(s.alias)}）</strong>
                <span class="alias-pill">回应中…</span>
              </div>
              <div style="font-size:13px;color:var(--ink-muted);">正在回应他人质疑并修正观点…</div>
            </div>
          `
          )
          .join("");
        roundWrap.innerHTML = `
          <div class="section-caption" style="margin-bottom:8px;">第 ${rNum} 轮正面回应与观点修正</div>
          <div id="rebuttal-grid-${rNum}" class="proposals-grid">${waitHtml}</div>
        `;
        el("panel-rebuttal").appendChild(roundWrap);
        updateProgressPanelDOM({ pct: prog.pct, label: prog.label, stateKind: prog.stateKind });
      }
      syncLiveNavigationUI();
      return;
    }

    case "rebuttal_ready": {
      const t = evt.turn;
      let rr = run.rebuttalRounds.find((x) => x.round_num === evt.round_num);
      if (!rr) {
        rr = { round_num: evt.round_num, seats: run.seats, turnsBySeat: {} };
        run.rebuttalRounds.push(rr);
      }
      rr.turnsBySeat[t.seat_id] = t;
      const prog = computeLiveProgress(run);
      if (live) {
        const waitNode = el(`reb-wait-${evt.round_num}-${t.seat_id}`);
        if (waitNode) {
          waitNode.outerHTML = buildRebuttalCardHTML(t);
        } else {
          const grid = el(`rebuttal-grid-${evt.round_num}`);
          if (grid) grid.insertAdjacentHTML("beforeend", buildRebuttalCardHTML(t));
        }
        let totalReb = 0;
        for (const r of run.rebuttalRounds) totalReb += Object.keys(r.turnsBySeat || {}).length;
        el("count-rebuttal").textContent = String(totalReb);
        updateProgressPanelDOM({ pct: prog.pct, label: prog.label, stateKind: prog.stateKind });
      }
      syncLiveNavigationUI();
      return;
    }

    case "vote_ready": {
      const v = evt.vote;
      run.votesBySeat[v.voter_seat_id] = v;
      if (!run.voteSeatOrder.includes(v.voter_seat_id)) run.voteSeatOrder.push(v.voter_seat_id);
      const prog = computeLiveProgress(run);
      if (live) {
        const waitNode = el(`vote-wait-${v.voter_seat_id}`);
        if (waitNode) waitNode.outerHTML = buildVoteCardHTML(v);
        else el("panel-vote").insertAdjacentHTML("beforeend", buildVoteCardHTML(v));
        el("count-vote").textContent = String(Object.keys(run.votesBySeat).length);
        updateProgressPanelDOM({ pct: prog.pct, label: prog.label, stateKind: prog.stateKind });
      }
      syncLiveNavigationUI();
      return;
    }

    case "synthesis_stream": {
      run.synthesis.started = true;
      run.synthesis.streamText += evt.delta;
      if (live) {
        el("dossier-container").hidden = false;
        el("dossier-markdown").innerHTML = renderMarkdown(run.synthesis.streamText);
      }
      return;
    }

    case "synthesis_ready": {
      const syn = evt.synthesis;
      run.synthesis = {
        started: true,
        ready: true,
        arbiter_name: syn.arbiter_name || "综合决策建议",
        content: syn.content || "",
        streamText: syn.content || "",
        failed: Boolean(syn.failed),
      };
      if (live) {
        el("dossier-container").hidden = false;
        const sealNode = el("dossier-imperial-seal");
        if (sealNode) sealNode.hidden = Boolean(run.synthesis.failed);
        el("dossier-arbiter-title").textContent = run.synthesis.arbiter_name;
        el("dossier-markdown").classList.remove("streaming-cursor");
        el("dossier-markdown").innerHTML = renderMarkdown(run.synthesis.content);
      }
      return;
    }

    case "usage_update": {
      run.liveMetrics = evt.metrics || null;
      if (live && run.liveMetrics) {
        renderSessionCostBadge(run.liveMetrics, run.liveMode);
      }
      return;
    }

    case "session_aborted": {
      run.aborted = true;
      run.active = false;
      run.statusText = evt.reason || "讨论已手动停止。";
      run.statusWarn = true;
      if (live) {
        const prog = computeLiveProgress(run);
        updateProgressPanelDOM({
          pct: prog.pct,
          label: prog.label,
          elapsedText: `${run.elapsedSec.toFixed(1)}s`,
          stateKind: "aborted",
        });
        setPhaseStatusNote(run.statusText, true);
      }
      syncLiveNavigationUI();
      return;
    }

    case "phase_progress": {
      run.phaseProgress = evt;
      syncLiveNavigationUI();
      return;
    }

    case "straggler_warning": {
      const slowNames = (evt.pending_seats || []).map((s) => s.display_name).join("、");
      run.statusText = `⏳ 慢席保护：${slowNames || "部分席位"} 响应较慢，将在 ${evt.grace_seconds || 45}s 后自动跳过，也可点右上角「跳过慢席」立即继续。`;
      run.statusWarn = true;
      if (live) setPhaseStatusNote(run.statusText, true);
      syncLiveNavigationUI();
      return;
    }

    case "phase_stragglers_skipped": {
      const skippedNames = (evt.skipped_seats || []).map((s) => s.display_name).join("、");
      run.phaseProgress = null;
      run.statusText = `已跳过慢席（${skippedNames || "慢速席位"}），正在进入下一阶段…`;
      run.statusWarn = false;
      if (live) setPhaseStatusNote(run.statusText, false);
      syncLiveNavigationUI();
      return;
    }

    case "session_complete": {
      run.done = true;
      run.active = false;
      run.progressPct = 100;
      run.statusText = "";
      run.statusWarn = false;
      run.finalMetrics = evt.metrics || null;
      run.finalConsensus = evt.consensus_index;
      run.finalKendall = evt.kendalls_w;
      if (evt.metrics?.convergence_curve) {
        run.convergenceCurve = evt.metrics.convergence_curve;
      }
      if (live) {
        const durText = typeof evt.metrics?.duration_sec === "number"
          ? `总耗时 ${evt.metrics.duration_sec.toFixed(1)}s`
          : `${run.elapsedSec.toFixed(1)}s`;
        updateProgressPanelDOM({
          pct: 100,
          label: "✓ 讨论已完成",
          elapsedText: durText,
          phases: run.phases,
          currentPhase: "synthesize",
          stateKind: "done",
        });
        setPhaseStatusNote("");
        if (run.scoreboard) {
          state.convergenceCurve = [...run.convergenceCurve];
          renderTelemetryPanels(run.scoreboard, "最终共识");
        }
        enablePostSessionActions(evt.session_id, evt.consensus_index, evt.kendalls_w, evt.metrics);
      }
      if (state.currentView === "usage" && tokenCostCtrl) {
        tokenCostCtrl.refreshIfVisible(true);
      }
      syncLiveNavigationUI();
      return;
    }

    default:
      return;
  }
}

function renderTelemetryPanels(scoreboard, badgeText) {
  el("telemetry-section").hidden = false;
  const blindTag = scoreboard?.blind_mode === "leave_one_out" ? `${badgeText} · 留一盲评` : badgeText;
  el("scoreboard-stage-badge").textContent = blindTag;
  el("consensus-status-badge").textContent = `${scoreboard.consensus_index}%`;
  el("borda-leaderboard").innerHTML = renderBordaLeaderboard(scoreboard);
  el("convergence-chart-box").innerHTML = renderConvergenceSVG(state.convergenceCurve, scoreboard);
  el("dossier-kpis").hidden = false;
  el("kpi-consensus-val").textContent = `${scoreboard.consensus_index}%`;
  el("kpi-kendall-val").textContent = String(scoreboard.kendalls_w);
}

function renderSessionCostBadge(metrics, liveMode) {
  const costBtn = el("kpi-cost-btn");
  const costVal = el("kpi-cost-val");
  if (!metrics || !liveMode || !(metrics.total_tokens > 0)) {
    if (costBtn) costBtn.hidden = true;
    return;
  }
  const cur = tokenCostCtrl ? tokenCostCtrl.getCurrency() : getPreferredCurrency();
  const usd = Number(metrics.estimated_cost_usd || 0);
  const cny = Number(metrics.estimated_cost_cny || 0);
  const rate = usd > 0 && cny > 0 ? cny / usd : 7.1;
  const tokStr = formatCompactTokens(metrics.total_tokens);
  const moneyStr = usd > 0 ? formatMoney(usd, cur, rate) : "¥0.00";
  if (costBtn && costVal) {
    costBtn.hidden = false;
    costVal.textContent = `${tokStr} · ${moneyStr}`;
    const tipParts = [
      `输入 ${metrics.input_tokens || 0} / 输出 ${metrics.output_tokens || 0}`,
      metrics.cache_read_tokens ? `缓存读 ${metrics.cache_read_tokens}` : "",
      metrics.api_cost_usd > 0 ? `API 计费 ${formatMoney(metrics.api_cost_usd, cur, rate)}` : "",
      metrics.sub_cost_usd > 0 ? `订阅折算 ${formatMoney(metrics.sub_cost_usd, cur, rate)}` : "",
      "点击打开「用量与费用」详情",
    ].filter(Boolean);
    costBtn.title = tipParts.join(" · ");
  }
  const metaNode = el("active-session-meta");
  if (metaNode) {
    let pill = metaNode.querySelector("#active-cost-pill");
    if (!pill) {
      pill = document.createElement("button");
      pill.id = "active-cost-pill";
      pill.type = "button";
      pill.className = "alias-pill cost-meta-pill";
      pill.addEventListener("click", () => openUsagePage(false));
      metaNode.appendChild(pill);
    }
    pill.innerHTML = `${iconSvg("coin", 13)}<span>${escapeHtml(tokStr)} tok · ${escapeHtml(moneyStr)}</span>`;
    pill.title = costBtn?.title || "点击查看用量与费用明细";
  }
}

function enablePostSessionActions(sessionId, consensusIdx, kendallsW, metrics = null) {
  el("followup-form").hidden = false;
  el("topbar-export-actions").hidden = false;
  syncSubbarVisibility();
  el("link-export-md").href = `/api/sessions/${encodeURIComponent(sessionId)}/export.md`;
  el("link-export-json").href = `/api/sessions/${encodeURIComponent(sessionId)}/export.json`;
  if (typeof consensusIdx === "number") {
    el("dossier-kpis").hidden = false;
    el("kpi-consensus-val").textContent = `${consensusIdx}%`;
    el("kpi-kendall-val").textContent = String(kendallsW ?? "--");
  }
  if (metrics) {
    renderSessionCostBadge(metrics, true);
  }
}

/* ==========================================================================
   Audit Card Builders & Historical Session Hydration
   ========================================================================== */

function buildReviewCardHTML(rev) {
  if (rev.failed) {
    return `
      <div class="delib-card delib-card-error">
        <div class="delib-card-head">
          <div>
            <strong>评审席 · ${escapeHtml(rev.reviewer_name)}</strong>
            <div style="font-size:12px;color:var(--ink-muted);">${escapeHtml(rev.reviewer_stance || "")}</div>
          </div>
          <span class="stance-action-tag ERROR">评审失败</span>
        </div>
        <div class="delib-error-box">该模型本轮评审调用失败（未计入得分）：${escapeHtml(rev.error || "未返回内容")}</div>
      </div>
    `;
  }
  const rankStr = (rev.ranking || []).map((a) => `方案 ${escapeHtml(a)}`).join(" › ");
  const itemsHtml = (rev.critiques || [])
    .map((c) => {
      const sc = c.scores || {};
      return `
        <div class="callout-strip" style="margin-top:6px;">
          <div style="display:flex;justify-content:space-between;margin-bottom:4px;">
            <strong>审视方案 ${escapeHtml(c.target_alias)}</strong>
            <span style="font-family:var(--font-mono);font-size:11.5px;">
              逻辑 ${sc.logic} · 可行 ${sc.feasibility} · 风险 ${sc.risk_control} · 洞察 ${sc.insight}
            </span>
          </div>
          <div><span style="color:var(--accent-primary);font-weight:600;">优点：</span>${escapeHtml(c.merit)}</div>
          <div style="margin-top:3px;"><span style="color:var(--accent-warm);font-weight:600;">挑刺：</span>${escapeHtml(c.flaw)}</div>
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
  if (t.failed) {
    return `
      <div class="delib-card delib-card-error">
        <div class="delib-card-head">
          <strong>${escapeHtml(t.seat_name)}（方案 ${escapeHtml(t.alias)}）</strong>
          <span class="stance-action-tag ERROR">调用失败</span>
        </div>
        <div class="delib-error-box">本轮回应调用失败（已保留其上一轮真实观点）：${escapeHtml(t.error || "未返回内容")}</div>
      </div>
    `;
  }
  const actionLabels = {
    DEFEND: "DEFEND · 坚持并反驳",
    INTEGRATE: "INTEGRATE · 吸收完善",
    PIVOT: "PIVOT · 调整方向",
  };
  const calloutLines = [];
  if (t.key_rebuttal) calloutLines.push(`<div><strong>回应与反驳：</strong>${escapeHtml(t.key_rebuttal)}</div>`);
  if (t.concessions) calloutLines.push(`<div style="margin-top:4px;"><strong>吸收的观点：</strong>${escapeHtml(t.concessions)}</div>`);
  return `
    <div class="delib-card">
      <div class="delib-card-head">
        <div>
          <strong>${escapeHtml(t.seat_name)}（方案 ${escapeHtml(t.alias)}）</strong>
          <div style="font-size:12px;color:var(--ink-muted);">把握度：${t.confidence}%</div>
        </div>
        <span class="stance-action-tag ${escapeHtml(t.stance_action)}">
          ${escapeHtml(actionLabels[t.stance_action] || t.stance_action)}
        </span>
      </div>
      ${calloutLines.length ? `<div class="callout-strip">${calloutLines.join("")}</div>` : ""}
      <div class="md-prose">${renderMarkdown(t.refined_proposal)}</div>
    </div>
  `;
}

function buildVoteCardHTML(v) {
  if (v.failed) {
    return `
      <div class="delib-card delib-card-error">
        <div class="delib-card-head">
          <strong>评委 · ${escapeHtml(v.voter_name)}</strong>
          <span class="stance-action-tag ERROR">投票失败</span>
        </div>
        <div class="delib-error-box">本轮投票调用失败（未计入得分）：${escapeHtml(v.error || "未返回内容")}</div>
      </div>
    `;
  }
  const rankStr = (v.ranking || []).map((a) => `方案 ${escapeHtml(a)}`).join(" › ");
  return `
    <div class="delib-card">
      <div class="delib-card-head">
        <strong>评委 · ${escapeHtml(v.voter_name)}</strong>
        <span class="alias-pill">首推：方案 ${escapeHtml(v.endorsed_alias)}</span>
      </div>
      <div style="font-size:12.5px;color:var(--ink-secondary);font-family:var(--font-mono);">排序票：${rankStr}</div>
      <div class="callout-strip">
        <div><strong>推荐理由：</strong>${escapeHtml(v.rationale)}</div>
        ${v.caveat ? `<div style="margin-top:4px;"><strong>关键提醒：</strong>${escapeHtml(v.caveat)}</div>` : ""}
      </div>
    </div>
  `;
}

async function loadHistoricalSession(sessionId) {
  const sess = await fetchSessionById(sessionId);
  state.viewingLive = false;
  state.currentSessionId = sess.session_id;
  resetDeliberationDOM(sess.question, sess.context, sess.mode);
  renderSessionList();

  const phases =
    sess.mode === "fast_council"
      ? ["propose", "critique", "synthesize"]
      : ["propose", "critique", "rebuttal", "vote", "synthesize"];
  const durStr = typeof sess.metrics?.duration_sec === "number" ? `总耗时 ${sess.metrics.duration_sec.toFixed(1)}s` : "";
  const isCompleted = !sess.status || sess.status === "completed";
  updateProgressPanelDOM({
    pct: isCompleted ? 100 : 60,
    label: sess.status === "cancelled" ? "■ 该次讨论已手动停止" : (sess.status === "error" || sess.status === "partial_error" ? "⚠ 部分阶段出现异常" : "✓ 讨论已完成"),
    elapsedText: durStr,
    phases,
    currentPhase: "synthesize",
    stateKind: isCompleted ? "done" : "aborted",
  });
  syncLiveNavigationUI();

  const engineBadge = sess.live_mode ? "真实模型讨论" : "离线演示沙盒";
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
      <div class="delib-card ${p.failed ? "delib-card-error" : ""}">
        <div class="delib-card-head">
          <div>
            <strong>${escapeHtml(p.display_name)}</strong>
            <div style="font-size:12px;color:var(--accent-primary);">${escapeHtml(p.stance_name)}</div>
          </div>
          <span class="alias-pill">方案 ${escapeHtml(p.alias)}</span>
        </div>
        ${renderToolTraceBadgesHTML(p.tool_calls || [])}
        ${
          p.failed
            ? `<div class="delib-error-box"><strong>模型调用失败（未计入本轮讨论）：</strong>${escapeHtml(p.error || "未返回有效内容")}</div>`
            : `<div class="md-prose">${renderMarkdown(p.content)}</div>`
        }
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

  const savedTools = sess.tool_calls || [];
  if (el("count-tools")) el("count-tools").textContent = String(savedTools.length);
  if (el("panel-tools")) el("panel-tools").innerHTML = renderToolCallsPanelHTML(savedTools);

  const sb = sess.final_scoreboard || sess.initial_scoreboard;
  state.convergenceCurve = sess.metrics?.convergence_curve || [];
  if (sb) {
    state.latestScoreboard = sb;
    renderTelemetryPanels(sb, sess.final_scoreboard ? "终局表决" : "盲评初筛");
  }

  if (sess.synthesis?.content) {
    el("dossier-container").hidden = false;
    const sealNode = el("dossier-imperial-seal");
    if (sealNode) sealNode.hidden = false;
    el("dossier-arbiter-title").textContent = sess.synthesis.arbiter_name || "综合决策建议";
    el("dossier-markdown").innerHTML = renderMarkdown(sess.synthesis.content);
  }

  enablePostSessionActions(sess.session_id, sb?.consensus_index, sb?.kendalls_w, sess.live_mode ? sess.metrics : null);
  if (sess.live_mode && sess.metrics) {
    renderSessionCostBadge(sess.metrics, true);
  }
}

/* ==========================================================================
   Dedicated Full Settings Page + Live Model Discovery & Activation
   ========================================================================== */

function renderSettingsPage() {
  renderSubscriptionCards();
  renderAPIKeySections();
  renderProviderModelSlot("ollama");
  renderProviderModelSlot("custom");
  toolsCenterCtrl?.render();
  renderAdvancedBridgeMCP();
}

async function toggleProviderModelActivation(pid, modelId) {
  const cur = [...getEnabledModelsForProvider(pid)];
  const idx = cur.indexOf(modelId);
  if (idx !== -1) {
    cur.splice(idx, 1);
  } else {
    cur.push(modelId);
  }
  state.settings = await saveSettings({ enabled_models: { [pid]: cur } });
  hydrateCachedModelsFromSettings();
  updateEngineStatusPill();
  renderProviderModelSlot(pid);
  if (LOCAL_SUB_IDS.includes(pid)) {
    renderSubscriptionCards();
  }
  el("settings-save-feedback").textContent = idx !== -1
    ? `已停用 ${modelId}`
    : `✓ 已激活模型 ${modelId}（已同步至议事台）`;
}

async function handleFetchModelsForProvider(pid, btnNode, extraParams = {}) {
  const orig = btnNode ? btnNode.textContent : "获取模型";
  if (btnNode) {
    btnNode.disabled = true;
    btnNode.textContent = "拉取中…";
  }
  try {
    const autoSaveDelta = {};
    if (extraParams.api_key) {
      autoSaveDelta.keys = { [pid]: extraParams.api_key };
    }
    if (extraParams.binary_path !== undefined && LOCAL_SUB_IDS.includes(pid)) {
      autoSaveDelta.cli_paths = { [pid]: extraParams.binary_path };
    }
    if (pid === "custom" && extraParams.base_url) {
      autoSaveDelta.custom_base_url = extraParams.base_url;
    }
    if (pid === "ollama" && extraParams.base_url) {
      autoSaveDelta.ollama_base_url = extraParams.base_url;
      autoSaveDelta.ollama_enabled = true;
    }
    if (Object.keys(autoSaveDelta).length > 0) {
      state.settings = await saveSettings(autoSaveDelta);
    }

    const res = await fetchProviderModels({
      provider: pid,
      api_key: extraParams.api_key,
      base_url: extraParams.base_url,
      binary_path: extraParams.binary_path,
    });
    if (!res.ok) {
      el("settings-save-feedback").textContent = `✕ ${PROVIDER_SHORT_LABELS[pid] || pid}: ${res.message}`;
      state.openModelDrawers.add(pid);
      renderProviderModelSlot(pid);
      return;
    }
    state.liveModelCatalog[pid] = res.models || [];
    state.openModelDrawers.add(pid);
    state.settings = await fetchSettings();
    hydrateCachedModelsFromSettings();
    updateEngineStatusPill();
    if (pid === "ollama") el("chk-ollama-enabled").checked = Boolean(state.settings.ollama_enabled);
    renderProviderModelSlot(pid);
    el("settings-save-feedback").textContent = `✓ ${PROVIDER_SHORT_LABELS[pid] || pid}: ${res.message}，点击模型即可激活`;
  } catch (err) {
    el("settings-save-feedback").textContent = `✕ 拉取失败：${err.message}`;
  } finally {
    if (btnNode) {
      btnNode.disabled = false;
      btnNode.textContent = orig;
    }
  }
}

function renderProviderModelSlot(pid) {
  const slot = el(`provider-models-slot-${pid}`);
  if (!slot) return;

  const enabled = getEnabledModelsForProvider(pid);
  const catalog = state.liveModelCatalog[pid] || [];
  const isOpen = state.openModelDrawers.has(pid);

  if (pid === "ollama" && el("ollama-active-count")) {
    el("ollama-active-count").textContent = enabled.length > 0 ? `已激活 ${enabled.length} 个模型` : "局域网 / 本机推理";
    el("ollama-active-count").classList.toggle("ready", enabled.length > 0);
  }

  const enabledHtml = enabled.length > 0
    ? `
      <div class="enabled-models-strip">
        <span style="font-size:11.5px;color:var(--ink-muted);">已激活：</span>
        ${enabled.map((m) => `
          <span class="enabled-model-pill" title="${escapeHtml(m)}">
            <span>${escapeHtml(getFriendlyModelLabel(pid, m))}</span>
            <button type="button" data-deact-model="${escapeHtml(m)}" title="取消激活">✕</button>
          </span>
        `).join("")}
        ${catalog.length > 0 && !isOpen ? `<button type="button" class="link-subtle-btn" data-toggle-drawer>展开已拉取的 ${catalog.length} 个模型 ▾</button>` : ""}
      </div>
    `
    : (catalog.length > 0 && !isOpen
        ? `<div><button type="button" class="link-subtle-btn" data-toggle-drawer>展开已拉取的 ${catalog.length} 个模型进行激活 ▾</button></div>`
        : "");

  let drawerHtml = "";
  if (isOpen) {
    const term = (state.modelSearchTerms[pid] || "").trim().toLowerCase();
    const showAll = Boolean(state.showAllNonChat[pid]);
    const enabledSet = new Set(enabled);

    const filtered = catalog.filter((m) => {
      if (!showAll && !term && m.is_chat === false) return false;
      if (!term) return true;
      return m.id.toLowerCase().includes(term) || (m.name || "").toLowerCase().includes(term);
    });
    const visible = filtered.slice(0, 120);

    drawerHtml = `
      <div class="model-drawer">
        <div class="model-drawer-toolbar">
          <input type="text" data-model-search value="${escapeHtml(state.modelSearchTerms[pid] || "")}" placeholder="搜索模型（如 gemini / claude / gpt / deepseek）…" />
          <label class="inline-check-label" style="font-size:11.5px;color:var(--ink-muted);">
            <input type="checkbox" data-model-show-all ${showAll ? "checked" : ""} />
            <span>含隐藏/非对话模型</span>
          </label>
          <button type="button" class="btn-secondary" data-close-drawer style="padding:3px 8px;font-size:11.5px;">收起</button>
        </div>
        <div class="model-drawer-grid">
          ${visible.length > 0
            ? visible.map((m) => {
                const act = enabledSet.has(m.id);
                const label = (m.name && m.name !== m.id) ? m.name : m.id;
                return `
                  <button type="button" class="model-toggle-chip ${act ? "active" : ""}" data-toggle-model="${escapeHtml(m.id)}" title="${escapeHtml(m.id)}">
                    <span>${act ? "✓" : "＋"}</span>
                    <span>${escapeHtml(label)}</span>
                  </button>
                `;
              }).join("")
            : `<span style="font-size:12px;color:var(--ink-muted);">${catalog.length === 0 ? "暂无拉取到的模型，可在下方直接手动输入模型 ID 添加。" : "无匹配结果，请尝试更换搜索词或勾选「含隐藏/非对话模型」。"}</span>`
          }
          ${filtered.length > visible.length ? `<span style="font-size:11.5px;color:var(--ink-muted);width:100%;">仅展示前 ${visible.length} 项（共 ${filtered.length} 项），请输入关键词筛选…</span>` : ""}
        </div>
        <div class="model-manual-add">
          <input type="text" data-manual-model-input placeholder="未列出的模型？直接输入模型 ID 手动激活…" />
          <button type="button" class="btn-secondary" data-manual-model-add style="padding:4px 10px;font-size:12px;">激活</button>
        </div>
      </div>
    `;
  }

  slot.innerHTML = enabledHtml + drawerHtml;

  slot.querySelectorAll("[data-deact-model]").forEach((btn) => {
    btn.addEventListener("click", () => toggleProviderModelActivation(pid, btn.dataset.deactModel));
  });
  slot.querySelector("[data-toggle-drawer]")?.addEventListener("click", () => {
    state.openModelDrawers.add(pid);
    renderProviderModelSlot(pid);
  });
  slot.querySelector("[data-close-drawer]")?.addEventListener("click", () => {
    state.openModelDrawers.delete(pid);
    renderProviderModelSlot(pid);
  });
  const searchInp = slot.querySelector("[data-model-search]");
  if (searchInp) {
    searchInp.addEventListener("input", (e) => {
      state.modelSearchTerms[pid] = e.target.value;
      const pos = e.target.selectionStart;
      renderProviderModelSlot(pid);
      const nextInp = el(`provider-models-slot-${pid}`)?.querySelector("[data-model-search]");
      if (nextInp) {
        nextInp.focus();
        nextInp.setSelectionRange(pos, pos);
      }
    });
  }
  slot.querySelector("[data-model-show-all]")?.addEventListener("change", (e) => {
    state.showAllNonChat[pid] = e.target.checked;
    renderProviderModelSlot(pid);
  });
  slot.querySelectorAll("[data-toggle-model]").forEach((btn) => {
    btn.addEventListener("click", () => toggleProviderModelActivation(pid, btn.dataset.toggleModel));
  });
  const addBtn = slot.querySelector("[data-manual-model-add]");
  const addInp = slot.querySelector("[data-manual-model-input]");
  if (addBtn && addInp) {
    const doAdd = async () => {
      const mid = addInp.value.trim();
      if (!mid) return;
      const cur = [...getEnabledModelsForProvider(pid)];
      if (!cur.includes(mid)) {
        cur.push(mid);
        state.settings = await saveSettings({ enabled_models: { [pid]: cur } });
        updateEngineStatusPill();
      }
      addInp.value = "";
      renderProviderModelSlot(pid);
      el("settings-save-feedback").textContent = `✓ 已手动激活 ${mid}`;
    };
    addBtn.addEventListener("click", doAdd);
    addInp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        doAdd();
      }
    });
  }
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
            <button type="button" class="btn-secondary" data-fetch-sub-models="${escapeHtml(info.id)}">获取模型</button>
            <button type="button" class="btn-secondary" data-test-sub="${escapeHtml(info.id)}">测试</button>
          </div>
          <div id="provider-models-slot-${escapeHtml(info.id)}"></div>
          <div class="sub-card-feedback" data-sub-fb="${escapeHtml(info.id)}"></div>
          <details class="sub-install-details">
            <summary>查看安装与登录命令</summary>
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

  for (const info of Object.values(subs)) {
    renderProviderModelSlot(info.id);
  }

  el("subscription-cards-list").querySelectorAll("[data-fetch-sub-models]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const subId = btn.dataset.fetchSubModels;
      const inp = document.querySelector(`[data-cli-path="${subId}"]`);
      handleFetchModelsForProvider(subId, btn, {
        binary_path: inp ? inp.value.trim() : "",
      });
    });
  });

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

function buildProviderCardHTML(p) {
  const pStat = state.settings?.providers?.[p.id] || {};
  const enabledCount = getEnabledModelsForProvider(p.id).length;
  const placeholder = pStat.configured
    ? `已保存 (${pStat.masked_key}) · 留空保持不变`
    : `粘贴 ${p.env_var || "API Key"}…`;

  const statusMeta = pStat.configured
    ? `<span style="color:var(--accent-primary);">● 已配置</span>${enabledCount > 0 ? ` · 已激活 ${enabledCount} 个模型` : " · 待获取激活模型"}`
    : `未配置 · ${escapeHtml(p.badge)}`;

  return `
    <div class="provider-card-wrap" data-provider-card="${escapeHtml(p.id)}">
      <div class="provider-row">
        <div>
          <div style="font-weight:600;font-size:13px;">${escapeHtml(p.name.split(" (")[0])}</div>
          <div style="font-size:11.5px;color:var(--ink-muted);">${statusMeta}</div>
        </div>
        <input
          type="password"
          class="provider-input"
          data-key-input="${escapeHtml(p.id)}"
          placeholder="${escapeHtml(placeholder)}"
          autocomplete="off"
        />
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button type="button" class="btn-secondary" data-fetch-models="${escapeHtml(p.id)}">获取模型</button>
          <button type="button" class="btn-secondary" data-test-prov="${escapeHtml(p.id)}">测试</button>
          ${pStat.configured ? `<button type="button" class="btn-secondary" data-clear-prov="${escapeHtml(p.id)}">清除</button>` : ""}
        </div>
      </div>
      <div id="provider-models-slot-${escapeHtml(p.id)}"></div>
    </div>
  `;
}

function renderAPIKeySections() {
  const s = state.settings || {};
  el("chk-force-demo").checked = Boolean(s.force_demo_mode);
  el("input-ollama-url").value = s.ollama_base_url || "http://localhost:11434/v1";
  el("chk-ollama-enabled").checked = Boolean(s.ollama_enabled);
  el("input-custom-url").value = s.custom_base_url || "";
  el("input-custom-model").value = s.custom_model_hint || "";
  const customStat = s.providers?.custom || {};
  el("input-custom-key").placeholder = customStat.configured
    ? `已保存 (${customStat.masked_key}) · 留空保持不变`
    : "粘贴自定义网关密钥（可选）…";

  const providers = state.catalog.providers || {};
  const primaryList = PRIMARY_API_IDS.map((id) => providers[id]).filter(Boolean);
  const secondaryList = SECONDARY_API_IDS.map((id) => providers[id]).filter(Boolean);

  el("providers-primary-list").innerHTML = primaryList.map(buildProviderCardHTML).join("");
  el("providers-secondary-list").innerHTML = secondaryList.map(buildProviderCardHTML).join("");

  const anySecConfigured = secondaryList.some((p) => s.providers?.[p.id]?.configured);
  if (anySecConfigured) el("providers-more-details").open = true;

  for (const p of [...primaryList, ...secondaryList]) {
    renderProviderModelSlot(p.id);
  }

  const bindProviderButtons = (container) => {
    container.querySelectorAll("[data-fetch-models]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.fetchModels;
        const inp = document.querySelector(`[data-key-input="${pid}"]`);
        handleFetchModelsForProvider(pid, btn, {
          api_key: inp ? inp.value.trim() || undefined : undefined,
        });
      });
    });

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
        state.openModelDrawers.delete(pid);
        updateEngineStatusPill();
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
    custom_model_hint: el("input-custom-model").value.trim(),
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
    hydrateCachedModelsFromSettings();
    syncActiveSeatsWithValidModels(false);
    updateEngineStatusPill();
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
