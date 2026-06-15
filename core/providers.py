"""LLM provider abstraction  ->  drop in at  core/providers.py

Defines one async interface (`LLMProvider`) and two implementations:

  - OllamaProvider    : local models via Ollama /api/chat. Fast, private, offline.
  - AnthropicProvider : Claude via the Messages API. Smart, agentic, cloud.

Providers are STATELESS: message history and the system prompt are passed in by
the caller. The Brain router (core/brain.py) owns provider selection. This file
intentionally has zero new dependencies beyond httpx, which the project already
uses, so it stays light on the Pi.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator, Optional, Protocol, runtime_checkable

import httpx

log = logging.getLogger(__name__)


@runtime_checkable
class LLMProvider(Protocol):
    """Minimal contract every brain backend must satisfy."""

    name: str

    async def is_available(self) -> bool: ...

    async def chat(self, messages: list[dict], system: str) -> str: ...

    def chat_stream(self, messages: list[dict], system: str) -> AsyncIterator[str]: ...


# ---------------------------------------------------------------------------
# Local: Ollama  (the FAST tier)
# ---------------------------------------------------------------------------
class OllamaProvider:
    """Local Ollama backend.

    This is the original Brain.chat / chat_stream logic lifted out almost
    verbatim, so the FAST tier behaves exactly as the old single-model Brain did.
    """

    name = "ollama"

    def __init__(
        self,
        model: str = "llama3.2:3b",
        base_url: str = "http://localhost:11434",
        temperature: float = 0.7,
        request_timeout: float = 120.0,
    ):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.timeout = request_timeout

    async def is_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.base_url}/api/tags")
                r.raise_for_status()
                names = [m.get("name", "") for m in r.json().get("models", [])]
                return any(self.model in n for n in names)
        except Exception as exc:
            log.debug("Ollama health check failed: %s", exc)
            return False

    async def chat(self, messages: list[dict], system: str) -> str:
        full = [{"role": "system", "content": system}] + messages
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
                    return (r.json().get("message") or {}).get("content", "").strip()
            except Exception as exc:
                last_err = exc
                log.warning("Ollama chat attempt %d failed: %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Ollama chat failed after 3 attempts: {last_err}")

    async def chat_stream(self, messages: list[dict], system: str) -> AsyncIterator[str]:
        full = [{"role": "system", "content": system}] + messages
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
                    delta = (chunk.get("message") or {}).get("content", "")
                    if delta:
                        yield delta
                    if chunk.get("done"):
                        return


# ---------------------------------------------------------------------------
# Cloud: Anthropic / Claude  (the SMART tier)
# ---------------------------------------------------------------------------
class AnthropicProvider:
    """Claude via the Messages API.

    Used for planning, multi-step reasoning, coding, and anything agentic that a
    small local model can't do reliably. Raw httpx (no SDK) to keep deps minimal;
    swap to the `anthropic` package later if you want native typing.
    """

    name = "anthropic"
    API_URL = "https://api.anthropic.com/v1/messages"
    API_VERSION = "2023-06-01"

    def __init__(
        self,
        model: str = "claude-sonnet-4-6",
        api_key: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        request_timeout: float = 120.0,
    ):
        self.model = model
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = request_timeout

    def _headers(self) -> dict:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": self.API_VERSION,
            "content-type": "application/json",
        }

    async def is_available(self) -> bool:
        # Cheap check: do we have a key? A real ping would burn tokens.
        return bool(self.api_key)

    async def chat(self, messages: list[dict], system: str) -> str:
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "system": system,          # NB: system is a top-level field, not a message
            "messages": messages,
        }
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    r = await client.post(self.API_URL, headers=self._headers(), json=body)
                    r.raise_for_status()
                    data = r.json()
                    parts = [
                        b.get("text", "")
                        for b in data.get("content", [])
                        if b.get("type") == "text"
                    ]
                    return "".join(parts).strip()
            except Exception as exc:
                last_err = exc
                log.warning("Anthropic chat attempt %d failed: %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Anthropic chat failed after 3 attempts: {last_err}")

    async def chat_stream(self, messages: list[dict], system: str) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "system": system,
            "messages": messages,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", self.API_URL, headers=self._headers(), json=body
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    # Anthropic SSE: interleaved `event:` and `data:` lines. We only
                    # need the data payloads.
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[len("data:"):].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        event = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    etype = event.get("type")
                    if etype == "content_block_delta":
                        delta = event.get("delta", {})
                        if delta.get("type") == "text_delta":
                            text = delta.get("text", "")
                            if text:
                                yield text
                    elif etype == "message_stop":
                        return
