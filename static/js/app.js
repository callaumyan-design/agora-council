/**
 * Main interactive controller for 枢机 · Agora Council Web Studio (Local Subscription + API Hybrid Edition).
 */

import {
  fetchCatalog,
  fetchSessionById,
  fetchSessions,
  fetchSettings,
  fetchSubscriptionStatus,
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
  activeSeats: [],
  selectedMode: "deep_debate",
  selectedRounds: 2,
  sessionsList: [],
  currentSessionId: null,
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
  deep_debate: "深度思辨博弈",
  fast_council: "快速合议",
  red_blue: "红蓝军极限施压",
};

const SUB_PROVIDER_IDS = new Set(["chatgpt_sub", "claude_sub", "antigravity_sub", "manual_relay"]);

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
    if (healthRes?.standalone_exe) {
      if (el("link-download-win-exe")) el("link-download-win-exe").hidden = true;
      if (el("link-download-mac-app")) el("link-download-mac-app").hidden = true;
      if (el("link-download-local-zip")) el("link-download-local-zip").hidden = true;
    }
    state.catalog = catalog;
    state.settings = settings;
    state.subStatus = subStatus;
    state.activeSeats = structuredClone(settings.default_seats || []);
    state.sessionsList = sessData.sessions || [];

    updateEngineStatusPill();
    renderLineupTemplates();
    renderActiveSeatsStrip();
    renderSessionList();
  } catch (err) {
    el("engine-status-text").textContent = `初始化异常: ${err.message}`;
  }
}

/* ==========================================================================
   Theme & Navigation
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
    el("archive-rail").classList.remove("open");
    showComposeView();
    renderSessionList();
  });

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

  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchInspectorTab(btn.dataset.tab));
  });

  // Settings & Subscription Modal
  el("btn-open-settings").addEventListener("click", () => openSettingsModal("subs"));
  el("btn-engine-pill").addEventListener("click", () => openSettingsModal("subs"));
  el("btn-open-sub-guide").addEventListener("click", () => openSettingsModal("subs"));
  el("btn-customize-seats").addEventListener("click", () => openSettingsModal("seats"));
  el("btn-close-settings").addEventListener("click", closeSettingsModal);
  el("settings-modal").addEventListener("click", (e) => {
    if (e.target === el("settings-modal")) closeSettingsModal();
  });

  document.querySelectorAll("[data-mtab]").forEach((btn) => {
    btn.addEventListener("click", () => switchModalTab(btn.dataset.mtab));
  });

  el("btn-rescan-subs").addEventListener("click", async () => {
    const btn = el("btn-rescan-subs");
    btn.textContent = "扫描中…";
    btn.disabled = true;
    try {
      const [subStatus, settings] = await Promise.all([
        fetchSubscriptionStatus(),
        fetchSettings(),
      ]);
      state.subStatus = subStatus;
      state.settings = settings;
      renderSubscriptionPane();
      updateEngineStatusPill();
      el("settings-save-feedback").textContent = "✓ 已完成本机 CLI 与远程桥接节点扫描";
    } finally {
      btn.textContent = "重新扫描本机订阅环境";
      btn.disabled = false;
    }
  });

  el("btn-apply-sub-trio").addEventListener("click", async () => {
    const tpl = (state.catalog.templates || []).find((t) => t.id === "local_subscription_trio");
    if (tpl) {
      state.activeSeats = structuredClone(tpl.seats);
      state.settings = await saveSettings({ default_seats: state.activeSeats, force_demo_mode: false });
      renderActiveSeatsStrip();
      renderSeatEditorRows();
      updateEngineStatusPill();
      el("settings-save-feedback").textContent = "✓ 已切换为本机三大订阅联席（ChatGPT + Claude + Antigravity）";
    }
  });

  el("btn-apply-manual-relay").addEventListener("click", async () => {
    const tpl = (state.catalog.templates || []).find((t) => t.id === "manual_desktop_relay");
    if (tpl) {
      state.activeSeats = structuredClone(tpl.seats);
      state.settings = await saveSettings({ default_seats: state.activeSeats, force_demo_mode: false });
      renderActiveSeatsStrip();
      renderSeatEditorRows();
      updateEngineStatusPill();
      el("settings-save-feedback").textContent = "✓ 已切换为网页/桌面客户端免 CLI 复制粘贴接力席";
      setTimeout(() => closeSettingsModal(), 450);
    }
  });

  el("btn-copy-bridge-cmd").addEventListener("click", (e) => {
    copyTextSafe(el("bridge-cmd-text").textContent, e.currentTarget);
  });

  el("btn-copy-mcp-json").addEventListener("click", (e) => {
    copyTextSafe(el("mcp-json-preview").textContent, e.currentTarget);
  });

  el("btn-add-seat").addEventListener("click", () => {
    if (state.activeSeats.length >= 6) return;
    const stanceKeys = Object.keys(state.catalog.stances);
    const stKey = stanceKeys[state.activeSeats.length % stanceKeys.length] || "first_principles";
    state.activeSeats.push({
      seat_id: `seat_${Date.now()}`,
      display_name: `席位 ${state.activeSeats.length + 1}`,
      provider: "antigravity_sub",
      model: "default",
      stance_id: stKey,
      stance_name: state.catalog.stances[stKey]?.name || "第一性原理",
      stance_prompt: state.catalog.stances[stKey]?.prompt || "",
      temperature: 0.6,
    });
    renderSeatEditorRows();
  });

  el("btn-save-settings").addEventListener("click", handleSaveSettings);

  el("deliberation-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const question = el("input-question").value.trim();
    const context = el("input-context").value.trim();
    if (!question || state.isRunning) return;
    await launchDeliberation({
      question,
      context,
      mode: state.selectedMode,
      rebuttal_rounds: state.selectedRounds,
      seats: state.activeSeats,
    });
  });

  el("followup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const constraint = el("input-followup").value.trim();
    if (!constraint || !state.currentSessionId || state.isRunning) return;
    el("input-followup").value = "";
    await launchFollowUp(state.currentSessionId, constraint);
  });
}

function showComposeView() {
  el("compose-view").hidden = false;
  el("deliberation-view").hidden = true;
  el("topbar-export-actions").hidden = true;
}

function showDeliberationView() {
  el("compose-view").hidden = true;
  el("deliberation-view").hidden = false;
}

function switchInspectorTab(tabKey) {
  document.querySelectorAll("[data-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabKey);
  });
  for (const key of ["propose", "critique", "rebuttal", "vote"]) {
    el(`panel-${key}`).hidden = key !== tabKey;
  }
}

/* ==========================================================================
   Compose View Helpers (Status, Lineup, Sample Scenarios)
   ========================================================================== */

