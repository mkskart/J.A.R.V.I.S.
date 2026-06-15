"""Hub command endpoint  ->  put at  dashboard/routes/command.py

A single token-gated HTTP endpoint that every other device hits to talk to
Jarvis: iPhone Shortcuts, a laptop CLI, anything. It just runs the shared
`_handle_input` router and returns the reply, so Telegram, the dashboard, voice,
and the phone all funnel through the exact same brain + tool logic.

Wire-up (one line) in dashboard/server.py create_app():
    app.state.context = context
    app.include_router(command_router)
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class Cmd(BaseModel):
    text: str


@router.post("/api/command")
async def command(cmd: Cmd, request: Request, authorization: str | None = Header(None)):
    secret = os.getenv("HUB_SHARED_SECRET", "")
    if not secret or authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="unauthorized")

    context = request.app.state.context
    # Import here to avoid a circular import at module load.
    from jarvis import _handle_input

    reply = await _handle_input(context, cmd.text)
    return {"reply": reply}
