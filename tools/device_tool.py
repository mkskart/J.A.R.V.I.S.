"""Device dispatch -- the hub's client for remote device agents
->  put at  tools/device_tool.py

Replaces in-process execution (the old InterpreterTool) for anything that should
run on the laptop: coding via Claude Code, shell, file ops. The hub decides WHAT;
the laptop agent does it, reached over Tailscale. Exposes `run_system_task()` with
the same signature as the old InterpreterTool so the `_handle_input` dispatch line
is a one-word swap.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Optional

import httpx

log = logging.getLogger(__name__)


class DeviceTool:
    def __init__(
        self,
        laptop_base_url: str,
        secret: Optional[str] = None,
        timeout: float = 620.0,
    ):
        self.base = laptop_base_url.rstrip("/")
        self.secret = secret or os.getenv("DEVICE_SHARED_SECRET", "")
        self.timeout = timeout

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.secret}"}

    async def is_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                r = await c.get(f"{self.base}/health")
                return r.status_code == 200
        except Exception:
            return False

    async def run_claude_code(self, prompt: str, cwd: Optional[str] = None) -> str:
        payload: dict = {"prompt": prompt}
        if cwd:
            payload["cwd"] = cwd
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.post(
                    f"{self.base}/run_claude_code", headers=self._headers(), json=payload
                )
                r.raise_for_status()
                data = r.json()
        except Exception as exc:
            log.exception("Claude Code dispatch failed")
            return f"[ERROR] laptop agent unreachable: {exc}"

        if not data.get("ok"):
            return f"[ERROR] {data.get('stderr') or data.get('error') or 'unknown failure'}"

        out = (data.get("stdout") or "").strip()
        # `claude --output-format json` wraps the run; surface the final text.
        try:
            parsed = json.loads(out)
            return parsed.get("result") or parsed.get("text") or out
        except Exception:
            return out

    async def run_shell(self, command: str, cwd: Optional[str] = None) -> str:
        payload: dict = {"command": command}
        if cwd:
            payload["cwd"] = cwd
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.post(
                    f"{self.base}/run_shell", headers=self._headers(), json=payload
                )
                r.raise_for_status()
                data = r.json()
        except Exception as exc:
            return f"[ERROR] laptop agent unreachable: {exc}"
        if not data.get("ok"):
            return f"[ERROR] {data.get('stderr') or data.get('error') or 'failed'}"
        return (data.get("stdout") or "(no output)").strip()

    async def run_system_task(self, task: str, force: bool = False) -> str:
        """Drop-in replacement for InterpreterTool.run_system_task. Routes the
        task to the laptop, preferring Claude Code for anything code-shaped."""
        return await self.run_claude_code(task)
