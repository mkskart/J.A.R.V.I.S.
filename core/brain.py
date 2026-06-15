"""Brain — tiered router over multiple providers  ->  replaces  core/brain.py

The PUBLIC interface is unchanged from the original single-Ollama Brain
(`chat`, `chat_stream`, `classify_intent`, `build_system_prompt`,
`estimate_tokens`, `is_available`, `wait_until_available`), so existing call
sites keep working with no edits. Internally it now owns two providers and picks
one per request:

  FAST  -> local Ollama 3B : instant, private, offline. Routing, chit-chat,
           short factual replies.
  SMART -> Claude          : planning, multi-step reasoning, coding, agentic work.

Callers may force a tier with `tier=Tier.FAST|SMART`; otherwise `route()` infers
it from the classified intent plus a few keyword signals. The only change a
caller *needs* to make to benefit is passing `intent=` into chat_stream (one line
in `_handle_input`); everything else is automatic.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from enum import Enum
from typing import AsyncIterator, Optional

from core.providers import AnthropicProvider, LLMProvider, OllamaProvider

log = logging.getLogger(__name__)


class Tier(str, Enum):
    FAST = "fast"
    SMART = "smart"
    AUTO = "auto"


# De-Windows-ified, service-aware personality. Note it now describes the laptop
# agent and multi-device reality instead of "running on your Windows computer".
SYSTEM_PROMPT_TEMPLATE = """You are Jarvis, {user_name}'s personal AI assistant. \
You run as an always-on service on a Raspberry Pi and can act across {user_name}'s \
devices: this hub, a laptop agent (which can run Claude Code, shell, and file \
operations), and a phone. You are professional, concise, and slightly witty. You \
never ramble. You get things done.

Capabilities:
- Browse the web and perform web tasks
- Dispatch coding / system tasks to the laptop agent (which runs Claude Code)
- Read and send Gmail; read and create Google Calendar events
- Send and receive Telegram messages
- Remember things across all conversations
- Run scheduled tasks

What you know about {user_name} so far:
{memory_context}

Current date and time: {datetime}

When a request needs a tool or another device, state briefly what you're doing; \
the system handles execution. Address the user as "{user_name}"."""


# Keyword fast-paths for intent classification. A single confident match avoids a
# model round-trip entirely -- which is the whole point on a Pi.
_INTENT_PATTERNS = {
    "email_task": r"\b(email|inbox|unread|gmail|mail)\b",
    "calendar_task": r"\b(calendar|schedule|agenda|event|meeting|appointment)\b",
    "browser_task": r"\b(search|google|browse|open .*\.(com|org|net)|look up|website|url)\b",
    # Deliberately narrow: only clearly code/ops-shaped phrases, so that
    # "build me a study plan" or "run my week" do NOT get dispatched to the
    # laptop. Overloaded bare words (build, run, file, push) are excluded.
    "system_task": r"\b(refactor|recompile|claude ?code|deploy the|"
                   r"git (commit|push|pull)|commit and push|"
                   r"run the (script|command|build|tests?)|fix the bug|"
                   r"debug the|compile the|build the (app|project|site|bitstream)|"
                   r"open a terminal|shell command)\b",
    "memory_query": r"\b(remember|what do you know about me|forget|note that)\b",
    "task_management": r"\b(scheduled task|list tasks|enable task|disable task|cron job)\b",
}

# Signals that escalate a plain "conversation" to the SMART tier.
_SMART_SIGNALS = re.compile(
    r"\b(plan|strategy|design|architect|analy[sz]e|compare|debug|"
    r"how (do|should|can|would)|write (me )?(a |some )?(code|script|essay|plan)|"
    r"study plan|exam|optimi[sz]e|step[- ]by[- ]step|trade-?offs?)\b",
    re.IGNORECASE,
)


