/**
 * AgoraCouncil Token Usage & Cost Metering UI (`用量与费用`).
 * Faithfully adapts `dshx-token-cost` design principles:
 * - Disjoint 4-bucket token accounting (input + output + cacheRead + cacheWrite = total)
 * - Window presets (当天 / 当月 / 7天 / 14天 / 30天 / 90天 / 自定义) & CNY/USD toggle persisted in localStorage
 * - Account balance cards + active channel summary (API vs local subscription equivalent)
 * - Dual-axis SVG hourly chart (时间线 / 24 小时分布) with anti-overflow flex layout
 * - Fixed-percentage-width responsive Daily & Model tables with ResizeObserver dense mode
 */

import { fetchTokenCostReport } from "./api.js";
import { iconSvg } from "./icons.js";
import { escapeHtml } from "./render.js";

const PREFS_KEY = "agora_token_cost_prefs";
const FALLBACK_MAX_DAYS = 365;
const DENSE_BELOW = 640;
const TIMELINE_MAX_DAYS = 31;
const CHART_HEIGHT = 168;
const CHART_PAD_TOP = 10;
const CHART_PAD_BOTTOM = 22;
const GUTTER = 46;

function getChartPalette() {
  const theme = document.documentElement.getAttribute("data-theme") || "dark";
  if (theme === "light") {
    return {
      fresh: "rgba(155, 36, 36, 0.82)",
      cache: "rgba(181, 133, 42, 0.34)",
      cost: "#9A4E12",
    };
  }
  return {
    fresh: "rgba(223, 184, 107, 0.88)",
    cache: "rgba(223, 184, 107, 0.28)",
    cost: "#E27D48",
  };
}

const RANGE_PRESETS = [
  { days: 1, label: "当天" },
  { days: 7, label: "7 天" },
  { days: 14, label: "14 天" },
  { days: 30, label: "30 天" },
  { days: 90, label: "90 天" },
];

const METRICS = [
  { key: "input", label: "输入", width: "10%", tight: "11.5%" },
  { key: "output", label: "输出", width: "10%", tight: "11.5%" },
  { key: "cacheRead", label: "缓存读", width: "10.5%", tight: "12%", scope: "model" },
  { key: "cacheWrite", label: "缓存写", width: "10.5%", tight: "12%", scope: "model" },
  { key: "cacheTotal", label: "缓存读写", tightLabel: "缓存", width: "11%", tight: "12.5%", scope: "day" },
  { key: "total", label: "合计", width: "11%", tight: "13%", strong: true },
  { key: "calls", label: "调用", width: "9%", tight: "10%" },
  { key: "cost", label: "估算费用", tightLabel: "费用", width: "11.5%", tight: "11.5%" },
];

const DATE_WIDTH = "14%";
const DATE_WIDTH_TIGHT = "15%";

const nf = new Intl.NumberFormat("zh-CN");
const pad2 = (n) => (n < 10 ? "0" + String(n) : String(n));

export function formatCompactTokens(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (Math.abs(value) >= 1e9) return (value / 1e9).toFixed(2) + "B";
  if (Math.abs(value) >= 1e6) return (value / 1e6).toFixed(2) + "M";
  if (Math.abs(value) >= 1e4) return (value / 1e3).toFixed(1) + "K";
  if (Math.abs(value) >= 1e3) return (value / 1e3).toFixed(1) + "K";
  return String(Math.round(value));
}

export function formatMoney(usd, currency = "CNY", rate = 7.1, short = false) {
  if (typeof usd !== "number" || !Number.isFinite(usd)) return "—";
  const value = currency === "CNY" ? usd * rate : usd;
  const symbol = currency === "CNY" ? "¥" : "$";
  const abs = Math.abs(value);
  const places = short ? (abs >= 100 ? 0 : abs >= 10 ? 1 : 2) : abs >= 1000 ? 0 : 2;
  if (value > 0 && value < 0.01 && places === 2) return symbol + "<0.01";
  return symbol + value.toFixed(places);
}

function formatCount(value) {
  return typeof value === "number" && Number.isFinite(value) ? nf.format(Math.round(value)) : "—";
}

function compact(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (Math.abs(value) >= 1e9) return (value / 1e9).toFixed(2) + "B";
  if (Math.abs(value) >= 1e6) return (value / 1e6).toFixed(2) + "M";
  if (Math.abs(value) >= 1e4) return (value / 1e3).toFixed(1) + "K";
  return String(Math.round(value));
}

function compactShort(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const abs = Math.abs(value);
  if (abs < 1e4) return String(Math.round(value));
  const scale = abs >= 1e9 ? 1e9 : abs >= 1e6 ? 1e6 : 1e3;
  const suffix = scale === 1e9 ? "B" : scale === 1e6 ? "M" : "K";
  const scaled = value / scale;
  if (Math.abs(scaled) >= 100) return String(Math.round(scaled)) + suffix;
  const text = scaled.toFixed(Math.abs(scaled) >= 10 ? 1 : 2);
  return text.replace(/\.?0+$/, "") + suffix;
}

function moneyExact(usd, currency, rate) {
  if (typeof usd !== "number" || !Number.isFinite(usd)) return "—";
  const value = currency === "CNY" ? usd * rate : usd;
  return (currency === "CNY" ? "¥" : "$") + value.toFixed(4);
}

function plainCurrency(value, currency, digits = 2) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const symbol = currency === "USD" ? "$" : currency === "CNY" ? "¥" : "";
  return symbol + value.toFixed(digits) + (symbol === "" ? " " + String(currency || "") : "");
}

function formatClock(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms <= 0) return "—";
  const d = new Date(ms);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

function formatStamp(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms <= 0) return "—";
  const d = new Date(ms);
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function shortDate(key) {
  const text = typeof key === "string" ? key : "";
  if (text.length < 10) return text || "—";
  return text.slice(0, 4) === String(new Date().getFullYear()) ? text.slice(5) : text;
}

function localDayKey(date) {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

function todayKey() {
  return localDayKey(new Date());
}

function shiftDays(key, delta) {
  const [y, m, d] = key.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() + delta);
  return localDayKey(dt);
}

function isDayKey(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  return localDayKey(new Date(value + "T00:00:00")) === value;
}

function clampDays(days) {
  return Math.min(3650, Math.max(1, Math.round(days)));
}

