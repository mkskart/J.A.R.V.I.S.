"""Inbound Telegram long-poll loop  ->  tools/telegram_listener.py

Bridges incoming Telegram messages into the SAME `_handle_input(context, text)`
path used by voice, the dashboard, and /api/command — one brain, four front
doors. Transport is long-polling via python-telegram-bot's `Application`
(no webhook, no inbound port), so it works behind NAT / Tailscale on the Pi.

SECURITY (hard requirement): only messages from the authorized chat id are
processed. Everything else is dropped with a warning. The assistant can dispatch
code execution to the laptop agent, so an unauthorized sender reaching
`_handle_input` could run commands on the user's machine. The allowlist check in
`dispatch_message` runs BEFORE `_handle_input` is ever called.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)

TELEGRAM_MAX = 4096          # Telegram's hard per-message character cap.
_CHUNK = 4000                # Send chunks a touch under the cap for headroom.


def _chunks(text: str, size: int = _CHUNK):
    """Yield <=size pieces of `text`, preferring to break on newlines."""
    text = text or ""
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        if cut <= 0:
            cut = size
        yield text[:cut]
        text = text[cut:].lstrip("\n")
    if text:
        yield text


async def _send_chunked(send: Callable[..., Awaitable], text: str) -> None:
    """Send a (possibly long) reply, split to Telegram's 4096-char limit.

    Plain text (parse_mode=None) on purpose: assistant replies routinely contain
    underscores / asterisks / backticks that break Telegram's Markdown parser,
    which would make the existing send_message silently drop the whole message.
    """
    parts = list(_chunks(text)) or [text or "(no response)"]
    for chunk in parts:
        try:
            await send(chunk, parse_mode=None)
        except TypeError:
            # Sender doesn't accept parse_mode — fall back to a positional call.
            await send(chunk)


async def dispatch_message(
    context,
    chat_id: str,
    text: str,
    allowed_chat_id: str,
    send: Callable[..., Awaitable],
    handle_input: Optional[Callable[..., Awaitable]] = None,
) -> bool:
    """Process one inbound message. Returns True if handled, False if dropped.

    The chat-id allowlist is enforced HERE, before `_handle_input` is called.
    `handle_input` is injectable so this is unit-testable without importing the
    heavy `jarvis` module; in production it lazily resolves to `jarvis._handle_input`.
    """
    text = (text or "").strip()
    if not text:
        return False

    # ---- SECURITY GATE: drop anything not from the authorized chat ----
    if not allowed_chat_id or str(chat_id) != str(allowed_chat_id):
        log.warning("Dropping Telegram message from unauthorized chat %s", chat_id)
        return False

    if handle_input is None:
        from jarvis import _handle_input as handle_input  # lazy: avoid import cycle

    # Serialize handling so rapid messages don't interleave shared context.state.
    lock = getattr(context, "handle_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        setattr(context, "handle_lock", lock)

    try:
        async with lock:
            reply = await handle_input(context, text)
    except Exception:
        log.exception("Telegram handler error")
        reply = "Sorry — something went wrong handling that."

    await _send_chunked(send, reply or "(no response)")
    return True


async def telegram_receive_loop(context, stop_event: asyncio.Event) -> None:
    """Long-poll Telegram via PTB and bridge each message to `_handle_input`.

    Reuses the live `context.telegram` client: its bot token, its authorized
    chat id, and its `send_message` sender. Runs until `stop_event` is set (or
    the task is cancelled), then tears the PTB application down cleanly.
    """
    tg = getattr(context, "telegram", None)
    token = getattr(tg, "bot_token", "") if tg else ""
    allowed_chat_id = str(getattr(tg, "chat_id", "") or "") if tg else ""

    if not token:
        log.info("Telegram inbound disabled (no bot token).")
        return
    if not allowed_chat_id:
        # No allowlist -> do not listen (security rule: we must not accept input
        # we can't attribute to the authorized user).
        log.warning(
            "Telegram inbound disabled: no authorized chat id. Set TELEGRAM_CHAT_ID "
            "(or run chat-id detection) and restart."
        )
        return

    try:
        from telegram import Update  # type: ignore  # noqa: F401
        from telegram.ext import Application, MessageHandler, filters  # type: ignore
    except ImportError as exc:
        log.error("python-telegram-bot not installed; inbound disabled: %s", exc)
        return

    send = tg.send_message  # reuse the existing sender (no second bot connection)

    async def on_message(update, ptb_ctx) -> None:
        chat = update.effective_chat
        msg = update.effective_message
        chat_id = str(chat.id) if chat else ""
        text = (getattr(msg, "text", "") if msg else "") or ""
        # Optional polish: show "typing..." while we think (best-effort).
        if chat and text.strip() and str(chat.id) == allowed_chat_id:
            try:
                await ptb_ctx.bot.send_chat_action(chat_id=chat.id, action="typing")
            except Exception:
                pass
        await dispatch_message(context, chat_id, text, allowed_chat_id, send)

    app = Application.builder().token(token).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))

    log.info("Telegram inbound loop starting (authorized chat %s).", allowed_chat_id)
    await app.initialize()
    await app.start()
    # drop_pending_updates: don't replay a backlog on restart — a stale command
    # ("deploy the app") must not auto-execute hours later.
    await app.updater.start_polling(drop_pending_updates=True)
    try:
        await stop_event.wait()
    except asyncio.CancelledError:
        pass
    finally:
        try:
            await app.updater.stop()
            await app.stop()
            await app.shutdown()
        except Exception:
            log.exception("Telegram inbound loop shutdown error")
        log.info("Telegram inbound loop stopped.")
