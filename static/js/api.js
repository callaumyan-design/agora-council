/**
 * REST & Server-Sent Events (SSE) API client for Agora Council.
 */

export async function fetchCatalog() {
  const res = await fetch("/api/catalog");
  if (!res.ok) throw new Error("无法加载模型目录");
  return res.json();
}

export async function fetchSettings() {
  const res = await fetch("/api/settings");
  if (!res.ok) throw new Error("无法加载系统设置");
  return res.json();
}

export async function saveSettings(payload) {
  const res = await fetch("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("保存配置失败");
  return res.json();
}

export async function fetchSubscriptionStatus() {
  const res = await fetch("/api/subscription/status");
  if (!res.ok) throw new Error("无法读取本机订阅状态");
  return res.json();
}

export async function testSubscriptionCli(payload) {
  const res = await fetch("/api/subscription/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export async function submitManualRelay(relayId, payload) {
  const res = await fetch(`/api/relay/${encodeURIComponent(relayId)}/submit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("提交接力回复失败");
  return res.json();
}

export async function testProvider(payload) {
  const res = await fetch("/api/providers/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export async function fetchProviderModels(payload) {
  const res = await fetch("/api/providers/models", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export async function pickLocalFile(title = "选择本地 AI 应用或 CLI 可执行文件") {
  const res = await fetch("/api/system/pick-file", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  return res.json();
}

export async function fetchSessions() {
  const res = await fetch("/api/sessions");
  if (!res.ok) throw new Error("无法读取历史档案");
  return res.json();
}

export async function fetchSessionById(sessionId) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  if (!res.ok) throw new Error("未找到对应决策档案");
  return res.json();
}

export async function removeSession(sessionId) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  return res.ok;
}

export async function skipSessionPhase(sessionId) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/skip-phase`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  return res.json().catch(() => ({ ok: res.ok }));
}

export async function fetchTokenCostReport(queryStr, force = false) {
  const url = `/api/token-cost/report?${queryStr}${force ? "&force=1" : ""}`;
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchToolsCatalog() {
  const res = await fetch("/api/tools/catalog", { cache: "no-store" });
  if (!res.ok) throw new Error("无法加载工具目录");
  return res.json();
}

export async function testSingleTool(payload) {
  const res = await fetch("/api/tools/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export async function discoverMCPServer(payload) {
  const res = await fetch("/api/tools/mcp/discover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export async function fetchExternalToolsSchema() {
  const res = await fetch("/api/v1/tools/schema", { cache: "no-store" });
  if (!res.ok) throw new Error("无法读取外部接入配置");
  return res.json();
}

export async function pingMCPHttpEndpoint(token = "") {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch("/mcp", {
    method: "POST",
    headers,
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }),
  });
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok && !data.error, status: res.status, data };
}

/**
 * Stream POST SSE events from `/api/deliberate/stream` or `/api/sessions/:id/followup/stream`.
 */
export async function streamSSEPost(url, body, onEvent, abortSignal) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: abortSignal,
  });

  if (!res.ok || !res.body) {
    const errText = await res.text();
    throw new Error(`请求失败 (${res.status}): ${errText}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const rawChunk = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      for (const line of rawChunk.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const dataStr = line.slice(5).trim();
        if (!dataStr || dataStr === "[DONE]") continue;
        try {
          const evt = JSON.parse(dataStr);
          onEvent(evt);
        } catch {
          // Ignore malformed partial JSON frame
        }
      }
    }
  }
}