function monthBounds(anchor = new Date()) {
  return {
    from: localDayKey(new Date(anchor.getFullYear(), anchor.getMonth(), 1)),
    to: localDayKey(new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0)),
  };
}

function rangeDays(range) {
  if (range.kind === "month") {
    const now = new Date();
    return new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
  }
  if (range.kind !== "custom") return range.days || 30;
  if (!isDayKey(range.from) || !isDayKey(range.to)) return 0;
  const [low, high] = range.from <= range.to ? [range.from, range.to] : [range.to, range.from];
  let cnt = 0;
  let cur = low;
  while (cur <= high && cnt < 4000) {
    cnt += 1;
    cur = shiftDays(cur, 1);
  }
  return cnt;
}

function rangeQuery(range) {
  if (range.kind === "month") {
    const b = monthBounds();
    return `from=${b.from}&to=${b.to}`;
  }
  if (range.kind === "custom") {
    if (!isDayKey(range.from) || !isDayKey(range.to)) return null;
    return `from=${range.from}&to=${range.to}`;
  }
  return `days=${clampDays(range.days || 30)}`;
}

function loadPrefs() {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function savePrefs(prefs) {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota/policy failures
  }
}

function readStoredRange(prefs) {
  const stored = prefs.range;
  if (stored && typeof stored === "object") {
    if (stored.kind === "custom" && isDayKey(stored.from) && isDayKey(stored.to)) {
      return { kind: "custom", from: stored.from, to: stored.to };
    }
    if (stored.kind === "month") return { kind: "month" };
    if (stored.kind === "trailing" && Number.isFinite(stored.days)) {
      return { kind: "trailing", days: clampDays(stored.days) };
    }
  }
  return { kind: "trailing", days: 30 };
}

function niceMax(value) {
  if (!(value > 0)) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  const n = value / power;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 3 ? 3 : n <= 4 ? 4 : n <= 5 ? 5 : n <= 6 ? 6 : n <= 8 ? 8 : 10;
  return step * power;
}

function axisMoney(value, currency) {
  const symbol = currency === "CNY" ? "¥" : "$";
  if (!(value > 0)) return symbol + "0";
  if (value >= 100) return symbol + Math.round(value);
  if (value >= 10) return symbol + value.toFixed(1).replace(/\.0$/, "");
  if (value >= 0.1) return symbol + value.toFixed(2).replace(/\.?0+$/, "");
  return symbol + value.toPrecision(2);
}

function emptyHour(date, hour) {
  return { date, hour, input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0, calls: 0, cost: 0, models: [] };
}

function addHour(target, row) {
  for (const field of ["input", "output", "cacheRead", "cacheWrite", "total", "calls", "cost"]) {
    target[field] += row[field] || 0;
  }
  for (const model of row.models || []) {
    const found = target.models.find((m) => m.label === model.label);
    if (found) {
      found.total += model.total;
      found.calls += model.calls;
      found.cost += model.cost;
    } else {
      target.models.push({ ...model });
    }
  }
}

function buildHourSeries(hours, mode, fromDay, toDay) {
  if (mode === "profile") {
    const points = [];
    for (let h = 0; h < 24; h += 1) points.push(emptyHour(null, h));
    for (const row of hours) {
      if (row.hour >= 0 && row.hour < 24) addHour(points[row.hour], row);
    }
    for (const p of points) p.models.sort((a, b) => b.cost - a.cost || b.total - a.total);
    return { points, clipped: false };
  }
  const lookup = new Map();
  for (const row of hours) lookup.set(`${row.date} ${row.hour}`, row);
  let start = fromDay;
  let clipped = false;
  const earliest = shiftDays(toDay, -(TIMELINE_MAX_DAYS - 1));
  if (start < earliest) {
    start = earliest;
    clipped = true;
  }
  const today = todayKey();
  const nowHour = new Date().getHours();
  const points = [];
  for (let day = start; day <= toDay && day <= today; day = shiftDays(day, 1)) {
    const last = day === today ? nowHour : 23;
    for (let h = 0; h <= last; h += 1) {
      points.push(lookup.get(`${day} ${h}`) || emptyHour(day, h));
    }
  }
  return { points, clipped };
}

function hourLabel(point) {
  const span = `${pad2(point.hour)}:00–${pad2(point.hour + 1)}:00`;
  return point.date ? `${shortDate(point.date)} ${span}` : `每天 ${span}`;
}

function metricsFor(scope) {
  return METRICS.filter((m) => m.scope === undefined || m.scope === scope);
}

function labelFor(metric, dense) {
  return dense && metric.tightLabel ? metric.tightLabel : metric.label;
}

function colgroupHtml(leading, metrics, dense) {
  const widths = leading.concat(metrics.map((m) => (dense ? m.tight : m.width)));
  return `<colgroup>${widths.map((w) => (w ? `<col style="width:${w}" />` : "<col />")).join("")}</colgroup>`;
}

function metricCellHtml(metric, row, currency, rate, dense) {
  const cls = dense ? "tc-td tc-td-tight" : "tc-td";
  const fmt = dense ? compactShort : compact;
  if (metric.key === "cost") {
    return `<td class="${cls} tc-td-cost" title="${escapeHtml(moneyExact(row.cost, currency, rate))}">${escapeHtml(formatMoney(row.cost, currency, rate, dense))}</td>`;
  }
  if (metric.key === "calls") {
    return `<td class="${cls} tc-td-muted" title="${escapeHtml(formatCount(row.calls))}">${escapeHtml(fmt(row.calls))}</td>`;
  }
  if (metric.key === "cacheTotal") {
    const val = (row.cacheRead || 0) + (row.cacheWrite || 0);
    const tip = `读 ${formatCount(row.cacheRead || 0)} · 写 ${formatCount(row.cacheWrite || 0)}`;
    return `<td class="${cls}" title="${escapeHtml(tip)}">${escapeHtml(fmt(val))}</td>`;
  }
  const blank = metric.key === "cacheWrite" && !(row.cacheWrite > 0);
  const val = row[metric.key] || 0;
  const strongCls = metric.strong ? " tc-td-strong" : "";
  return `<td class="${cls}${strongCls}"${blank ? "" : ` title="${escapeHtml(formatCount(val))}"`}>${blank ? "—" : escapeHtml(fmt(val))}</td>`;
}