function updateEngineStatusPill() {
  const s = state.settings;
  if (!s) return;
  const dot = el("engine-status-dot");
  const txt = el("engine-status-text");

  const activeUsesRelay = state.activeSeats.some((seat) => seat.provider === "manual_relay");
  const subReadyCount = ["chatgpt_sub", "claude_sub", "antigravity_sub"].filter(
    (k) => s.providers?.[k]?.configured
  ).length;
  const apiReadyCount = Object.entries(s.providers || {}).filter(
    ([k, v]) => !SUB_PROVIDER_IDS.has(k) && v.configured
  ).length;

  if (s.force_demo_mode) {
    dot.classList.remove("live");
    txt.textContent = "高仿真推演沙盒（已手动锁定离线模式）";
  } else if (subReadyCount > 0 || apiReadyCount > 0) {
    dot.classList.add("live");
    const parts = [];
    if (subReadyCount > 0) parts.push(`${subReadyCount} 路本机订阅`);
    if (apiReadyCount > 0) parts.push(`${apiReadyCount} 路 API`);
    txt.textContent = `真机思辨就绪（已激活 ${parts.join(" + ")}）`;
  } else if (activeUsesRelay) {
    dot.classList.add("live");
    txt.textContent = "桌面/网页订阅接力模式（免 CLI · 逐阶段复制粘贴）";
  } else {
    dot.classList.remove("live");
    txt.textContent = "推演沙盒就绪 · 点击接入本机 GPT/Claude/Antigravity 订阅或 API";
  }
}

function renderLineupTemplates() {
  const bar = el("lineup-templates-bar");
  bar.innerHTML = (state.catalog.templates || [])
    .map(
      (tpl) => `
      <button type="button" class="template-chip" data-tpl="${escapeHtml(tpl.id)}" title="${escapeHtml(tpl.description)}">
        ${escapeHtml(tpl.name.split(" (")[0])}
      </button>
    `
    )
    .join("");

  bar.querySelectorAll("[data-tpl]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const found = state.catalog.templates.find((t) => t.id === btn.dataset.tpl);
      if (found) {
        state.activeSeats = structuredClone(found.seats);
        renderActiveSeatsStrip();
        updateEngineStatusPill();
      }
    });
  });
}

