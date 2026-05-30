"""Browser automation via browser-use + Playwright, driven by local Ollama.

`browser-use` lets us hand a natural-language task to an LLM-driven Playwright
agent. We point it at our local Ollama instance via langchain_ollama, so no
cloud calls happen.

Common task examples (for docstrings/UI hints):
    - "Search Google for the latest Llama 4 release notes and summarize."
    - "Go to reddit.com/r/LocalLLaMA and get the titles of the top 5 posts."
    - "Open example.com and fill the contact form with name=X email=Y message=Z."
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HISTORY_PATH = Path(__file__).resolve().parent.parent / "data" / "task_history.json"


class BrowserTool:
    """Async wrapper around browser-use with a 30-second timeout and history logging."""

    def __init__(self, ollama_model: str = "deepseek-r1:8b",
                 ollama_base_url: str = "http://localhost:11434",
                 headless: bool = False,
                 timeout_seconds: int = 30):
        self.ollama_model = ollama_model
        self.ollama_base_url = ollama_base_url
        self.headless = headless
        self.timeout_seconds = timeout_seconds

    async def run_browser_task(self, task_description: str) -> str:
        """Run a natural-language browser task and return the final result.

        Examples:
            await tool.run_browser_task("Search Google for the latest Llama release notes")
            await tool.run_browser_task("Open reddit.com/r/LocalLLaMA and list the top 5 posts")
        """
        try:
            return await asyncio.wait_for(
                self._run(task_description),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError:
            self._log_history(task_description, "timeout", False)
            return f"Browser task timed out after {self.timeout_seconds}s."
        except Exception as exc:
            log.exception("Browser task failed")
            self._log_history(task_description, str(exc), False)
            return f"Browser task failed: {exc}"

    async def _run(self, task_description: str) -> str:
        try:
            from browser_use import Agent  # type: ignore
            from langchain_ollama import ChatOllama  # type: ignore
        except ImportError as exc:
            return f"browser-use is not installed: {exc}"

        llm = ChatOllama(
            model=self.ollama_model,
            base_url=self.ollama_base_url,
            temperature=0.1,
        )
        agent = Agent(task=task_description, llm=llm)
        result: Any = await agent.run()
        text = self._stringify(result)
        self._log_history(task_description, text, True)
        return text

    @staticmethod
    def _stringify(result: Any) -> str:
        """Best-effort conversion of browser-use's varied return shapes to a string."""
        if result is None:
            return "(no result)"
        if isinstance(result, str):
            return result
        try:
            return json.dumps(result, default=str, indent=2)[:4000]
        except Exception:
            return str(result)[:4000]

    @staticmethod
    def _log_history(task: str, result: str, ok: bool) -> None:
        """Append a record to data/task_history.json."""
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            if HISTORY_PATH.exists():
                data = json.loads(HISTORY_PATH.read_text(encoding="utf-8") or "[]")
            else:
                data = []
            data.append({
                "name": "browser_task",
                "started_at": datetime.utcnow().isoformat(),
                "ok": ok,
                "result": (result or "")[:500],
                "task": task[:300],
            })
            data = data[-500:]
            HISTORY_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            log.debug("History log failed: %s", exc)
