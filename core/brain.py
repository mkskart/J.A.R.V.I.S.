"""Ollama LLM interface.

Streaming-first wrapper around the Ollama Python client with retry, intent
classification, and a Jarvis-personality system prompt. The brain holds no
state — message history is passed in by the caller.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import AsyncIterator, Iterable, Optional

import httpx

try:
    import ollama  # type: ignore
except ImportError:  # pragma: no cover
    ollama = None

log = logging.getLogger(__name__)


SYSTEM_PROMPT_TEMPLATE = """You are Jarvis, a personal AI assistant running locally on {user_name}'s Windows computer. You are professional, concise, and slightly witty — like Tony Stark's Jarvis. You never ramble. You get things done.

You have the following capabilities:
- Browse the web and perform web tasks
- Manage files and run system commands
- Read and send emails via Gmail
- Read and create Google Calendar events
- Send Telegram notifications
- Remember everything the user tells you across all conversations
- Run scheduled automated tasks

What you know about the user so far:
{memory_context}

Current date and time: {datetime}

When the user asks you to do something that requires a tool, respond with a brief confirmation and the tool will execute. Always be direct. Address the user as "{user_name}"."""


INTENT_PROMPT = """Classify the following user request into exactly one of these categories:
- browser_task: the user wants the web browsed (search, open URLs, scrape pages, fill forms)
- system_task: file operations, running scripts, shell commands, system info
- email_task: anything about reading, sending, or searching email
- calendar_task: anything about calendar events, schedule, reminders for a specific time
- memory_query: the user is asking what you know about them, or telling you to remember a fact
- task_management: list/run/enable/disable scheduled tasks
- conversation: anything else — chit-chat, questions, general help

Reply with JUST the category name. Nothing else.

User request: {text}
Category:"""


class Brain:
    """Thin async wrapper over the Ollama HTTP API.

    The official `ollama` Python client is sync; we drive it via `asyncio.to_thread`
    so we never block the event loop. The streaming generator uses Ollama's
    /api/chat endpoint directly via httpx for true token-by-token output.
    """

    def __init__(
        self,
        model: str = "deepseek-r1:8b",
        base_url: str = "http://localhost:11434",
        temperature: float = 0.7,
        request_timeout: float = 120.0,
        user_name: str = "Sir",
    ):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.timeout = request_timeout
        self.user_name = user_name
        # Cached health state — populated by the first is_available() call and
        # only refreshed when force=True (i.e. an on-demand request). This kills
        # the periodic /api/tags polling that was flooding the log.
        self._is_up_cache: Optional[bool] = None

    # ----- health ---------------------------------------------------------
    async def is_available(self, force: bool = False) -> bool:
        """Return cached Ollama-up state; only hits the network when force=True
        or no check has run yet."""
        if not force and self._is_up_cache is not None:
            return self._is_up_cache
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.base_url}/api/tags")
                r.raise_for_status()
                tags = r.json().get("models", [])
                names = [m.get("name", "") for m in tags]
                up = any(self.model in n for n in names)
        except Exception as exc:
            log.debug("Ollama health check failed: %s", exc)
            up = False
        self._is_up_cache = up
        log.info("Ollama health check: %s (model=%s)", "up" if up else "down", self.model)
        return up

    async def wait_until_available(self, max_wait: float = 60.0) -> bool:
        """Poll until Ollama is up or max_wait elapses. Always forces fresh checks."""
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            if await self.is_available(force=True):
                return True
            await asyncio.sleep(1.5)
        return False

    # ----- prompt construction --------------------------------------------
    def build_system_prompt(self, memory_context: str) -> str:
        """Render the Jarvis personality + memory block + current timestamp."""
        return SYSTEM_PROMPT_TEMPLATE.format(
            user_name=self.user_name,
            memory_context=memory_context or "(no memories stored yet)",
            datetime=datetime.now().strftime("%A, %B %d %Y, %I:%M %p"),
        )

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Rough token count for budgeting (chars / 4)."""
        return max(1, len(text) // 4)

    # ----- chat -----------------------------------------------------------
    async def chat(
        self,
        messages: list[dict[str, str]],
        memory_context: str = "",
        system_override: Optional[str] = None,
    ) -> str:
        """Non-streaming chat. Returns the full response as a string."""
        sys_prompt = system_override or self.build_system_prompt(memory_context)
        full = [{"role": "system", "content": sys_prompt}] + messages
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    r = await client.post(
                        f"{self.base_url}/api/chat",
                        json={
                            "model": self.model,
                            "messages": full,
                            "stream": False,
                            "options": {"temperature": self.temperature},
                        },
                    )
                    r.raise_for_status()
                    data = r.json()
                    return (data.get("message") or {}).get("content", "").strip()
            except Exception as exc:
                last_err = exc
                log.warning("Ollama chat attempt %d failed: %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Ollama chat failed after 3 attempts: {last_err}")

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        memory_context: str = "",
        system_override: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """Stream tokens as they arrive. Yields delta strings."""
        sys_prompt = system_override or self.build_system_prompt(memory_context)
        full = [{"role": "system", "content": sys_prompt}] + messages
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": full,
                    "stream": True,
                    "options": {"temperature": self.temperature},
                },
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    msg = chunk.get("message") or {}
                    delta = msg.get("content", "")
                    if delta:
                        yield delta
                    if chunk.get("done"):
                        return

    # ----- intent classification ------------------------------------------
    async def classify_intent(self, text: str) -> str:
        """Map free-form user input to one of seven intent categories."""
        prompt = INTENT_PROMPT.format(text=text)
        try:
            reply = await self.chat(
                messages=[{"role": "user", "content": prompt}],
                system_override="You are a precise classifier. Output one word.",
            )
        except Exception as exc:
            log.warning("Intent classification failed; defaulting to conversation: %s", exc)
            return "conversation"

        choice = reply.strip().lower().splitlines()[0] if reply else ""
        # Strip common decorations the model adds.
        for ch in ("`", "*", '"', "'", ".", ","):
            choice = choice.replace(ch, "")
        choice = choice.strip()
        valid = {
            "browser_task",
            "system_task",
            "email_task",
            "calendar_task",
            "conversation",
            "memory_query",
            "task_management",
        }
        if choice in valid:
            return choice
        # Heuristic fallback for noisy outputs.
        for k in valid:
            if k in choice:
                return k
        return "conversation"