function renderActiveSeatsStrip() {
  const container = el("active-seats-strip");
  container.innerHTML = state.activeSeats
    .map(
      (s) => `
      <div class="seat-badge-card">
        <div class="seat-badge-top">
          <span class="seat-model-name">${escapeHtml(s.display_name)}</span>
          <span class="seat-provider-tag">${escapeHtml(s.provider)}</span>
        </div>
        <div style="font-size:11.5px;color:var(--ink-muted);font-family:var(--font-mono);">
          ${escapeHtml(s.model)}
        </div>
        <div class="seat-stance-label">${escapeHtml(s.stance_name)}</div>
      </div>
    `
    )
    .join("");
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
    nav.innerHTML = `<div style="padding:12px 8px;font-size:12.5px;color:var(--ink-muted);">暂无历史决策记录，在右侧输入问题即可开启多模型博弈。</div>`;
    return;
  }

  nav.innerHTML = state.sessionsList
    .map((s) => {
      const activeCls = s.session_id === state.currentSessionId ? "active" : "";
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
      const sid = item.dataset.sid;
      el("archive-rail").classList.remove("open");
      await loadHistoricalSession(sid);
    });
  });

  nav.querySelectorAll("[data-del]").forEach((delBtn) => {
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const sid = delBtn.dataset.del;
      await removeSession(sid);
      if (state.currentSessionId === sid) {
        state.currentSessionId = null;
        showComposeView();
      }
      await refreshSessionsList();
    });
  });
}

/* ==========================================================================
   Live Deliberation Execution & Manual Subscription Relay
   ========================================================================== */

