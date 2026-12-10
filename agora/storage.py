"""Local SQLite persistence for sessions, masked credentials, council settings, and Markdown export."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .presets import PROVIDER_CATALOG, get_default_seats

DEFAULT_DATA_DIR = Path(os.environ.get("AGORA_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mask_secret(secret: str) -> str:
    """Mask an API key safely for UI display."""
    if not secret:
        return ""
    s = secret.strip()
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


class AgoraStorage:
    """Thread-safe local SQLite storage for Agora Council."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
            try:
                DEFAULT_DATA_DIR.chmod(0o700)
            except OSError:
                pass
            db_path = DEFAULT_DATA_DIR / "agora.db"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    question TEXT NOT NULL,
                    context TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    live_mode INTEGER NOT NULL DEFAULT 0,
                    consensus_index INTEGER NOT NULL DEFAULT 0,
                    kendalls_w REAL NOT NULL DEFAULT 0.0,
                    parent_session_id TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_created_at ON sessions(created_at DESC);
                """
            )
        try:
            self.db_path.chmod(0o600)
        except OSError:
            pass

    # --- Settings & Credentials ---

    def _get_kv(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value"])
            except json.JSONDecodeError:
                return default

    def _set_kv(self, key: str, value: Any) -> None:
        now = _utc_iso()
        serialized = json.dumps(value, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, serialized, now),
            )

    def get_raw_keys(self) -> Dict[str, str]:
        """Resolve effective API keys (stored overrides + environment variable fallbacks)."""
        stored: Dict[str, str] = self._get_kv("provider_keys", {}) or {}
        disconnected: List[str] = self._get_kv("disconnected_providers", []) or []
        effective: Dict[str, str] = {}

        for pid, meta in PROVIDER_CATALOG.items():
            if pid in stored and stored[pid]:
                effective[pid] = stored[pid].strip()
            elif pid not in disconnected:
                env_name = meta.get("env_var", "")
                if env_name and os.environ.get(env_name, "").strip():
                    effective[pid] = os.environ[env_name].strip()
        return effective

    def get_or_create_bridge_token(self) -> str:
        tok = self._get_kv("bridge_token", "")
        if not tok:
            import secrets

            tok = f"agb_{secrets.token_urlsafe(14)}"
            self._set_kv("bridge_token", tok)
        return tok

    def get_settings_raw(self) -> Dict[str, Any]:
        """Internal full settings dictionary."""
        from .tools import normalize_tools_config

        return {
            "keys": self.get_raw_keys(),
            "cli_paths": self._get_kv("cli_paths", {}) or {},
            "enabled_models": self._get_kv("enabled_models", {}) or {},
            "fetched_models": self._get_kv("fetched_models", {}) or {},
            "model_labels": self._get_kv("model_labels", {}) or {},
            "custom_base_url": self._get_kv(
                "custom_base_url",
                os.environ.get("CUSTOM_OPENAI_BASE_URL", ""),
            ),
            "custom_model_hint": self._get_kv("custom_model_hint", ""),
            "ollama_base_url": self._get_kv(
                "ollama_base_url",
                os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            ),
            "ollama_enabled": bool(self._get_kv("ollama_enabled", False)),
            "force_demo_mode": bool(self._get_kv("force_demo_mode", False)),
            "default_seats": self._get_kv("default_seats", get_default_seats()),
            "arbiter_provider": self._get_kv("arbiter_provider", "auto"),
            "arbiter_model": self._get_kv("arbiter_model", "auto"),
            "tools_config": normalize_tools_config(self._get_kv("tools_config", None)),
            "external_api_token": str(
                self._get_kv("external_api_token", os.environ.get("AGORA_EXTERNAL_API_TOKEN", "")) or ""
            ).strip(),
        }

    def get_public_settings(self, bridge_hub: Any = None) -> Dict[str, Any]:
        """Public settings safe for frontend (API keys masked, never plaintext)."""
        from .local_cli import SUBSCRIPTION_SPECS, find_cli_binary

        raw = self.get_settings_raw()
        keys = raw["keys"]
        cli_paths = raw["cli_paths"]
        provider_status: Dict[str, Dict[str, Any]] = {}
        any_live_provider = False

        for pid, meta in PROVIDER_CATALOG.items():
            if pid in SUBSCRIPTION_SPECS:
                local_bin = find_cli_binary(SUBSCRIPTION_SPECS[pid]["candidates"], cli_paths.get(pid, ""))
                bridged = bool(bridge_hub and bridge_hub.has_capability(pid))
                configured = bool(local_bin or bridged)
                masked = (
                    f"本机直连 ({Path(local_bin).name})"
                    if local_bin
                    else ("远程本机桥接已就绪" if bridged else "")
                )
            elif pid == "manual_relay":
                # Manual relay is always available on demand when explicitly selected on a seat
                configured = True
                masked = "复制粘贴接力就绪"
            elif pid == "ollama":
                configured = raw["ollama_enabled"]
                masked = raw["ollama_base_url"] if configured else ""
            elif pid == "custom":
                configured = bool(raw["custom_base_url"])
                masked = mask_secret(keys.get("custom", "")) if keys.get("custom") else (
                    "免密端点" if configured else ""
                )
            else:
                has_key = bool(keys.get(pid))
                configured = has_key
                masked = mask_secret(keys.get(pid, ""))

            if configured and pid != "manual_relay":
                any_live_provider = True

            provider_status[pid] = {
                "configured": configured,
                "masked_key": masked,
                "protocol": meta.get("protocol", "openai"),
                "name": meta["name"],
                "badge": meta["badge"],
                "recommended_models": meta["recommended_models"],
                "enabled_models": raw["enabled_models"].get(pid, []),
                "fetched_models": raw["fetched_models"].get(pid, []),
            }

        # Check if default seats use manual_relay
        uses_manual_relay = any(
            (s.get("provider") == "manual_relay") for s in (raw.get("default_seats") or [])
        )

        return {
            "providers": provider_status,
            "any_live_provider": any_live_provider or uses_manual_relay,
            "effective_live_mode": bool((any_live_provider or uses_manual_relay) and not raw["force_demo_mode"]),
            "force_demo_mode": raw["force_demo_mode"],
            "cli_paths": cli_paths,
            "enabled_models": raw["enabled_models"],
            "fetched_models": raw["fetched_models"],
            "model_labels": raw["model_labels"],
            "custom_base_url": raw["custom_base_url"],
            "custom_model_hint": raw["custom_model_hint"],
            "ollama_base_url": raw["ollama_base_url"],
            "ollama_enabled": raw["ollama_enabled"],
            "default_seats": raw["default_seats"],
            "arbiter_provider": raw["arbiter_provider"],
            "arbiter_model": raw["arbiter_model"],
            "tools_config": raw["tools_config"],
            "has_external_api_token": bool(raw.get("external_api_token")),
            "external_api_token_masked": mask_secret(raw.get("external_api_token", "")),
        }

    def update_settings(self, update: Dict[str, Any], bridge_hub: Any = None) -> Dict[str, Any]:
        from .tools import normalize_tools_config

        stored_keys: Dict[str, str] = self._get_kv("provider_keys", {}) or {}
        disconnected: set[str] = set(self._get_kv("disconnected_providers", []) or [])

        if "keys" in update and isinstance(update["keys"], dict):
            for pid, val in update["keys"].items():
                if val is None:
                    continue
                cleaned = str(val).strip()
                if cleaned == "":
                    stored_keys.pop(pid, None)
                    disconnected.add(pid)
                else:
                    stored_keys[pid] = cleaned
                    disconnected.discard(pid)
            self._set_kv("provider_keys", stored_keys)
            self._set_kv("disconnected_providers", sorted(disconnected))

        if "cli_paths" in update and isinstance(update["cli_paths"], dict):
            cur_paths: Dict[str, str] = self._get_kv("cli_paths", {}) or {}
            for sid, pval in update["cli_paths"].items():
                if pval is None:
                    continue
                c_path = str(pval).strip()
                if c_path == "":
                    cur_paths.pop(sid, None)
                else:
                    cur_paths[sid] = c_path
            self._set_kv("cli_paths", cur_paths)

        for map_key in ("enabled_models", "fetched_models"):
            if map_key in update and isinstance(update[map_key], dict):
                cur_map: Dict[str, List[str]] = self._get_kv(map_key, {}) or {}
                for pid, mlist in update[map_key].items():
                    if not isinstance(mlist, list):
                        continue
                    dedup: List[str] = []
                    seen: set[str] = set()
                    for item in mlist:
                        mid = str(item or "").strip()
                        if mid and mid not in seen:
                            seen.add(mid)
                            dedup.append(mid)
                    cur_map[pid] = dedup
                self._set_kv(map_key, cur_map)

        if "model_labels" in update and isinstance(update["model_labels"], dict):
            cur_labels: Dict[str, str] = self._get_kv("model_labels", {}) or {}
            for mid, label in update["model_labels"].items():
                k = str(mid or "").strip()
                v = str(label or "").strip()
                if k and v:
                    cur_labels[k] = v
            self._set_kv("model_labels", cur_labels)

        if "tools_config" in update and isinstance(update["tools_config"], dict):
            self._set_kv("tools_config", normalize_tools_config(update["tools_config"]))

        if "external_api_token" in update and update["external_api_token"] is not None:
            self._set_kv("external_api_token", str(update["external_api_token"]).strip())

        for field in (
            "custom_base_url",
            "custom_model_hint",
            "ollama_base_url",
            "ollama_enabled",
            "force_demo_mode",
            "default_seats",
            "arbiter_provider",
            "arbiter_model",
        ):
            if field in update and update[field] is not None:
                self._set_kv(field, update[field])

        return self.get_public_settings(bridge_hub=bridge_hub)

    # --- Sessions ---

    def create_session(
        self,
        question: str,
        context: str,
        mode: str,
        live_mode: bool,
        seats: List[Dict[str, Any]],
        parent_session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        session_id = f"dec_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        now = _utc_iso()
        short_title = question.strip().splitlines()[0][:56]
        payload = {
            "session_id": session_id,
            "title": short_title,
            "question": question,
            "context": context,
            "mode": mode,
            "status": "running",
            "live_mode": live_mode,
            "parent_session_id": parent_session_id,
            "seats": seats,
            "aliases": {},
            "proposals": [],
            "peer_reviews": [],
            "initial_scoreboard": None,
            "rebuttal_rounds": [],
            "final_votes": [],
            "final_scoreboard": None,
            "synthesis": None,
            "tool_calls": [],
            "metrics": {
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_tokens": 0,
                "total_calls": 0,
                "estimated_cost_usd": 0.0,
                "estimated_cost_cny": 0.0,
                "api_cost_usd": 0.0,
                "sub_cost_usd": 0.0,
                "duration_sec": 0.0,
                "convergence_curve": [],
            },
            "usage_calls": [],
            "created_at": now,
            "updated_at": now,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, title, question, context, mode, status, live_mode,
                    consensus_index, kendalls_w, parent_session_id, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    short_title,
                    question,
                    context,
                    mode,
                    "running",
                    1 if live_mode else 0,
                    0,
                    0.0,
                    parent_session_id,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return payload

    def save_session_payload(self, payload: Dict[str, Any]) -> None:
        now = _utc_iso()
        payload["updated_at"] = now
        final_sb = payload.get("final_scoreboard") or payload.get("initial_scoreboard") or {}
        consensus_idx = int(final_sb.get("consensus_index", 0) or 0)
        kendalls_w = float(final_sb.get("kendalls_w", 0.0) or 0.0)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET title = ?, status = ?, live_mode = ?, consensus_index = ?, kendalls_w = ?,
                    payload_json = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (
                    payload.get("title", payload.get("question", "")[:56]),
                    payload.get("status", "completed"),
                    1 if payload.get("live_mode") else 0,
                    consensus_idx,
                    kendalls_w,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                    payload["session_id"],
                ),
            )

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return None
            return json.loads(row["payload_json"])

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        from .token_cost import FALLBACK_USD_CNY, compute_session_cost_summary, extract_session_usage_calls

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id, title, question, mode, status, live_mode,
                       consensus_index, kendalls_w, parent_session_id, payload_json, created_at, updated_at
                FROM sessions
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                raw_json = item.pop("payload_json", "")
                tot_tokens = 0
                est_usd = 0.0
                est_cny = 0.0
                if raw_json:
                    try:
                        obj = json.loads(raw_json)
                        m = obj.get("metrics") or {}
                        tot_tokens = int(m.get("total_tokens", 0) or 0)
                        est_usd = float(m.get("estimated_cost_usd", 0.0) or 0.0)
                        est_cny = float(m.get("estimated_cost_cny", 0.0) or 0.0)
                        if est_usd == 0.0 and obj.get("live_mode"):
                            calls = extract_session_usage_calls(obj)
                            if calls:
                                summary = compute_session_cost_summary(calls, FALLBACK_USD_CNY)
                                if tot_tokens == 0:
                                    tot_tokens = int(summary["total_tokens"])
                                est_usd = float(summary["estimated_cost_usd"])
                                est_cny = float(summary["estimated_cost_cny"])
                    except Exception:
                        pass
                item["total_tokens"] = tot_tokens
                item["estimated_cost_usd"] = est_usd
                item["estimated_cost_cny"] = est_cny
                out.append(item)
            return out

    def load_all_session_payloads(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM sessions ORDER BY created_at DESC").fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                try:
                    obj = json.loads(r["payload_json"])
                    if isinstance(obj, dict):
                        out.append(obj)
                except Exception:
                    continue
            return out

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0


def export_session_markdown(session: Dict[str, Any]) -> str:
    """Render a complete, executive-ready Markdown Decision Dossier from a session payload."""
    mode_labels = {
        "deep_debate": "深度思辨博弈 (5 阶段多轮交锋)",
        "fast_council": "快速合议 (3 阶段盲评综合)",
        "red_blue": "红蓝军极限施压 (对抗审计)",
    }
    lines: List[str] = [
        f"# 枢机决策白皮书：{session.get('title', '未命名决策')}",
        "",
        f"- **会话 ID**：`{session.get('session_id')}`",
        f"- **决策协议**：{mode_labels.get(session.get('mode', ''), session.get('mode', ''))}",
        f"- **运行引擎**：{'真实大模型 API 联网思辨' if session.get('live_mode') else '内置高仿真推演沙盒'}",
        f"- **生成时间**：{session.get('updated_at', '')}",
    ]

    final_sb = session.get("final_scoreboard") or session.get("initial_scoreboard")
    if final_sb:
        lines.append(
            f"- **最终共识指数**：**{final_sb.get('consensus_index')}%** "
            f"（{final_sb.get('consensus_label')} · Kendall's W = `{final_sb.get('kendalls_w')}`）"
        )

    metrics = session.get("metrics") or {}
    if int(metrics.get("total_tokens", 0) or 0) > 0:
        lines.append(
            f"- **Token 消耗与估算费用**：`{int(metrics['total_tokens'])}` tokens"
            f"（估算 ¥{float(metrics.get('estimated_cost_cny', 0.0)):.4f} / ${float(metrics.get('estimated_cost_usd', 0.0)):.4f}）"
        )

    lines.extend(["", "## 一、核心决策命题", "", session.get("question", "")])
    if session.get("context"):
        lines.extend(["", "### 补充背景与约束条件", "", session["context"]])

    syn = session.get("synthesis")
    if syn and syn.get("content"):
        lines.extend(
            [
                "",
                "---",
                "",
                f"## 二、首席枢机裁决官 · 共同最优解（{syn.get('arbiter_name', 'Chief Arbiter')}）",
                "",
                syn["content"],
            ]
        )

    if final_sb and final_sb.get("leaderboard"):
        lines.extend(
            [
                "",
                "---",
                "",
                "## 三、匿名博达投票与四维量化计分榜",
                "",
                "| 排名 | 匿名代号 | 席位模型 | 认知透镜 | 综合得分 | Borda 积分 | 首选票数 | 逻辑 | 可行性 | 风控 | 洞察 |",
                "| :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for idx, row in enumerate(final_sb["leaderboard"], 1):
            c = row.get("criteria", {})
            lines.append(
                f"| #{idx} | 方案 {row['alias']} | {row['display_name']} (`{row['model']}`) | "
                f"{row['stance_name']} | **{row['composite_score']}** | {row['borda_points']} | "
                f"{row['first_place_votes']} | {c.get('logic')} | {c.get('feasibility')} | "
                f"{c.get('risk_control')} | {c.get('insight')} |"
            )

    proposals = session.get("proposals") or []
    if proposals:
        lines.extend(["", "---", "", "## 四、阶段 1：各席位独立盲评立论"])
        for p in proposals:
            lines.extend(
                [
                    "",
                    f"### {p.get('display_name')}（`{p.get('model')}` · {p.get('stance_name')} · 匿名代号：方案 {p.get('alias')}）",
                    "",
                    p.get("content", ""),
                ]
            )

    reviews = session.get("peer_reviews") or []
    if reviews:
        lines.extend(["", "---", "", "## 五、阶段 2：匿名交叉质询摘要"])
        for rev in reviews:
            ranking_str = " > ".join(f"方案 {a}" for a in rev.get("ranking", []))
            lines.append(f"\n### 评审席位：{rev.get('reviewer_name')}（排序：{ranking_str}）\n")
            for crit in rev.get("critiques", []):
                sc = crit.get("scores", {})
                lines.append(
                    f"- **针对方案 {crit.get('target_alias')}** "
                    f"（逻辑 `{sc.get('logic')}` / 可行性 `{sc.get('feasibility')}` / 风控 `{sc.get('risk_control')}` / 洞察 `{sc.get('insight')}`）：\n"
                    f"  - 亮点保留：{crit.get('merit')}\n"
                    f"  - 尖锐质询：{crit.get('flaw')}"
                )

    reb_rounds = session.get("rebuttal_rounds") or []
    if reb_rounds:
        lines.extend(["", "---", "", "## 六、阶段 3：多轮交锋、反驳与方案演进"])
        for r_obj in reb_rounds:
            lines.append(f"\n### 第 {r_obj.get('round_num')} 轮交锋\n")
            for turn in r_obj.get("turns", []):
                lines.extend(
                    [
                        f"#### {turn.get('seat_name')}（方案 {turn.get('alias')} · 动作：`{turn.get('stance_action')}` · 置信度 `{turn.get('confidence')}%`）",
                        f"- **核心反驳**：{turn.get('key_rebuttal')}",
                        f"- **吸收演进**：{turn.get('concessions')}",
                        "",
                        turn.get("refined_proposal", ""),
                        "",
                    ]
                )

    tool_calls = session.get("tool_calls") or []
    if tool_calls:
        lines.extend(["", "---", "", "## 七、工具查证与外部证据记录", ""])
        for idx, tc in enumerate(tool_calls, 1):
            status_tag = "成功" if tc.get("ok", True) else "失败"
            args_str = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
            out_preview = str(tc.get("output") or "").strip().replace("\n", " ")[:400]
            lines.append(
                f"{idx}. **{tc.get('seat_name', '')}**（{tc.get('phase', '')}）调用 `{tc.get('tool_name', '')}`"
                f" — `{status_tag}` · `{tc.get('latency_ms', 0)}ms`\n"
                f"   - 参数：`{args_str}`\n"
                f"   - 返回：{out_preview}"
            )

    return "\n".join(lines).strip() + "\n"
