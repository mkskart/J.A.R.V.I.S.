"""GET /api/status — overall system health for the dashboard header."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request

log = logging.getLogger(__name__)

router = APIRouter()

LOG_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "logs" / "jarvis.log"


@router.get("/status")
async def get_status(request: Request) -> dict:
    """Snapshot of Ollama/voice/memory/scheduler health.

    The Ollama check is cached after the first hit; pass ?refresh=1 to force a
    live re-probe. This is what makes the health check on-demand instead of
    flooding /api/tags every few seconds.
    """
    ctx = request.app.state.context
    force = request.query_params.get("refresh") in ("1", "true", "yes")

    ollama_up = False
    if ctx.brain is not None:
        try:
            ollama_up = await ctx.brain.is_available(force=force)
        except Exception:
            ollama_up = False

    memory_count = 0
    if ctx.memory is not None:
        try:
            items = await ctx.memory.get_all_memories()
            memory_count = len(items)
        except Exception:
            pass

    voice_info = ctx.voice_out.info if ctx.voice_out is not None else {"available": False}
    return {
        "ollama": {
            "up": ollama_up,
            "model": ctx.config.get("ollama", {}).get("model"),
            "url": ctx.config.get("ollama", {}).get("base_url"),
        },
        "voice": {
            "mode": ctx.state.get("voice_mode", "idle"),
            "tts": voice_info,
            "wake_word": ctx.config.get("jarvis", {}).get("wake_word"),
        },
        "memory_count": memory_count,
        "uptime_seconds": ctx.uptime_seconds(),
        "now": datetime.now().isoformat(),
        "scheduler_jobs": len(ctx.scheduler.get_job_status()) if ctx.scheduler else 0,
    }


@router.get("/logs")
async def get_logs() -> dict:
    """Last 100 lines from the rolling log file."""
    if not LOG_PATH.exists():
        return {"lines": []}
    try:
        with LOG_PATH.open("r", encoding="utf-8", errors="replace") as fp:
            lines = fp.readlines()
        return {"lines": [ln.rstrip("\n") for ln in lines[-100:]]}
    except Exception as exc:
        log.warning("log read failed: %s", exc)
        return {"lines": [], "error": str(exc)}