function resetDeliberationDOM(question, context, mode) {
  showDeliberationView();
  state.liveProposalStreams = {};
  state.liveRebuttalStreams = {};
  state.liveSynthesisRaw = "";
  state.convergenceCurve = [];
  state.latestScoreboard = null;

  el("active-question-title").textContent = question;
  if (context) {
    el("active-question-context").hidden = false;
    el("active-question-context").textContent = `约束与背景：${context}`;
  } else {
    el("active-question-context").hidden = true;
  }
  el("active-session-meta").innerHTML = `<span>协议：${escapeHtml(MODE_NAMES[mode] || mode)}</span>`;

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
      const sec = ((performance.now() - state.startTimeMs) / 1000).toFixed(1);
      node.textContent = `${sec}s`;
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
        <span class="sub-status-tag ready" style="background:var(--accent-warm-soft);color:var(--accent-warm);">桌面/网页订阅接力</span>
        <strong style="margin-left:6px;">${escapeHtml(relay.phase_label)} · 请使用本机【${escapeHtml(relay.seat_name)}】作答</strong>
      </div>
      <div style="display:flex;gap:6px;">
        <button type="button" class="btn-secondary" data-copy-prompt>复制本轮提示词</button>
        <button type="button" class="btn-secondary" data-skip-relay title="若不想手动粘贴，可由此席沙盒自动代答">此步自动代答</button>
      </div>
    </div>
    <details style="font-size:12px;color:var(--ink-secondary);">
      <summary style="cursor:pointer;">展开查看待发送给 ${escapeHtml(relay.target_app)} 的完整脱敏提示词</summary>
      <pre style="margin-top:6px;padding:10px;background:var(--bg-subtle);border-radius:6px;white-space:pre-wrap;max-height:180px;overflow-y:auto;">${escapeHtml(relay.prompt)}</pre>
    </details>
    <textarea class="relay-textarea" placeholder="1. 点击右上角『复制本轮提示词』粘贴至你本地的 ChatGPT / Claude / Antigravity 窗口；&#10;2. 将其生成的完整回复粘贴在此处，点击下方按钮提交…"></textarea>
    <div style="display:flex;justify-content:flex-end;">
      <button type="button" class="btn-primary" data-submit-relay style="padding:7px 16px;font-size:13px;">提交订阅回复并继续</button>
    </div>
  `;

  card.querySelector("[data-copy-prompt]").addEventListener("click", (e) => {
    copyTextSafe(relay.prompt, e.currentTarget, "提示词已复制 ✓");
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
      const engineBadge = evt.live_mode ? "真实订阅 / API 思辨" : "内置高仿真推演沙盒";
      el("active-session-meta").innerHTML = `
        <span class="alias-pill">${escapeHtml(MODE_NAMES[evt.mode] || evt.mode)}</span>
        <span class="alias-pill">${escapeHtml(engineBadge)}</span>
        <span>会话 <code>${escapeHtml(evt.session_id)}</code></span>
      `;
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
              <span class="alias-pill">盲评代号 · 方案 ${escapeHtml(s.alias)}</span>
            </div>
            <div id="prop-body-${escapeHtml(s.seat_id)}" class="md-prose streaming-cursor">正在独立推导立论…</div>
          </div>
        `
        )
        .join("");
      return activePhases;
    }

    case "manual_relay_needed": {
      appendManualRelayCard(evt.relay);
      return activePhases;
    }

    case "manual_relay_done": {
      removeManualRelayCard(evt.relay_id);
      return activePhases;
    }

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
        state.liveProposalStreams[evt.seat_id] =
          (state.liveProposalStreams[evt.seat_id] || "") + evt.delta;
        const bodyNode = el(`prop-body-${evt.seat_id}`);
        if (bodyNode) {
          bodyNode.innerHTML = renderMarkdown(state.liveProposalStreams[evt.seat_id]);
        }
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
      state.convergenceCurve.push({
        stage: stageLabel,
        consensus_index: sb.consensus_index,
        kendalls_w: sb.kendalls_w,
      });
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
        if (state.latestScoreboard) {
          renderTelemetryPanels(state.latestScoreboard, "最终共识");
        }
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
      <div style="font-size:12.5px;color:var(--ink-secondary);font-family:var(--font-mono);">
        排序票：${rankStr}
      </div>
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
  renderSessionList();

  resetDeliberationDOM(sess.question, sess.context, sess.mode);
  const phases =
    sess.mode === "fast_council"
      ? ["propose", "critique", "synthesize"]
      : ["propose", "critique", "rebuttal", "vote", "synthesize"];
  renderPhaseStepper(phases, "synthesize", true);
  stopElapsedTimer(sess.metrics?.duration_sec);

  const engineBadge = sess.live_mode ? "真实订阅 / API 思辨" : "内置高仿真推演沙盒";
  el("active-session-meta").innerHTML = `
    <span class="alias-pill">${escapeHtml(MODE_NAMES[sess.mode] || sess.mode)}</span>
    <span class="alias-pill">${escapeHtml(engineBadge)}</span>
    <span>会话 <code>${escapeHtml(sess.session_id)}</code></span>
  `;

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
   Settings, Local Subscription & Seat Editor Modal
   ========================================================================== */

async function openSettingsModal(initialTab = "subs") {
  try {
    state.subStatus = await fetchSubscriptionStatus();
  } catch {
    // Keep cached subStatus
  }
  renderSubscriptionPane();
  renderProviderKeyRows();
  renderSeatEditorRows();
  switchModalTab(initialTab);
  el("settings-modal").hidden = false;
}

function closeSettingsModal() {
  el("settings-modal").hidden = true;
}

function switchModalTab(tab) {
  document.querySelectorAll("[data-mtab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.mtab === tab);
  });
  el("modal-pane-subs").hidden = tab !== "subs";
  el("modal-pane-keys").hidden = tab !== "keys";
  el("modal-pane-seats").hidden = tab !== "seats";
}

