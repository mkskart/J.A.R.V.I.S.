"""GET/DELETE /api/memory — read and prune Jarvis's persistent memory."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


@router.get("/memory")
async def list_memories(request: Request) -> dict:
    """All stored memories for the configured user."""
    ctx = request.app.state.context
    if ctx.memory is None:
        return {"memories": [], "count": 0}
    items = await ctx.memory.get_all_memories()
    return {"memories": items, "count": len(items)}


@router.delete("/memory/{memory_id}")
async def delete_memory(memory_id: str, request: Request) -> dict:
    """Remove a single memory by id."""
    ctx = request.app.state.context
    if ctx.memory is None:
        raise HTTPException(status_code=503, detail="Memory layer offline")
    ok = await ctx.memory.delete_memory(memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": memory_id}


@router.get("/memory/search")
async def search_memory(request: Request, q: str = "") -> dict:
    """Semantic + keyword search over the memory store."""
    ctx = request.app.state.context
    if ctx.memory is None or not q:
        return {"memories": []}
    items = await ctx.memory.search_memories(q)
    return {"memories": items}