function billingModeTagHtml(row) {
  const bms = Array.isArray(row.billingModes) ? row.billingModes : [];
  const tags = [];
  if (bms.includes("subscription") && bms.includes("api")) {
    tags.push(`<span class="tc-tag" title="同时包含云端 API 调用与本机订阅 CLI 折算">API+订阅</span>`);
  } else if (bms.includes("subscription")) {
    tags.push(`<span class="tc-tag tc-tag-sub" title="本机订阅免 API 扣费，此处按官方 API 牌价折算等价价值">订阅折算</span>`);
  } else if (bms.includes("local_free")) {
    tags.push(`<span class="tc-tag tc-tag-free" title="本地开源模型免费推理">本地免费</span>`);
  }
  if (Array.isArray(row.routes) && row.routes.length > 1) {
    tags.push(`<span class="tc-tag" title="${escapeHtml(row.routes.join("\n"))}">${row.routes.length} 条路由</span>`);
  }
  return tags.join("");
}

function renderModelTableHtml(rows, currency, rate, dense, showRoutes = true) {
  if (!rows || rows.length === 0) {
    return `<div class="tc-muted">该区间没有可归因的模型调用。</div>`;
  }
  const metrics = metricsFor("model");
  const thCls = dense ? "tc-th tc-th-tight" : "tc-th";
  const lblCls = dense ? "tc-td tc-td-label tc-td-tight" : "tc-td tc-td-label";
  return `
    <table class="tc-table ${dense ? "tc-table-narrow" : ""}">
      ${colgroupHtml([null], metrics, dense)}
      <thead>
        <tr>
          <th class="${thCls} tc-th-left">模型</th>
          ${metrics.map((m) => `<th class="${thCls}">${escapeHtml(labelFor(m, dense))}</th>`).join("")}
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (row) => `
          <tr>
            <td class="${lblCls}">
              <span>${escapeHtml(row.label)}</span>${showRoutes ? billingModeTagHtml(row) : ""}
            </td>
            ${metrics.map((m) => metricCellHtml(m, row, currency, rate, dense)).join("")}
          </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;
}

export function getPreferredCurrency() {
  const prefs = loadPrefs();
  return prefs.currency === "USD" ? "USD" : "CNY";
}