function renderSubscriptionPane() {
  const subData = state.subStatus || {};
  const subs = subData.subscriptions || {};
  const cliPaths = state.settings?.cli_paths || {};

  el("subscription-cards-list").innerHTML = Object.values(subs)
    .map((info) => {
      const isReady = info.installed || info.bridged;
      const statusText = info.installed
        ? `● 本机已安装 (${info.binary_name} · ${info.version})`
        : info.bridged
          ? `● 远程桥接在线 (${(info.bridged_hosts || []).join(", ")})`
          : "未在当前主机检出 CLI";

      return `
        <div class="sub-card">
          <div class="sub-card-head">
            <strong>${escapeHtml(info.title)}</strong>
            <span class="sub-status-tag ${isReady ? "ready" : ""}">${escapeHtml(statusText)}</span>
          </div>
          <div style="font-size:12px;color:var(--ink-secondary);">${escapeHtml(info.login_hint)}</div>
          <div class="code-cmd-bar">
            <code>${escapeHtml(info.install_cmd)}</code>
            <button type="button" class="btn-secondary" data-copy-subcmd="${escapeHtml(info.install_cmd)}" style="padding:2px 8px;font-size:11.5px;">复制安装命令</button>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <input
              type="text"
              class="provider-input"
              style="flex:1;min-width:220px;"
              data-cli-path="${escapeHtml(info.id)}"
              value="${escapeHtml(cliPaths[info.id] || "")}"
              placeholder="可选：手动指定可执行文件绝对路径（默认自动从 PATH 搜索 ${escapeHtml(info.binary_path || "")}）"
            />
            <button type="button" class="btn-secondary" data-test-sub="${escapeHtml(info.id)}">实测订阅调用</button>
          </div>
        </div>
      `;
    })
    .join("");

  el("subscription-cards-list")
    .querySelectorAll("[data-copy-subcmd]")
    .forEach((btn) => {
      btn.addEventListener("click", () => copyTextSafe(btn.dataset.copySubcmd, btn));
    });

  el("subscription-cards-list")
    .querySelectorAll("[data-test-sub]")
    .forEach((btn) => {
      btn.addEventListener("click", async () => {
        const subId = btn.dataset.testSub;
        const pathInp = document.querySelector(`[data-cli-path="${subId}"]`);
        const orig = btn.textContent;
        btn.textContent = "调用中…";
        btn.disabled = true;
        try {
          const res = await testSubscriptionCli({
            sub_id: subId,
            binary_path: pathInp ? pathInp.value.trim() : undefined,
          });
          el("settings-save-feedback").textContent = res.ok
            ? `✓ ${subId}: ${res.message}`
            : `✕ ${subId}: ${res.message}`;
        } finally {
          btn.textContent = orig;
          btn.disabled = false;
        }
      });
    });

  // Bridge pairing command & worker status
  const bridge = subData.bridge || {};
  const workers = bridge.active_workers || [];
  const badge = el("bridge-workers-badge");
  if (workers.length > 0) {
    badge.classList.add("ready");
    badge.textContent = `● 已连接 ${workers.length} 台本机 (${workers.map((w) => w.hostname).join(", ")})`;
  } else {
    badge.classList.remove("ready");
    badge.textContent = "当前无远程桥接节点";
  }
  const originUrl = window.location.origin || "http://127.0.0.1:8000";
  el("bridge-cmd-text").textContent = `python3 agora_local_bridge.py --server ${originUrl} --token ${bridge.pairing_token || ""}`;

  // MCP config preview
  const mcpObj = subData.mcp_configs?.antigravity_and_claude || {};
  el("mcp-json-preview").textContent = JSON.stringify(mcpObj, null, 2);
}

function renderProviderKeyRows() {
  const s = state.settings || {};
  el("chk-force-demo").checked = Boolean(s.force_demo_mode);
  el("input-custom-url").value = s.custom_base_url || "";
  el("input-ollama-url").value = s.ollama_base_url || "http://localhost:11434/v1";
  el("chk-ollama-enabled").checked = Boolean(s.ollama_enabled);

  // Only show API-key-based providers in the API Keys tab
  const keyProviders = Object.values(state.catalog.providers || {}).filter(
    (p) => p.id !== "ollama" && !SUB_PROVIDER_IDS.has(p.id)
  );

  el("providers-config-list").innerHTML = keyProviders
    .map((p) => {
      const pStat = s.providers?.[p.id] || {};
      const placeholder = pStat.configured
        ? `已保存 (${pStat.masked_key}) · 留空保持不变`
        : `粘贴 ${p.env_var || "API Key"}…`;
      return `
        <div class="provider-row">
          <div>
            <div style="font-weight:600;font-size:13px;">${escapeHtml(p.name)}</div>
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
            <button type="button" class="btn-secondary" data-test-prov="${escapeHtml(p.id)}">测试连接</button>
            ${
              pStat.configured
                ? `<button type="button" class="btn-secondary" data-clear-prov="${escapeHtml(p.id)}" title="清除此密钥">清除</button>`
                : ""
            }
          </div>
        </div>
      `;
    })
    .join("");

  el("providers-config-list")
    .querySelectorAll("[data-test-prov]")
    .forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.testProv;
        const inp = document.querySelector(`[data-key-input="${pid}"]`);
        const typedKey = inp ? inp.value.trim() : "";
        const origLabel = btn.textContent;
        btn.textContent = "测试中…";
        btn.disabled = true;
        try {
          const res = await testProvider({
            provider: pid,
            api_key: typedKey || undefined,
            base_url: pid === "custom" ? el("input-custom-url").value.trim() : undefined,
          });
          el("settings-save-feedback").textContent = res.ok
            ? `✓ ${pid}: ${res.message}`
            : `✕ ${pid}: ${res.message}`;
        } finally {
          btn.textContent = origLabel;
          btn.disabled = false;
        }
      });
    });

  el("providers-config-list")
    .querySelectorAll("[data-clear-prov]")
    .forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.clearProv;
        state.settings = await saveSettings({ keys: { [pid]: "" } });
        updateEngineStatusPill();
        renderProviderKeyRows();
        el("settings-save-feedback").textContent = `已清除 ${pid} 密钥`;
      });
    });
}

