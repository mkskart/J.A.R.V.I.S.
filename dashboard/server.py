"""FastAPI server for the Jarvis dashboard.

The same `JarvisContext` used by the main loop is stashed on app.state.context,
so route handlers can reach every module via a single FastAPI dependency.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from dashboard.routes import chat, memory, status, tasks

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(context) -> FastAPI:
    """Build the FastAPI app with `context` accessible to every route."""
    app = FastAPI(title="Jarvis Dashboard", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost", "http://localhost:8080", "http://127.0.0.1:8080"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.context = context

    # API routers.
    app.include_router(status.router, prefix="/api")
    app.include_router(memory.router, prefix="/api")
    app.include_router(tasks.router, prefix="/api")
    app.include_router(chat.router)  # /ws/chat lives at root, /api/speak is under /api

    # Unified command endpoint — every device (phone, laptop CLI, ...) funnels
    # through _handle_input via this single token-gated route.
    from dashboard.routes.command import router as command_router

    app.include_router(command_router)

    # Static dashboard (SPA-style: serve index.html for "/").
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    @app.on_event("startup")
    async def _on_startup() -> None:
        cfg = context.config.get("dashboard", {})
        log.info("Dashboard listening at http://%s:%d",
                 cfg.get("host", "localhost"), cfg.get("port", 8080))

    return app
