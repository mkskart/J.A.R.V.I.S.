"""GET/POST/PUT /api/tasks — view, trigger, and toggle scheduled tasks."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

log = logging.getLogger(__name__)

router = APIRouter()


@router.get("/tasks")
async def list_tasks(request: Request) -> dict:
    """All registered tasks with their schedule, status, and next-run time."""
    ctx = request.app.state.context
    if ctx.scheduler is None:
        return {"tasks": []}
    return {"tasks": ctx.scheduler.get_job_status()}


@router.post("/tasks/{name}/run")
async def run_task(name: str, request: Request) -> JSONResponse:
    """Manually fire a task off-schedule.

    Invokes ``task.run(ctx)`` directly via ``asyncio.create_task`` in this
    request's event loop instead of routing through APScheduler. This bypasses
    the cross-loop dispatch that was previously losing tasks between the
    dashboard thread and the main loop.
    """
    log.info("Task %s manually triggered", name)
    ctx = request.app.state.context

    if ctx.task_loader is None:
        log.error("Run-now for %s rejected: task_loader offline", name)
        return JSONResponse(
            status_code=503,
            content={"success": False, "name": name, "error": "Task loader offline"},
        )

    task_module = ctx.task_loader.get_task(name)
    if task_module is None:
        log.warning("Run-now for %s: no such task", name)
        return JSONResponse(
            status_code=404,
            content={"success": False, "name": name, "error": "No such task"},
        )

    run_fn = getattr(task_module, "run", None)
    if not callable(run_fn):
        log.error("Run-now for %s: task module has no callable run()", name)
        return JSONResponse(
            status_code=500,
            content={"success": False, "name": name, "error": "Task has no run() function"},
        )

    try:
        task = asyncio.create_task(run_fn(ctx), name=f"runnow-{name}")
    except Exception as exc:
        log.exception("Run-now for %s: create_task raised", name)
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "name": name,
                "error": f"{type(exc).__name__}: {exc}",
            },
        )

    def _log_completion(t: asyncio.Task) -> None:
        if t.cancelled():
            log.warning("Run-now task %s was cancelled", name)
            return
        exc = t.exception()
        if exc is not None:
            log.error("Run-now task %s ended with exception", name, exc_info=exc)
        else:
            log.info("Run-now task %s finished cleanly", name)

    task.add_done_callback(_log_completion)
    log.info("Task %s dispatched (direct invocation)", name)
    return JSONResponse(content={"success": True, "name": name, "triggered": name})


@router.put("/tasks/{name}/toggle")
async def toggle_task(name: str, request: Request) -> dict:
    """Enable or disable a task. JSON body: {enabled: bool}."""
    ctx = request.app.state.context
    payload = await request.json()
    enabled = bool(payload.get("enabled", True))
    if ctx.task_loader is None:
        raise HTTPException(status_code=503, detail="Task loader offline")
    ok = ctx.task_loader.set_enabled(name, enabled)
    if not ok:
        raise HTTPException(status_code=404, detail="No such task")
    return {"name": name, "enabled": enabled}