class Brain:
    def __init__(
        self,
        fast: Optional[LLMProvider] = None,
        smart: Optional[LLMProvider] = None,
        user_name: str = "Sir",
        default_tier: Tier = Tier.AUTO,
    ):
        self.fast = fast
        self.smart = smart
        self.user_name = user_name
        self.default_tier = default_tier

    # ----- construction from config.yaml ---------------------------------
    @classmethod
    def from_config(cls, config: dict, user_name: str = "Sir") -> "Brain":
        """Build a Brain from the new `brain:` block in config.yaml. This is the
        one-line swap in bootstrap_context(): Brain(...) -> Brain.from_config(...)."""
        bcfg = config.get("brain", {})
        fcfg = bcfg.get("fast", {})
        scfg = bcfg.get("smart", {})
        fast = OllamaProvider(
            model=fcfg.get("model", "llama3.2:3b"),
            base_url=fcfg.get("base_url", "http://localhost:11434"),
            temperature=fcfg.get("temperature", 0.7),
            request_timeout=fcfg.get("request_timeout", 120.0),
        )
        smart = AnthropicProvider(
            model=scfg.get("model", "claude-sonnet-4-6"),
            temperature=scfg.get("temperature", 0.7),
            max_tokens=scfg.get("max_tokens", 2048),
            request_timeout=scfg.get("request_timeout", 120.0),
        )
        return cls(
            fast=fast,
            smart=smart,
            user_name=user_name,
            default_tier=Tier(bcfg.get("default_tier", "auto")),
        )

    # ----- routing -------------------------------------------------------
    def route(self, text: str, intent: str = "conversation", tier: Tier = Tier.AUTO) -> LLMProvider:
        """Pick a provider. An explicit tier wins; AUTO infers from intent+text.
        Always degrades gracefully to whichever provider exists."""
        if tier == Tier.FAST:
            return self.fast or self.smart
        if tier == Tier.SMART:
            return self.smart or self.fast

        smart_intents = {"system_task", "browser_task"}
        wants_smart = intent in smart_intents or bool(_SMART_SIGNALS.search(text))
        chosen = (self.smart if wants_smart else self.fast) or self.fast or self.smart
        log.info("route intent=%s auto -> %s", intent, getattr(chosen, "name", "?"))
        return chosen

    # ----- health --------------------------------------------------------
    async def is_available(self, force: bool = False) -> bool:
        """True if ANY tier is reachable -- the service can still function on one."""
        ups = []
        if self.fast:
            ups.append(await self.fast.is_available())
        if self.smart:
            ups.append(await self.smart.is_available())
        return any(ups)

    async def wait_until_available(self, max_wait: float = 60.0) -> bool:
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            if await self.is_available(force=True):
                return True
            await asyncio.sleep(1.5)
        return False

    # ----- prompt --------------------------------------------------------
    def build_system_prompt(self, memory_context: str) -> str:
        return SYSTEM_PROMPT_TEMPLATE.format(
            user_name=self.user_name,
            memory_context=memory_context or "(no memories stored yet)",
            datetime=datetime.now().strftime("%A, %B %d %Y, %I:%M %p"),
        )

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return max(1, len(text) // 4)

    # ----- chat ----------------------------------------------------------
    async def chat(
        self,
        messages: list[dict],
        memory_context: str = "",
        system_override: Optional[str] = None,
        tier: Tier = Tier.AUTO,
        intent: str = "conversation",
    ) -> str:
        system = system_override or self.build_system_prompt(memory_context)
        text = messages[-1]["content"] if messages else ""
        provider = self.route(text, intent=intent, tier=tier)
        return await provider.chat(messages, system)

    async def chat_stream(
        self,
        messages: list[dict],
        memory_context: str = "",
        system_override: Optional[str] = None,
        tier: Tier = Tier.AUTO,
        intent: str = "conversation",
    ) -> AsyncIterator[str]:
        system = system_override or self.build_system_prompt(memory_context)
        text = messages[-1]["content"] if messages else ""
        provider = self.route(text, intent=intent, tier=tier)
        async for delta in provider.chat_stream(messages, system):
            yield delta

    # ----- intent classification ----------------------------------------
    async def classify_intent(self, text: str) -> str:
        """Hybrid classifier: keyword fast-path first (zero latency), then fall
        back to the FAST model ONLY when keywords are ambiguous. This kills the
        per-request model round-trip the old Brain paid on every single input."""
        lowered = text.lower()
        hits = [intent for intent, pat in _INTENT_PATTERNS.items() if re.search(pat, lowered)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            return "conversation"

        provider = self.fast or self.smart
        if provider is None:
            return hits[0]
        cats = ", ".join(_INTENT_PATTERNS.keys()) + ", conversation"
        prompt = f"Classify into exactly one of: {cats}. Reply with one word.\n\nRequest: {text}\nCategory:"
        try:
            reply = await provider.chat(
                [{"role": "user", "content": prompt}],
                system="You are a precise classifier. Output one word.",
            )
        except Exception as exc:
            log.warning("Intent disambiguation failed: %s", exc)
            return hits[0]

        first = reply.strip().lower().split()[0] if reply.strip() else ""
        choice = re.sub(r"[^a-z_]", "", first)
        valid = set(_INTENT_PATTERNS.keys()) | {"conversation"}
        return choice if choice in valid else hits[0]