function renderSeatEditorRows() {
  const providers = Object.values(state.catalog.providers || {});
  const stances = Object.values(state.catalog.stances || {});

  el("seat-editor-list").innerHTML = state.activeSeats
    .map((seat, idx) => {
      const provOptions = providers
        .map(
          (p) =>
            `<option value="${escapeHtml(p.id)}" ${p.id === seat.provider ? "selected" : ""}>${escapeHtml(p.name.split(" (")[0])}</option>`
        )
        .join("");

      const stanceOptions = stances
        .map(
          (st) =>
            `<option value="${escapeHtml(st.id)}" ${st.id === seat.stance_id ? "selected" : ""}>${escapeHtml(st.name)}</option>`
        )
        .join("");

      return `
        <div class="seat-editor-row" data-seat-idx="${idx}">
          <input type="text" data-field="display_name" value="${escapeHtml(seat.display_name)}" placeholder="席位显示名" />
          <select data-field="provider">${provOptions}</select>
          <input type="text" data-field="model" value="${escapeHtml(seat.model)}" placeholder="模型 ID (订阅填 default)" />
          <select data-field="stance_id">${stanceOptions}</select>
          <button type="button" class="btn-secondary" data-remove-seat="${idx}" ${state.activeSeats.length <= 2 ? "disabled" : ""}>移除</button>
        </div>
      `;
    })
    .join("");

  el("seat-editor-list")
    .querySelectorAll(".seat-editor-row")
    .forEach((row) => {
      const idx = Number(row.dataset.seatIdx);
      row.querySelectorAll("[data-field]").forEach((ctrl) => {
        ctrl.addEventListener("change", () => {
          const f = ctrl.dataset.field;
          state.activeSeats[idx][f] = ctrl.value.trim();
          if (f === "provider") {
            const rec = state.catalog.providers[ctrl.value]?.recommended_models?.[0];
            if (rec) {
              state.activeSeats[idx].model = rec;
              renderSeatEditorRows();
            }
          }
          if (f === "stance_id") {
            const st = state.catalog.stances[ctrl.value];
            if (st) {
              state.activeSeats[idx].stance_name = st.name;
              state.activeSeats[idx].stance_prompt = st.prompt;
            }
          }
          renderActiveSeatsStrip();
          updateEngineStatusPill();
        });
      });
    });

  el("seat-editor-list")
    .querySelectorAll("[data-remove-seat]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.activeSeats.length <= 2) return;
        const idx = Number(btn.dataset.removeSeat);
        state.activeSeats.splice(idx, 1);
        renderSeatEditorRows();
        renderActiveSeatsStrip();
        updateEngineStatusPill();
      });
    });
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
    ollama_base_url: el("input-ollama-url").value.trim(),
    ollama_enabled: el("chk-ollama-enabled").checked,
    default_seats: state.activeSeats,
  };

  state.settings = await saveSettings(payload);
  state.subStatus = await fetchSubscriptionStatus();
  updateEngineStatusPill();
  renderActiveSeatsStrip();
  el("settings-save-feedback").textContent = "✓ 订阅路径、密钥与默认席位已保存生效！";
  setTimeout(() => closeSettingsModal(), 450);
}

init();
