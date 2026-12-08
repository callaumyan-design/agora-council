/**
 * Safe, zero-dependency GFM Markdown renderer & SVG consensus visualizers.
 */

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatInline(escapedLine) {
  return escapedLine
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

/**
 * Render structured Markdown (headings, tables, blockquotes, lists, fenced code, hr) safely.
 */
export function renderMarkdown(mdText) {
  if (!mdText) return "";
  const lines = String(mdText).replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let inCode = false;
  let codeLines = [];
  let inUl = false;
  let inOl = false;
  let tableLines = [];

  const flushLists = () => {
    if (inUl) {
      out.push("</ul>");
      inUl = false;
    }
    if (inOl) {
      out.push("</ol>");
      inOl = false;
    }
  };

  const flushTable = () => {
    if (tableLines.length === 0) return;
    if (tableLines.length >= 2) {
      const parseRow = (r) =>
        r
          .trim()
          .replace(/^\||\|$/g, "")
          .split("|")
          .map((c) => formatInline(escapeHtml(c.trim())));

      const headers = parseRow(tableLines[0]);
      const bodyRows = tableLines.slice(2).map(parseRow);
      let html = '<div class="md-table-wrap"><table><thead><tr>';
      for (const h of headers) html += `<th>${h}</th>`;
      html += "</tr></thead><tbody>";
      for (const row of bodyRows) {
        html += "<tr>";
        for (const cell of row) html += `<td>${cell}</td>`;
        html += "</tr>";
      }
      html += "</tbody></table></div>";
      out.push(html);
    } else {
      for (const l of tableLines) out.push(`<p>${formatInline(escapeHtml(l))}</p>`);
    }
    tableLines = [];
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();

    if (trimmed.startsWith("```")) {
      flushLists();
      flushTable();
      if (!inCode) {
        inCode = true;
        codeLines = [];
      } else {
        out.push(`<pre style="background:var(--bg-subtle);padding:12px;border-radius:6px;overflow-x:auto;"><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
        inCode = false;
      }
      continue;
    }

    if (inCode) {
      codeLines.push(rawLine);
      continue;
    }

    // Table detection
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      flushLists();
      tableLines.push(trimmed);
      continue;
    } else {
      flushTable();
    }

    if (!trimmed) {
      flushLists();
      continue;
    }

    if (/^---+$/.test(trimmed)) {
      flushLists();
      out.push("<hr />");
      continue;
    }

    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      flushLists();
      const lvl = Math.min(4, hMatch[1].length + 1);
      out.push(`<h${lvl}>${formatInline(escapeHtml(hMatch[2]))}</h${lvl}>`);
      continue;
    }

    if (trimmed.startsWith(">")) {
      flushLists();
      const quoteBody = trimmed.replace(/^>\s?/, "");
      out.push(`<blockquote>${formatInline(escapeHtml(quoteBody))}</blockquote>`);
      continue;
    }

    const ulMatch = trimmed.match(/^[-*]\s+(.+)$/);
    if (ulMatch) {
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
      if (!inUl) {
        out.push("<ul>");
        inUl = true;
      }
      out.push(`<li>${formatInline(escapeHtml(ulMatch[1]))}</li>`);
      continue;
    }

    const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
    if (olMatch) {
      if (inUl) {
        out.push("</ul>");
        inUl = false;
      }
      if (!inOl) {
        out.push("<ol>");
        inOl = true;
      }
      out.push(`<li>${formatInline(escapeHtml(olMatch[1]))}</li>`);
      continue;
    }

    flushLists();
    out.push(`<p>${formatInline(escapeHtml(trimmed))}</p>`);
  }

  flushLists();
  flushTable();
  return out.join("\n");
}

/**
 * Render Borda Count & 4D Criteria Scoreboard HTML.
 */
export function renderBordaLeaderboard(scoreboard) {
  if (!scoreboard || !scoreboard.leaderboard || scoreboard.leaderboard.length === 0) {
    return '<div style="font-size:13px;color:var(--ink-muted);">等待盲评计分完成…</div>';
  }

  return scoreboard.leaderboard
    .map((row, idx) => {
      const c = row.criteria || {};
      return `
        <div class="borda-row">
          <div class="borda-row-top">
            <div>
              <strong>#${idx + 1} · 方案 ${escapeHtml(row.alias)}</strong>
              <span style="color:var(--ink-secondary);margin-left:6px;">
                ${escapeHtml(row.display_name)} · ${escapeHtml(row.stance_name)}
              </span>
            </div>
            <span style="font-family:var(--font-mono);font-weight:700;color:var(--accent-primary);">
              ${row.composite_score} 分
            </span>
          </div>
          <div class="borda-bar-track">
            <div class="borda-bar-fill" style="width:${Math.max(8, Math.min(100, row.composite_score))}%;"></div>
          </div>
          <div class="borda-submetrics">
            <span>Borda积分:${row.borda_points}</span>
            <span>首选票:${row.first_place_votes}</span>
            <span>逻辑:${c.logic ?? "-"}</span>
            <span>可行:${c.feasibility ?? "-"}</span>
            <span>风控:${c.risk_control ?? "-"}</span>
            <span>洞察:${c.insight ?? "-"}</span>
          </div>
        </div>
      `;
    })
    .join("");
}

/**
 * Render SVG Convergence Trajectory across phases.
 */
export function renderConvergenceSVG(curve, scoreboard) {
  const pts = Array.isArray(curve) && curve.length > 0
    ? curve
    : scoreboard
      ? [{ stage: "当前共识", consensus_index: scoreboard.consensus_index, kendalls_w: scoreboard.kendalls_w }]
      : [];

  if (pts.length === 0) {
    return '<div style="font-size:13px;color:var(--ink-muted);">等待多轮收敛数据…</div>';
  }

  const w = 372;
  const h = 156;
  const padL = 48;
  const padR = 26;
  const padT = 22;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const coords = pts.map((p, i) => {
    const x = pts.length === 1 ? padL + plotW / 2 : padL + (i / (pts.length - 1)) * plotW;
    const val = Math.max(0, Math.min(100, Number(p.consensus_index || 0)));
    const y = padT + plotH - (val / 100) * plotH;
    return { x, y, val, stage: p.stage };
  });

  const polyPoints = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;" role="img" aria-label="共识收敛曲线">
      <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="var(--border-subtle)" stroke-dasharray="3,3" />
      <line x1="${padL}" y1="${padT + plotH / 2}" x2="${w - padR}" y2="${padT + plotH / 2}" stroke="var(--border-subtle)" stroke-dasharray="3,3" />
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="var(--border-strong)" />
      <text x="4" y="${padT + 4}" font-size="10" fill="var(--ink-muted)">100%</text>
      <text x="8" y="${padT + plotH / 2 + 4}" font-size="10" fill="var(--ink-muted)">50%</text>
      <text x="14" y="${padT + plotH + 3}" font-size="10" fill="var(--ink-muted)">0%</text>

      ${coords.length > 1 ? `<polyline fill="none" stroke="var(--accent-primary)" stroke-width="2.5" points="${polyPoints}" />` : ""}

      ${coords
        .map(
          (c) => `
          <circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4.5" fill="var(--accent-primary)" />
          <text x="${c.x.toFixed(1)}" y="${(c.y - 8).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="var(--ink-primary)">${c.val}%</text>
          <text x="${c.x.toFixed(1)}" y="${h - 10}" text-anchor="middle" font-size="10.5" fill="var(--ink-secondary)">${escapeHtml(c.stage)}</text>
        `
        )
        .join("")}
    </svg>
    <div style="font-size:12px;color:var(--ink-muted);margin-top:6px;">
      协同解读：${escapeHtml(scoreboard?.consensus_label || "正在聚合各席位排序向量")}（Kendall's W = <code>${scoreboard?.kendalls_w ?? "--"}</code>）
    </div>
  `;
}