export function createTokenCostController(containerEl) {
  const initialPrefs = loadPrefs();
  const ctrl = {
    range: readStoredRange(initialPrefs),
    currency: initialPrefs.currency === "USD" ? "USD" : "CNY",
    hourMode: initialPrefs.hourMode === "profile" ? "profile" : "timeline",
    phase: "idle", // idle | loading | refreshing | ready | error
    data: null,
    error: "",
    expandedDays: false,
    openDayKeys: new Set(),
    panelWidth: 0,
    hoverIndex: null,
    lastSeries: null,
    requestToken: 0,
    observer: null,
  };

  function persist() {
    savePrefs({ range: ctrl.range, currency: ctrl.currency, hourMode: ctrl.hourMode });
  }

  function setupResizeObserver() {
    if (ctrl.observer || !containerEl) return;
    ctrl.panelWidth = containerEl.clientWidth || 0;
    if (typeof ResizeObserver !== "undefined") {
      let rafId = 0;
      ctrl.observer = new ResizeObserver(() => {
        if (rafId) cancelAnimationFrame(rafId);
        rafId = requestAnimationFrame(() => {
          rafId = 0;
          const w = containerEl.clientWidth || 0;
          if (w > 0 && Math.abs(w - ctrl.panelWidth) >= 8) {
            const prevDense = ctrl.panelWidth > 0 && ctrl.panelWidth < DENSE_BELOW;
            const nextDense = w < DENSE_BELOW;
            ctrl.panelWidth = w;
            if (ctrl.data && (prevDense !== nextDense || Math.abs(w - (ctrl._lastChartW || 0)) >= 24)) {
              render();
            }
          }
        });
      });
      ctrl.observer.observe(containerEl);
    }
  }

  async function load(force = false) {
    setupResizeObserver();
    const query = rangeQuery(ctrl.range);
    if (query === null) return;
    const reqId = ++ctrl.requestToken;
    ctrl.phase = ctrl.data ? "refreshing" : "loading";
    ctrl.error = "";
    render();

    try {
      const data = await fetchTokenCostReport(query, force);
      if (reqId !== ctrl.requestToken) return;
      ctrl.data = data;
      ctrl.phase = "ready";
      ctrl.hoverIndex = null;
      render();
    } catch (err) {
      if (reqId !== ctrl.requestToken) return;
      ctrl.phase = "error";
      ctrl.error = err?.message || String(err);
      render();
    }
  }

  function renderBalanceCardHtml(data, currency) {
    const balances = Array.isArray(data?.balances) ? data.balances : [];
    const channels = Array.isArray(data?.connectedChannels) ? data.connectedChannels : [];
    if (!data && ctrl.phase === "loading") {
      return `
        <div class="tc-card">
          <div class="tc-card-title">账户余额与计费通道</div>
          <div class="tc-muted">读取中…</div>
        </div>
      `;
    }
    const walletCards = balances
      .map((bal) => {
        if (!bal.available) {
          return `
            <div class="tc-wallet-box">
              <div class="tc-wallet-head">
                <strong>${escapeHtml(bal.title || bal.provider)}</strong>
                <span class="tc-badge tc-badge-warn">读取失败</span>
              </div>
              <div class="tc-error-text">${escapeHtml(bal.reason || "余额不可用")}</div>
            </div>
          `;
        }
        const curList = Array.isArray(bal.currencies) ? bal.currencies : [];
        const primary = curList.find((c) => c.currency === currency) || curList[0];
        const unit = primary?.currency || "";
        const rest = curList.filter((c) => c !== primary);
        const splitParts = [];
        if (primary) {
          if (primary.granted > 0 || bal.provider === "deepseek" || bal.provider === "siliconflow") {
            splitParts.push(`赠送 ${plainCurrency(primary.granted, unit)}`);
          }
          if (primary.toppedUp > 0 || bal.provider === "deepseek" || bal.provider === "siliconflow") {
            splitParts.push(`充值/总额 ${plainCurrency(primary.toppedUp, unit)}`);
          }
        }
        return `
          <div class="tc-wallet-box">
            <div class="tc-wallet-head">
              <strong>${escapeHtml(bal.title || bal.provider)}</strong>
              <span class="tc-badge ${bal.isAvailable ? "tc-badge-ok" : "tc-badge-warn"}">${bal.isAvailable ? "可用" : "余额不足"}</span>
            </div>
            <div class="tc-wallet-amount">${primary ? escapeHtml(plainCurrency(primary.total, unit)) : "—"}</div>
            ${splitParts.length ? `<div class="tc-note">${escapeHtml(splitParts.join("  ·  "))}</div>` : ""}
            ${rest.length ? `<div class="tc-note">另有 ${escapeHtml(rest.map((r) => plainCurrency(r.total, r.currency)).join("  ·  "))}</div>` : ""}
          </div>
        `;
      })
      .join("");

    const channelLine =
      channels.length > 0
        ? `<div class="tc-note">当前已连接计费通道：<strong>${escapeHtml(channels.join(" · "))}</strong>。本机订阅不扣 API 余额，下方将按官方 API 牌价为你折算等价价值；如需直读云端钱包余额，可在设置页配置 DeepSeek / OpenRouter / 硅基流动密钥。</div>`
        : balances.length === 0
          ? `<div class="tc-note">尚未配置支持直读余额的平台密钥（DeepSeek / OpenRouter / 硅基流动）。前往「模型与连接设置」配置后，此处将自动显示实时钱包余额。</div>`
          : "";

    return `
      <div class="tc-card">
        <div class="tc-card-title">账户余额与计费通道</div>
        ${walletCards ? `<div class="tc-wallets-grid">${walletCards}</div>` : ""}
        ${channelLine}
      </div>
    `;
  }

  function renderSummaryHtml(usage, currency) {
    const total = usage.total || {};
    const meta = usage.meta || {};
    const rate = meta.usdToCny || 7.1;
    const other = currency === "CNY" ? "USD" : "CNY";
    const billedInput = (total.input || 0) + (total.cacheRead || 0) + (total.cacheWrite || 0);
    const cacheShare = billedInput > 0 ? Math.round(((total.cacheRead || 0) / billedInput) * 100) : 0;

    const apiCost = total.apiCost || 0;
    const subCost = total.subCost || 0;
    let costSubHint = `≈ ${formatMoney(total.cost || 0, other, rate)}`;
    if (apiCost > 0 && subCost > 0) {
      costSubHint += ` · API ${formatMoney(apiCost, currency, rate)} / 订阅折算 ${formatMoney(subCost, currency, rate)}`;
    } else if (subCost > 0 && apiCost === 0) {
      costSubHint += ` · 全部为订阅折算（免 API 费）`;
    } else if (apiCost > 0) {
      costSubHint += ` · API 计费`;
    }

    return `
      <div class="tc-card corner-gold">
        <div class="tc-card-title">区间汇总</div>
        <div class="tc-metrics-grid">
          <div class="tc-metric">
            <div class="tc-metric-label">估算费用</div>
            <div class="tc-metric-value tc-cost-accent">${escapeHtml(formatMoney(total.cost || 0, currency, rate))}</div>
            <div class="tc-metric-hint">${escapeHtml(costSubHint)}</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">合计 token</div>
            <div class="tc-metric-value">${escapeHtml(compact(total.total || 0))}</div>
            <div class="tc-metric-hint">${escapeHtml(formatCount(total.total || 0))} tokens（入 ${escapeHtml(compact(total.input || 0))} / 出 ${escapeHtml(compact(total.output || 0))}）</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">模型调用</div>
            <div class="tc-metric-value">${escapeHtml(formatCount(total.calls || 0))}</div>
            <div class="tc-metric-hint">${escapeHtml(formatCount(total.sessions || 0))} 场讨论 · ${escapeHtml(formatCount(usage.dayCount || 0))} 个活跃日</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">缓存命中率</div>
            <div class="tc-metric-value">${cacheShare}%</div>
            <div class="tc-metric-hint">${escapeHtml(formatCount(total.cacheRead || 0))} 命中 / ${escapeHtml(formatCount(Math.max(0, billedInput - (total.cacheRead || 0))))} 未命中</div>
          </div>
        </div>
        ${
          total.reasoning > 0
            ? `<div class="tc-note">另有推理（思考）token ${escapeHtml(formatCount(total.reasoning))}，按厂商口径已计入输出 token，未重复累加至合计。</div>`
            : ""
        }
      </div>
    `;
  }

  function renderHourlyChartHtml(usage, currency) {
    const palette = getChartPalette();
    const hours = Array.isArray(usage.hours) ? usage.hours : [];
    const rate = usage.meta?.usdToCny || 7.1;
    const conv = currency === "CNY" ? rate : 1;
    const mode = ctrl.hourMode;
    const windowDays = usage.windowDays || 1;
    const series = buildHourSeries(hours, mode, usage.fromDay, usage.toDay);
    ctrl.lastSeries = { series, hours, currency, rate, mode, windowDays };

    const points = series.points;
    const n = points.length;
    const boxW = ctrl.panelWidth > 0 ? Math.max(280, ctrl.panelWidth - 40) : 640;
    ctrl._lastChartW = ctrl.panelWidth;
    const plotWidth = Math.max(120, boxW - 2 * GUTTER);
    const step = n > 0 ? Math.max(mode === "profile" ? 1 : 6, plotWidth / n) : 1;
    const svgWidth = Math.max(plotWidth, n * step);
    const bottom = CHART_HEIGHT - CHART_PAD_BOTTOM;
    const plotH = bottom - CHART_PAD_TOP;

    let tokPeak = 0;
    let costPeak = 0;
    for (const p of points) {
      if (p.total > tokPeak) tokPeak = p.total;
      if (p.cost * conv > costPeak) costPeak = p.cost * conv;
    }
    const tokMax = niceMax(tokPeak);
    const costMax = niceMax(costPeak);
    const yTok = (v) => bottom - (v / tokMax) * plotH;
    const yCost = (v) => bottom - (v / costMax) * plotH;

    let active = 0;
    let sumTok = 0;
    let sumCost = 0;
    let peakCost = null;
    let peakTok = null;
    for (const row of hours) {
      if (!(row.calls > 0)) continue;
      active += 1;
      sumTok += row.total;
      sumCost += row.cost;
      if (peakCost === null || row.cost > peakCost.cost) peakCost = row;
      if (peakTok === null || row.total > peakTok.total) peakTok = row;
    }
    ctrl.lastSeries.peakCost = peakCost;

    const fractions = [0, 0.5, 1];
    const svgParts = [];

    for (const f of fractions) {
      const y = bottom - f * plotH;
      svgParts.push(`<line x1="0" x2="${svgWidth}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(127,127,127,${f === 0 ? "0.35" : "0.15"})" stroke-width="1" />`);
    }

    const gap = step >= 8 ? 2 : step >= 5 ? 1 : 0.5;
    const barW = Math.max(1, step - gap);
    points.forEach((p, i) => {
      const x = i * step + (step - barW) / 2;
      if (p.total > 0) {
        const freshTok = Math.max(0, p.total - (p.cacheRead || 0));
        const yFresh = yTok(freshTok);
        const yAll = yTok(p.total);
        svgParts.push(`<rect class="tc-bar-seg" data-bar-idx="${i}" x="${x.toFixed(1)}" y="${yFresh.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, bottom - yFresh).toFixed(1)}" fill="${palette.fresh}" />`);
        if (yFresh - yAll > 0.2) {
          svgParts.push(`<rect class="tc-bar-seg" data-bar-idx="${i}" x="${x.toFixed(1)}" y="${yAll.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, yFresh - yAll).toFixed(1)}" fill="${palette.cache}" />`);
        }
      }
      svgParts.push(`<rect class="tc-hover-col" data-hour-idx="${i}" x="${(i * step).toFixed(1)}" y="0" width="${step.toFixed(1)}" height="${bottom}" fill="transparent" />`);
    });

    if (n > 0 && costPeak > 0) {
      const coords = points.map((p, i) => `${(i * step + step / 2).toFixed(1)},${yCost(p.cost * conv).toFixed(1)}`);
      svgParts.push(`<polyline points="${coords.join(" ")}" fill="none" stroke="${palette.cost}" stroke-width="1.6" stroke-linejoin="round" pointer-events="none" />`);
      svgParts.push(`<circle id="tc-hover-dot" cx="0" cy="0" r="3" fill="${palette.cost}" pointer-events="none" style="display:none" />`);
    }

    if (mode === "profile") {
      const every = step * 3 >= 30 ? 3 : 6;
      points.forEach((p, i) => {
        if (p.hour % every !== 0) return;
        svgParts.push(`<text x="${(i * step + step / 2).toFixed(1)}" y="${CHART_HEIGHT - 6}" text-anchor="middle" class="tc-axis-text">${p.hour}时</text>`);
      });
    } else {
      const dayWidth = 24 * step;
      const dayEvery = Math.max(1, Math.ceil(48 / dayWidth));
      const hourEvery = dayWidth >= 360 ? 3 : dayWidth >= 180 ? 6 : dayWidth >= 110 ? 12 : 0;
      let dayIndex = 0;
      points.forEach((p, i) => {
        const x = i * step + step / 2;
        if (p.hour === 0 || i === 0) {
          if (dayIndex % dayEvery === 0) {
            svgParts.push(`<text x="${Math.max(x, i === 0 ? 14 : x).toFixed(1)}" y="${CHART_HEIGHT - 6}" text-anchor="${i === 0 ? "start" : "middle"}" class="tc-axis-text tc-axis-day">${escapeHtml(shortDate(p.date))}</text>`);
            svgParts.push(`<line x1="${(i * step).toFixed(1)}" x2="${(i * step).toFixed(1)}" y1="${CHART_PAD_TOP}" y2="${bottom}" stroke="rgba(127,127,127,0.18)" stroke-dasharray="2 3" />`);
          }
          dayIndex += 1;
        } else if (hourEvery > 0 && p.hour % hourEvery === 0 && windowDays <= 31) {
          svgParts.push(`<text x="${x.toFixed(1)}" y="${CHART_HEIGHT - 6}" text-anchor="middle" class="tc-axis-text">${pad2(p.hour)}</text>`);
        }
      });
    }

    const gutterSvg = (side) => `
      <svg width="${GUTTER}" height="${CHART_HEIGHT}" style="flex:0 0 auto;display:block">
        ${fractions
          .map((f) => {
            const label =
              side === "left"
                ? tokMax * f < 10
                  ? String(+(tokMax * f).toFixed(1))
                  : compactShort(tokMax * f)
                : axisMoney(costMax * f, currency);
            return `<text x="${side === "left" ? GUTTER - 6 : 6}" y="${(bottom - f * plotH + 3.5).toFixed(1)}" text-anchor="${side === "left" ? "end" : "start"}" class="tc-axis-text ${side === "right" ? "tc-axis-cost" : ""}">${escapeHtml(label)}</text>`;
          })
          .join("")}
      </svg>
    `;

    ctrl.lastSeries.step = step;
    ctrl.lastSeries.yCost = yCost;
    ctrl.lastSeries.conv = conv;

    const focusHtml = formatFocusHtml(null);

    return `
      <div class="tc-card">
        <div class="tc-card-head-row">
          <div class="tc-card-title" style="margin-bottom:0">按小时用量</div>
          <div class="tc-chip-row">
            <button type="button" class="tc-chip ${mode === "timeline" ? "active" : ""}" data-hour-mode="timeline">时间线</button>
            <button type="button" class="tc-chip ${mode === "profile" ? "active" : ""}" data-hour-mode="profile">24 小时分布</button>
          </div>
        </div>
        <div class="tc-metrics-grid" style="margin-bottom:12px">
          <div class="tc-metric">
            <div class="tc-metric-label">最贵的一小时</div>
            <div class="tc-metric-value tc-cost-accent">${peakCost ? escapeHtml(formatMoney(peakCost.cost, currency, rate)) : "—"}</div>
            <div class="tc-metric-hint">${peakCost ? escapeHtml(`${hourLabel(peakCost)} · ${compact(peakCost.total)}`) : "无调用"}</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">单小时最多 token</div>
            <div class="tc-metric-value">${peakTok ? escapeHtml(compact(peakTok.total)) : "—"}</div>
            <div class="tc-metric-hint">${peakTok ? escapeHtml(`${hourLabel(peakTok)} · ${formatMoney(peakTok.cost, currency, rate)}`) : "无调用"}</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">活跃小时均值</div>
            <div class="tc-metric-value">${active > 0 ? escapeHtml(compact(Math.round(sumTok / active))) : "—"}</div>
            <div class="tc-metric-hint">${active > 0 ? escapeHtml(`≈ ${formatMoney(sumCost / active, currency, rate)} / 小时`) : "无调用"}</div>
          </div>
          <div class="tc-metric">
            <div class="tc-metric-label">活跃小时数</div>
            <div class="tc-metric-value">${escapeHtml(formatCount(active))}</div>
            <div class="tc-metric-hint">区间共 ${escapeHtml(formatCount(windowDays * 24))} 小时</div>
          </div>
        </div>
        <div class="tc-chart-row" id="tc-chart-row">
          ${gutterSvg("left")}
          <div class="tc-chart-scroll" id="tc-chart-scroll">
            <svg width="${svgWidth.toFixed(1)}" height="${CHART_HEIGHT}" style="display:block" role="img" aria-label="按小时的 token 用量与估算费用">
              ${svgParts.join("")}
            </svg>
          </div>
          ${gutterSvg("right")}
        </div>
        <div class="tc-legend-row">
          <span><i class="tc-legend-box" style="background:${palette.fresh}"></i>输入 + 输出 + 缓存写</span>
          <span><i class="tc-legend-box" style="background:${palette.cache}"></i>缓存读</span>
          <span><i class="tc-legend-line" style="background:${palette.cost}"></i>估算费用（右轴）</span>
        </div>
        <div class="tc-focus-bar" id="tc-focus-bar">${focusHtml}</div>
        ${series.clipped ? `<div class="tc-note">时间线最多显示最近 ${TIMELINE_MAX_DAYS} 天；更长的区间可切到「24 小时分布」看整体规律。</div>` : ""}
      </div>
    `;
  }

  function formatFocusHtml(hoverIdx) {
    const ls = ctrl.lastSeries;
    if (!ls) return "悬停柱子查看该小时明细";
    const { series, currency, rate, mode, windowDays, peakCost } = ls;
    const points = series.points;
    const focus =
      hoverIdx !== null && points[hoverIdx]
        ? points[hoverIdx]
        : mode === "profile"
          ? points.reduce((best, p) => (best === null || p.cost > best.cost ? p : best), null)
          : peakCost;
    if (!focus || !(focus.calls > 0)) {
      const txt = hoverIdx !== null && points[hoverIdx] ? `${hourLabel(points[hoverIdx])} · 无调用` : "悬停柱子查看该小时明细";
      return `<div>${escapeHtml(txt)}</div>`;
    }
    const parts = [
      (hoverIdx === null ? "峰值 · " : "") + hourLabel(focus),
      `${compact(focus.total)} tokens`,
      formatMoney(focus.cost, currency, rate),
      `${formatCount(focus.calls)} 次调用`,
    ];
    if (mode === "profile" && windowDays > 1) {
      parts.push(`日均 ${compact(Math.round(focus.total / windowDays))} / ${formatMoney(focus.cost / windowDays, currency, rate)}`);
    }
    const models = (focus.models || []).slice(0, 4);
    return `
      <div>${escapeHtml(parts.join(" · "))}</div>
      ${
        models.length > 0
          ? `<div class="tc-focus-models">${escapeHtml(
              models.map((m) => `${m.label} ${compact(m.total)} / ${formatMoney(m.cost, currency, rate)}`).join("  ·  ")
            )}</div>`
          : ""
      }
    `;
  }

  function renderDailyTableHtml(usage, currency, dense) {
    const dayList = Array.isArray(usage.days) ? usage.days : [];
    const rate = usage.meta?.usdToCny || 7.1;
    const shown = ctrl.expandedDays ? dayList : dayList.slice(0, 10);
    const dayMetrics = metricsFor("day");
    const thCls = dense ? "tc-th tc-th-tight" : "tc-th";
    const dateCls = dense ? "tc-td tc-td-tight tc-td-date" : "tc-td tc-td-date";
    const lblCls = dense ? "tc-td tc-td-label tc-td-tight tc-td-muted" : "tc-td tc-td-label tc-td-muted";

    if (dayList.length === 0) {
      return `
        <div class="tc-card">
          <div class="tc-card-title">每日用量</div>
          <div class="tc-muted">该区间没有真实模型调用记录（离线演示沙盒不计入费用统计）。</div>
        </div>
      `;
    }

    const bodyRows = shown
      .map((day) => {
        const isOpen = ctrl.openDayKeys.has(day.date);
        const top = day.models && day.models.length > 0 ? day.models[0] : null;
        const others = (day.models?.length || 0) - 1;
        const mainRow = `
          <tr class="tc-day-row" data-day-toggle="${escapeHtml(day.date)}">
            <td class="${dateCls}" title="${escapeHtml(day.date)}">
              <span class="tc-caret">${day.models?.length ? (isOpen ? "▾" : "▸") : "·"}</span>${escapeHtml(shortDate(day.date))}
            </td>
            <td class="${lblCls}" title="${escapeHtml((day.models || []).map((m) => m.label).join("\n"))}">
              ${top ? `${escapeHtml(top.label)}${others > 0 ? `<span class="tc-others"> +${others}</span>` : ""}` : "—"}
            </td>
            ${dayMetrics.map((m) => metricCellHtml(m, day, currency, rate, dense)).join("")}
          </tr>
        `;
        const expandRow = isOpen
          ? `<tr class="tc-day-detail-row"><td colspan="${2 + dayMetrics.length}" class="tc-day-detail-cell">${renderModelTableHtml(day.models, currency, rate, dense, true)}</td></tr>`
          : "";
        return mainRow + expandRow;
      })
      .join("");

    return `
      <div class="tc-card">
        <div class="tc-card-title">每日用量（点击日期展开模型明细）</div>
        <table class="tc-table ${dense ? "tc-table-narrow" : ""}">
          ${colgroupHtml([dense ? DATE_WIDTH_TIGHT : DATE_WIDTH, null], dayMetrics, dense)}
          <thead>
            <tr>
              <th class="${thCls} tc-th-left">日期</th>
              <th class="${thCls} tc-th-left">${dense ? "模型" : "主要模型"}</th>
              ${dayMetrics.map((m) => `<th class="${thCls}">${escapeHtml(labelFor(m, dense))}</th>`).join("")}
            </tr>
          </thead>
          <tbody>${bodyRows}</tbody>
        </table>
        ${
          dayList.length > 10
            ? `<div style="margin-top:10px;text-align:center"><button type="button" class="btn-secondary" id="tc-btn-expand-days">${ctrl.expandedDays ? "收起" : `展开全部 ${dayList.length} 天`}</button></div>`
            : ""
        }
      </div>
    `;
  }

  function renderFootnotesHtml(usage, maxDays) {
    const meta = usage.meta || {};
    const ratePart = meta.rateIsFallback
      ? "（内置默认值）"
      : Number.isFinite(meta.rateFetchedAt) && meta.rateFetchedAt > 0
        ? `（${meta.rateSource || "未知来源"}，${formatStamp(meta.rateFetchedAt)} 更新）`
        : "";
    const warnings = [];
    if (meta.rateIsFallback) {
      warnings.push(`<div class="tc-warn-text">汇率取自内置默认值 ¥${escapeHtml(String(meta.rateFallback ?? 7.1))}，联网获取失败；人民币金额可能有偏差，恢复联网后点「重新统计」即可更新。</div>`);
    }
    if (usage.truncated) {
      warnings.push(`<div class="tc-warn-text">所选区间超过 ${maxDays} 天，只统计了最近的 ${maxDays} 天（${escapeHtml(usage.fromDay)} → ${escapeHtml(usage.toDay)}）。</div>`);
    }
    if (Array.isArray(meta.unpricedModels) && meta.unpricedModels.length > 0) {
      warnings.push(`<div class="tc-warn-text">有 ${meta.unpricedModels.length} 个模型未在内置价目表中，费用按 0 计：${escapeHtml(meta.unpricedModels.join("、"))}</div>`);
    }
    return `
      <div class="tc-note tc-footnotes">
        <div>费用按各厂商公开 API 牌价估算，并非实际账单；本机订阅 CLI（Codex / Claude Code / Antigravity）按对应模型官方 API 牌价折算等价价值，实际不产生 API 扣费。</div>
        <div>牌价核对于 ${escapeHtml(meta.pricesAsOf || "—")}；汇率 1 USD = ¥${escapeHtml((meta.usdToCny || 7.1).toFixed(4))}${escapeHtml(ratePart)}。已统计本机 ${escapeHtml(formatCount(meta.sessionsOnDisk || 0))} 场会话${meta.routeCount ? `、${meta.routeCount} 条 provider 路由` : ""}；合计 token 为输入、输出、缓存读、缓存写四项之和（离线演示沙盒不计入）。</div>
        <div>人民币金额按上述汇率折算；通义千问、DeepSeek、智谱、Kimi 等以人民币定价的模型按其公布的人民币价目直算，不受汇率波动影响。</div>
        ${warnings.join("")}
      </div>
    `;
  }

  function render() {
    if (!containerEl) return;
    const data = ctrl.data;
    const usage = data?.usage;
    const meta = usage?.meta;
    const busy = ctrl.phase === "loading" || ctrl.phase === "refreshing";
    const maxDays = meta && Number.isFinite(meta.maxDays) ? meta.maxDays : FALLBACK_MAX_DAYS;
    const dense = ctrl.panelWidth > 0 && ctrl.panelWidth < DENSE_BELOW;

    let statusLine = "正在准备用量统计…";
    if (ctrl.phase === "loading") {
      statusLine = "正在统计本机会话日志与实时汇率…";
    } else if (usage && usage.available && meta) {
      const parts = [];
      if (ctrl.range.kind === "custom" && usage.fromDay) {
        parts.push(`${usage.fromDay} → ${usage.toDay}（${formatCount(usage.windowDays)} 天）`);
      }
      parts.push(`已索引 ${formatCount(meta.sessionsIndexed)} 场会话`);
      parts.push(`用时 ${((meta.scanMs || 0) / 1000).toFixed(2)}s`);
      parts.push(`更新于 ${formatClock(data.at)}`);
      statusLine = parts.join(" · ");
    } else if (data?.at) {
      statusLine = `更新于 ${formatClock(data.at)}`;
    }

    const rangeChipsHtml = [
      `<button type="button" class="tc-chip ${ctrl.range.kind === "trailing" && ctrl.range.days === 1 ? "active" : ""}" data-range-days="1">当天</button>`,
      `<button type="button" class="tc-chip ${ctrl.range.kind === "month" ? "active" : ""}" data-range-month="1">当月</button>`,
      ...RANGE_PRESETS.slice(1).map(
        (p) =>
          `<button type="button" class="tc-chip ${ctrl.range.kind === "trailing" && ctrl.range.days === p.days ? "active" : ""}" data-range-days="${p.days}">${escapeHtml(p.label)}</button>`
      ),
      `<button type="button" class="tc-chip ${ctrl.range.kind === "custom" ? "active" : ""}" data-range-custom="1">自定义</button>`,
    ].join("");

    const customRangeHtml =
      ctrl.range.kind === "custom"
        ? `
        <div class="tc-custom-range-row">
          <input id="tc-date-from" type="date" class="tc-date-input" value="${escapeHtml(ctrl.range.from || "")}" max="${escapeHtml(ctrl.range.to || "")}" aria-label="起始日期" />
          <span class="tc-muted">至</span>
          <input id="tc-date-to" type="date" class="tc-date-input" value="${escapeHtml(ctrl.range.to || "")}" min="${escapeHtml(ctrl.range.from || "")}" aria-label="结束日期" />
          ${rangeDays(ctrl.range) > maxDays ? `<span class="tc-warn-text">最长 ${maxDays} 天，将只统计最近的 ${maxDays} 天</span>` : ""}
        </div>`
        : "";

    containerEl.innerHTML = `
      <div class="tc-panel ${dense ? "tc-panel-dense" : ""}">
        <div class="settings-page-header" style="margin-bottom:0">
          <div>
            <h1 id="usage-heading">度支司 · 用量与费用</h1>
            <p class="settings-page-sub">${escapeHtml(statusLine)}</p>
          </div>
          <div class="settings-header-actions">
            <button id="tc-btn-refresh" type="button" class="btn-secondary" ${busy ? "disabled" : ""}>${iconSvg("refresh", 14)}<span>${busy ? "统计中…" : "重新统计"}</span></button>
          </div>
        </div>

        <div class="tc-filters">
          <div class="tc-filter-row">
            <span class="tc-filter-label">区间</span>
            <div class="tc-chip-row">${rangeChipsHtml}</div>
          </div>
          ${customRangeHtml}
          <div class="tc-filter-row">
            <span class="tc-filter-label">计价货币</span>
            <div class="tc-chip-row">
              <button type="button" class="tc-chip ${ctrl.currency === "CNY" ? "active" : ""}" data-currency="CNY">¥ 人民币</button>
              <button type="button" class="tc-chip ${ctrl.currency === "USD" ? "active" : ""}" data-currency="USD">$ 美元</button>
            </div>
          </div>
        </div>

        ${renderBalanceCardHtml(data, ctrl.currency)}

        ${ctrl.phase === "error" ? `<div class="tc-card"><div class="tc-error-text">读取失败：${escapeHtml(ctrl.error)}</div></div>` : ""}
        ${usage && usage.available === false ? `<div class="tc-card"><div class="tc-error-text">${escapeHtml(usage.reason || "统计不可用")}</div></div>` : ""}

        ${
          usage && usage.available
            ? `
          ${renderSummaryHtml(usage, ctrl.currency)}
          ${renderHourlyChartHtml(usage, ctrl.currency)}
          ${renderDailyTableHtml(usage, ctrl.currency, dense)}
          <div class="tc-card">
            <div class="tc-card-title">按模型汇总</div>
            ${renderModelTableHtml(usage.models || [], ctrl.currency, meta?.usdToCny || 7.1, dense, true)}
          </div>
          ${renderFootnotesHtml(usage, maxDays)}
        `
            : ""
        }
      </div>
    `;

    bindRenderedEvents();
  }

  function bindRenderedEvents() {
    containerEl.querySelector("#tc-btn-refresh")?.addEventListener("click", () => load(true));

    containerEl.querySelectorAll("[data-range-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ctrl.range = { kind: "trailing", days: Number(btn.dataset.rangeDays) || 30 };
        persist();
        load(false);
      });
    });

    containerEl.querySelector("[data-range-month]")?.addEventListener("click", () => {
      ctrl.range = { kind: "month" };
      persist();
      load(false);
    });

    containerEl.querySelector("[data-range-custom]")?.addEventListener("click", () => {
      if (ctrl.range.kind !== "custom") {
        const to = todayKey();
        const span = Math.max(1, rangeDays(ctrl.range));
        ctrl.range = { kind: "custom", from: shiftDays(to, -(span - 1)), to };
        persist();
        load(false);
      }
    });

    const onDateChange = () => {
      const f = containerEl.querySelector("#tc-date-from")?.value || "";
      const t = containerEl.querySelector("#tc-date-to")?.value || "";
      ctrl.range = { kind: "custom", from: f, to: t };
      persist();
      if (isDayKey(f) && isDayKey(t)) {
        load(false);
      } else {
        render();
      }
    };
    containerEl.querySelector("#tc-date-from")?.addEventListener("change", onDateChange);
    containerEl.querySelector("#tc-date-to")?.addEventListener("change", onDateChange);

    containerEl.querySelectorAll("[data-currency]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ctrl.currency = btn.dataset.currency === "USD" ? "USD" : "CNY";
        persist();
        render();
      });
    });

    containerEl.querySelectorAll("[data-hour-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ctrl.hourMode = btn.dataset.hourMode === "profile" ? "profile" : "timeline";
        persist();
        render();
      });
    });

    containerEl.querySelectorAll("[data-day-toggle]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const dKey = tr.dataset.dayToggle;
        if (ctrl.openDayKeys.has(dKey)) ctrl.openDayKeys.delete(dKey);
        else ctrl.openDayKeys.add(dKey);
        render();
      });
    });

    containerEl.querySelector("#tc-btn-expand-days")?.addEventListener("click", () => {
      ctrl.expandedDays = !ctrl.expandedDays;
      render();
    });

    // Scroll timeline to newest hour (right end) & bind hover feedback
    const scrollEl = containerEl.querySelector("#tc-chart-scroll");
    if (scrollEl && ctrl.hourMode === "timeline") {
      scrollEl.scrollLeft = scrollEl.scrollWidth;
    }

    const focusBar = containerEl.querySelector("#tc-focus-bar");
    const hoverDot = containerEl.querySelector("#tc-hover-dot");
    const chartRow = containerEl.querySelector("#tc-chart-row");
    const barSegs = containerEl.querySelectorAll(".tc-bar-seg");
    const hoverCols = containerEl.querySelectorAll(".tc-hover-col");

    const setHover = (idx) => {
      ctrl.hoverIndex = idx;
      hoverCols.forEach((c) => {
        c.setAttribute("fill", Number(c.dataset.hourIdx) === idx ? "rgba(127,127,127,0.12)" : "transparent");
      });
      barSegs.forEach((b) => {
        b.setAttribute("opacity", idx === null || Number(b.dataset.barIdx) === idx ? "1" : "0.52");
      });
      if (hoverDot && ctrl.lastSeries) {
        if (idx !== null && ctrl.lastSeries.series.points[idx]) {
          const p = ctrl.lastSeries.series.points[idx];
          hoverDot.setAttribute("cx", (idx * ctrl.lastSeries.step + ctrl.lastSeries.step / 2).toFixed(1));
          hoverDot.setAttribute("cy", ctrl.lastSeries.yCost(p.cost * ctrl.lastSeries.conv).toFixed(1));
          hoverDot.style.display = "";
        } else {
          hoverDot.style.display = "none";
        }
      }
      if (focusBar) {
        focusBar.innerHTML = formatFocusHtml(idx);
      }
    };

    hoverCols.forEach((col) => {
      col.addEventListener("mouseenter", () => setHover(Number(col.dataset.hourIdx)));
    });
    chartRow?.addEventListener("mouseleave", () => setHover(null));
  }

  return {
    open(force = false) {
      load(force);
    },
    refreshIfVisible(isVisible) {
      if (isVisible) load(false);
    },
    rerender() {
      if (ctrl.data) render();
    },
    getCurrency() {
      return ctrl.currency;
    },
  };
}
