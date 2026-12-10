/**
 * Bespoke Ancient Bronze / Gold-Seal SVG Icon Library & Logo A4 (浑天三辰仪)
 * Pure geometric vector icons (1.65px stroke, zero raw emojis, zero text inside Logo A4).
 */

export function LOGO_A4_SVG(uid = "nav", cls = "brand-emblem") {
  return `
    <svg viewBox="0 0 120 120" class="${cls}" aria-hidden="true">
      <defs>
        <linearGradient id="a4_gold_${uid}" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#F2D798"/>
          <stop offset="100%" stop-color="#9A6E24"/>
        </linearGradient>
      </defs>
      <rect x="4" y="4" width="112" height="112" rx="24" fill="#171412" stroke="url(#a4_gold_${uid})" stroke-width="2.4"/>
      <circle cx="60" cy="54" r="33" fill="none" stroke="url(#a4_gold_${uid})" stroke-width="3.2"/>
      <ellipse cx="60" cy="54" rx="33" ry="12" transform="rotate(-24 60 54)" fill="none" stroke="#DFBE78" stroke-width="2.3"/>
      <ellipse cx="60" cy="54" rx="13" ry="33" fill="none" stroke="#A67A2E" stroke-width="1.9"/>
      <line x1="60" y1="16" x2="60" y2="92" stroke="#F2D798" stroke-width="1.7"/>
      <circle cx="60" cy="54" r="7.8" fill="#A62B2B" stroke="#F5DDA4" stroke-width="1.7"/>
      <circle cx="58" cy="52" r="2.1" fill="#FFF0C8"/>
      <path d="M36 96 C46 88 74 88 84 96 L88 101 H32 Z" fill="url(#a4_gold_${uid})"/>
    </svg>
  `.trim();
}

export const ICONS = {
  // 议政主殿 (Imperial Chamber)
  chamber: "M3 9l9-5 9 5M5 9v9m14-9v9M9 12v6m6-6v6M3 18h18",
  // 历史卷宗 (Imperial Archive Scroll)
  archive: "M5 4h14v16H5zm3 4h8m-8 4h8m-8 4h5",
  // 度支费用 (Square-hole Bronze Coin)
  coin: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zm-2.5 6h5v5h-5z",
  // 枢机设置 (Armillary / Compass Dial)
  armillary: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zm0-2v3m0 14v3M2 12h3m14 0h3",
  // 启奏新议 (Memorial Scroll)
  scrollNew: "M6 4h11a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm3 5h6m-6 4h4",
  // 自动分工 (Tiger Tally / Hexagonal Dispatch)
  tally: "M12 3l7 4v10l-7 4-7-4V7zm0 0v18M5 7l7 4 7-4",
  // 深度思辨 (Palace Columns)
  palaceDeep: "M3 9l9-5 9 5M5 9v9m14-9v9M9 12v6m6-6v6M3 18h18",
  // 快速合议 (Swift Plume Dispatch)
  featherFast: "M20 4c-6 1-11 5-13 12l-3 4 4-3c7-2 11-7 12-13z",
  // 红蓝对抗 (Crossed Halberds)
  halberdRedBlue: "M5 19L19 5m-4 0h4v4M19 19L5 5m0 4V5h4",
  // 独立观点 (Inscribed Tablet)
  tabletPropose: "M7 4h10v16H7zm3 4h4m-4 4h4m-4 4h2",
  // 匿名互评 (Bronze Mirror)
  mirrorCritique: "M12 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm-3 12.5l-1 4h8l-1-4",
  // 回应修正 (Counter Exchange)
  exchangeRebuttal: "M7 7h10l-3-3m3 13H7l3 3",
  // 终局投票 (Ballot Urn)
  urnVote: "M5 11h14v9H5zm4-7h6v7H9z",
  // 综合裁决 (Imperial Seal)
  sealVerdict: "M9 7a3 3 0 0 1 6 0c0 1.8-1 2.5-1 4h-4c0-1.5-1-2.2-1-4zm-4 4h14v4.5H5zM4 19h16",
  // 停止廷议 (Octagonal Stop Tally)
  octagonStop: "M8 3h8l5 5v8l-5 5H8l-5-5V8zm1 6h6v6H9z",
  // 导出结论 (Thread-bound Codex)
  bookExport: "M5 3h14v18H5zm3.5 0v18M12 8h4m-4 4h4",
  // 昼夜切换 (Sun-Moon Bronze Mirror)
  sunMoon: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zm0 0v16",
  // 重新扫描 (Refresh Arc)
  refresh: "M12 4a8 8 0 1 1-7.4 5M4 4v5h5",
  // 勾验 (Check)
  check: "M5 12.5l4.2 4.2L19 7",
  // 叉闭 (Close / Remove)
  close: "M6 6l12 12M18 6L6 18",
  // 添增 (Plus)
  plus: "M12 5v14M5 12h14",
  // 收起 (Minus)
  minus: "M5 12h14",
  // 左返 (Arrow Left)
  arrowLeft: "M19 12H5m6-6l-6 6 6 6",
  // 右往 (Arrow Right)
  arrowRight: "M5 12h14m-6-6l6 6-6 6",
  // 警示 (Warning Triangle)
  warn: "M12 4l9 16H3L12 4zm0 6v4m0 3h.01",
  // 工具查证 (Bronze Caliper / Wrench)
  wrench: "M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.3 2.3-2-2 2.3-2.3z",
  // 外部接入 / MCP 枢纽 (Socket & Conduit)
  plug: "M9 3v5m6-5v5M6 8h12v3a6 6 0 0 1-12 0V8zm6 9v4",
  // 联网检索 (Globe Meridian)
  globe: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm-8.5 9h17M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9s1.3-6.3 3.8-9z",
};

export function iconSvg(name, size = 15, extraClass = "") {
  const path = ICONS[name] || ICONS.chamber;
  const cls = extraClass ? `svg-icon ${extraClass}` : "svg-icon";
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" class="${cls}" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
}
