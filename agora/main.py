"""FastAPI application serving Agora Council REST API, SSE deliberation streams, and Web Studio."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .engine import run_deliberation_stream
from .models import (
    DeliberationRequest,
    FollowUpRequest,
    ProviderKeyUpdate,
    ProviderTestRequest,
)
from .presets import (
    COGNITIVE_STANCES,
    COUNCIL_LINEUP_TEMPLATES,
    PROVIDER_CATALOG,
)
from .providers import test_provider_connection
from .storage import AgoraStorage, export_session_markdown

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    app = FastAPI(
        title="枢机 · Agora Council API",
        version=__version__,
        description="主流多模型协同思辨、匿名交叉质询、多轮博弈与最优决策系统",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    storage = AgoraStorage(db_path=db_path)
    app.state.storage = storage

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        pub = storage.get_public_settings()
        return {
            "status": "ok",
            "version": __version__,
            "effective_live_mode": pub["effective_live_mode"],
            "any_live_provider": pub["any_live_provider"],
        }

    @app.get("/api/catalog")
    async def get_catalog() -> Dict[str, Any]:
        return {
            "providers": PROVIDER_CATALOG,
            "stances": COGNITIVE_STANCES,
            "templates": COUNCIL_LINEUP_TEMPLATES,
        }

    @app.get("/api/settings")
    async def get_settings() -> Dict[str, Any]:
        return storage.get_public_settings()

    @app.put("/api/settings")
    async def update_settings(payload: ProviderKeyUpdate) -> Dict[str, Any]:
        dump = payload.model_dump(exclude_none=True)
        return storage.update_settings(dump)

    @app.post("/api/providers/test")
    async def test_provider(req: ProviderTestRequest) -> Dict[str, Any]:
        raw = storage.get_settings_raw()
        eff_key = (req.api_key or "").strip() or raw["keys"].get(req.provider, "")
        eff_url = req.base_url
        if not eff_url:
            if req.provider == "ollama":
                eff_url = raw.get("ollama_base_url")
            elif req.provider == "custom":
                eff_url = raw.get("custom_base_url")
        return await test_provider_connection(
            provider=req.provider,
            api_key=eff_key,
            model=req.model,
            base_url=eff_url,
        )

    @app.get("/api/sessions")
    async def list_sessions(limit: int = 50) -> Dict[str, Any]:
        return {"sessions": storage.list_sessions(limit=limit)}

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> Dict[str, Any]:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        return sess

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> Dict[str, Any]:
        deleted = storage.delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        return {"deleted": True, "session_id": session_id}

    @app.get("/api/sessions/{session_id}/export.md")
    async def export_markdown(session_id: str) -> PlainTextResponse:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        md = export_session_markdown(sess)
        headers = {
            "Content-Disposition": f'attachment; filename="{session_id}_dossier.md"'
        }
        return PlainTextResponse(content=md, media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/api/sessions/{session_id}/export.json")
    async def export_json(session_id: str) -> Response:
        sess = storage.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="决策会话不存在")
        raw_bytes = json.dumps(sess, ensure_ascii=False, indent=2).encode("utf-8")
        headers = {
            "Content-Disposition": f'attachment; filename="{session_id}_audit.json"'
        }
        return Response(content=raw_bytes, media_type="application/json; charset=utf-8", headers=headers)

    async def _sse_wrap(gen: AsyncGenerator[Dict[str, Any], None]) -> AsyncGenerator[str, None]:
        try:
            async for event in gen:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as exc:
            err_pkt = {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
            yield f"data: {json.dumps(err_pkt, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    @app.post("/api/deliberate/stream")
    async def deliberate_stream(req: DeliberationRequest) -> StreamingResponse:
        prior = storage.get_session(req.parent_session_id) if req.parent_session_id else None
        gen = run_deliberation_stream(req=req, storage=storage, prior_session=prior)
        return StreamingResponse(
            _sse_wrap(gen),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/sessions/{session_id}/followup/stream")
    async def followup_stream(session_id: str, f_req: FollowUpRequest) -> StreamingResponse:
        prior = storage.get_session(session_id)
        if not prior:
            raise HTTPException(status_code=404, detail="原决策会话不存在")
        delib_req = DeliberationRequest(
            question=f"【基于前序决策追加约束】{f_req.constraint}",
            context=prior.get("context", ""),
            mode=f_req.mode,
            rebuttal_rounds=f_req.rebuttal_rounds,
            seats=prior.get("seats"),
            parent_session_id=session_id,
        )
        gen = run_deliberation_stream(req=delib_req, storage=storage, prior_session=prior)
        return StreamingResponse(
            _sse_wrap(gen),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/")
        async def index_page() -> FileResponse:
            return FileResponse(str(STATIC_DIR / "index.html"))

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("AGORA_HOST", "0.0.0.0")
    port = int(os.environ.get("AGORA_PORT", "8000"))
    uvicorn.run("agora.main:app", host=host, port=port, reload=False)
