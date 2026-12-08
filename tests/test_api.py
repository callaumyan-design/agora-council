"""End-to-end FastAPI endpoint tests covering masked credentials, SSE deliberation, follow-ups, and exports."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
from fastapi.testclient import TestClient

from agora.main import create_app


def test_api_end_to_end(tmp_path):
    app = create_app(db_path=tmp_path / "e2e.db")
    client = TestClient(app)

    # 1. Health & Catalog
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["version"] == "2.3.0"
    assert r_health.json()["desktop_app"] is False

    r_cat = client.get("/api/catalog")
    assert r_cat.status_code == 200
    assert "openrouter" in r_cat.json()["providers"]
    assert "devils_advocate" in r_cat.json()["stances"]

    # 2. Save secret & verify GET /api/settings masks it (never leaks plaintext)
    secret = "sk-super-secret-token-9876"
    r_put = client.put(
        "/api/settings",
        json={"keys": {"deepseek": secret}, "force_demo_mode": True},
    )
    assert r_put.status_code == 200
    body_str = json.dumps(r_put.json())
    assert secret not in body_str
    assert r_put.json()["providers"]["deepseek"]["configured"] is True
    assert "9876" in r_put.json()["providers"]["deepseek"]["masked_key"]

    # 3. Stream SSE deliberation
    r_stream = client.post(
        "/api/deliberate/stream",
        json={
            "question": "核心账务系统选 PostgreSQL 还是 TiDB？",
            "context": "DBA 团队 4 人",
            "mode": "fast_council",
            "rebuttal_rounds": 1,
        },
    )
    assert r_stream.status_code == 200
    packets = []
    for line in r_stream.text.splitlines():
        if line.startswith("data:") and line[5:].strip() != "[DONE]":
            packets.append(json.loads(line[5:].strip()))
    assert any(p["type"] == "synthesis_ready" for p in packets)
    sid = packets[0]["session_id"]

    # 4. Export Markdown & JSON
    r_md = client.get(f"/api/sessions/{sid}/export.md")
    assert r_md.status_code == 200
    assert "枢机决策白皮书" in r_md.text

    r_json = client.get(f"/api/sessions/{sid}/export.json")
    assert r_json.status_code == 200
    assert r_json.json()["session_id"] == sid

    # 5. Follow-up constraint stream
    r_follow = client.post(
        f"/api/sessions/{sid}/followup/stream",
        json={"constraint": "如果必须在 4 周内完成迁移呢？", "mode": "fast_council", "rebuttal_rounds": 1},
    )
    assert r_follow.status_code == 200
    assert "[DONE]" in r_follow.text

    # 6. List & Delete
    r_list = client.get("/api/sessions")
    assert len(r_list.json()["sessions"]) == 2

    r_del = client.delete(f"/api/sessions/{sid}")
    assert r_del.status_code == 200


def test_live_provider_model_discovery_and_activation(tmp_path):
    class _MockModelsHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.endswith("/models"):
                payload = json.dumps(
                    {
                        "data": [
                            {"id": "gpt-5.2", "created": 1760000000},
                            {"id": "text-embedding-3-large", "created": 1750000000},
                            {"id": "claude-sonnet-4-6", "created": 1770000000},
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), _MockModelsHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        app = create_app(db_path=tmp_path / "models_api.db")
        client = TestClient(app)

        r_fetch = client.post(
            "/api/providers/models",
            json={"provider": "custom", "base_url": f"http://127.0.0.1:{port}/v1"},
        )
        assert r_fetch.status_code == 200
        body = r_fetch.json()
        assert body["ok"] is True
        by_id = {m["id"]: m for m in body["models"]}
        assert "gpt-5.2" in by_id and by_id["gpt-5.2"]["is_chat"] is True
        assert "claude-sonnet-4-6" in by_id and by_id["claude-sonnet-4-6"]["is_chat"] is True
        assert "text-embedding-3-large" in by_id and by_id["text-embedding-3-large"]["is_chat"] is False

        # Verify fetched_models cached and enabled_models activation persists
        r_put = client.put(
            "/api/settings",
            json={
                "custom_base_url": f"http://127.0.0.1:{port}/v1",
                "enabled_models": {"custom": ["gpt-5.2", "claude-sonnet-4-6"]},
            },
        )
        assert r_put.status_code == 200
        settings = r_put.json()
        assert settings["enabled_models"]["custom"] == ["gpt-5.2", "claude-sonnet-4-6"]
        assert "gpt-5.2" in settings["fetched_models"]["custom"]
    finally:
        server.shutdown()
