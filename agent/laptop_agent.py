"""Laptop agent -- the 'muscle' node  ->  put at  agent/laptop_agent.py

Runs on your laptop (Windows / macOS / Linux). The Pi hub calls it over Tailscale
to execute work that must happen where your code and dev environment live: driving
Claude Code, running shell commands, touching files. This is the replacement for
the old in-process InterpreterTool -- the assistant no longer controls the box it
runs on; it dispatches to the box that has your stuff.

Auth: a shared bearer secret (DEVICE_SHARED_SECRET). Bind it to the Tailscale
interface only (see IMPLEMENTATION.md).

Run:
    pip install fastapi uvicorn pydantic
    DEVICE_SHARED_SECRET=... uvicorn laptop_agent:app --host 0.0.0.0 --port 8765
"""

from __future__ import annotations

import asyncio
import os
import sys

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

SECRET = os.getenv("DEVICE_SHARED_SECRET", "")
DEFAULT_CC_TOOLS = "Read,Edit,Write,Bash,Glob,Grep"

app = FastAPI(title="Jarvis laptop agent")


def _auth(authorization: str | None) -> None:
    if not SECRET or authorization != f"Bearer {SECRET}":
        raise HTTPException(status_code=401, detail="bad or missing bearer token")


class ClaudeCodeReq(BaseModel):
    prompt: str
    cwd: str | None = None
    allowed_tools: str = DEFAULT_CC_TOOLS
    timeout: int = 600


class ShellReq(BaseModel):
    command: str
    cwd: str | None = None
    timeout: int = 120


async def _run(cmd: list[str], cwd: str | None, timeout: int) -> dict:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        return {"ok": False, "error": f"executable not found: {exc}"}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return {"ok": False, "error": f"timed out after {timeout}s"}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": out.decode(errors="replace"),
        "stderr": err.decode(errors="replace"),
    }


@app.get("/health")
async def health():
    return {"ok": True, "platform": sys.platform}


@app.post("/run_claude_code")
async def run_claude_code(req: ClaudeCodeReq, authorization: str | None = Header(None)):
    """Invoke Claude Code headlessly:  claude -p "<prompt>" --allowedTools ... --output-format json

    On Windows the npm shim is `claude.cmd`; if a bare `claude` isn't found, set
    CLAUDE_BIN to its full path (see IMPLEMENTATION.md).
    """
    _auth(authorization)
    claude_bin = os.getenv("CLAUDE_BIN", "claude")
    cmd = [
        claude_bin, "-p", req.prompt,
        "--allowedTools", req.allowed_tools,
        "--output-format", "json",
    ]
    return await _run(cmd, cwd=req.cwd, timeout=req.timeout)


# Block obviously destructive shell calls at the agent boundary as a backstop.
_BLOCKED = ("rm -rf", "format ", "diskpart", "del /", "shutdown", "mkfs", "remove-item")


@app.post("/run_shell")
async def run_shell(req: ShellReq, authorization: str | None = Header(None)):
    _auth(authorization)
    low = req.command.lower()
    if any(b in low for b in _BLOCKED):
        raise HTTPException(status_code=403, detail="blocked destructive command")
    if sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-Command", req.command]
    else:
        cmd = ["bash", "-lc", req.command]
    return await _run(cmd, cwd=req.cwd, timeout=req.timeout)
