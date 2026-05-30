"""Telegram bot notifications.

`send_message` and `send_jarvis_alert` send markdown-formatted messages to the
configured chat_id. If chat_id is empty, `await detect_chat_id()` opens a
short-lived listener that captures the first message you send the bot and
persists the chat id to .env.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"


class TelegramTool:
    """Thin async wrapper around python-telegram-bot."""

    def __init__(self, bot_token: Optional[str] = None, chat_id: Optional[str] = None):
        self.bot_token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
        self._bot = None

    def _get_bot(self):
        if not self.bot_token:
            return None
        if self._bot is not None:
            return self._bot
        try:
            from telegram import Bot  # type: ignore

            self._bot = Bot(token=self.bot_token)
            return self._bot
        except Exception as exc:
            log.error("Telegram Bot init failed: %s", exc)
            return None

    # ------------------------------------------------------------------
    @property
    def configured(self) -> bool:
        """True only when both token and chat id are set."""
        return bool(self.bot_token and self.chat_id)

    async def send_message(self, text: str, parse_mode: Optional[str] = "Markdown") -> bool:
        """Send text to the configured chat. Pass parse_mode=None for plain text."""
        bot = self._get_bot()
        if bot is None:
            log.warning(
                "Telegram send_message skipped: bot is None "
                "(TELEGRAM_BOT_TOKEN missing or Bot init failed)."
            )
            return False
        if not self.chat_id:
            log.warning(
                "Telegram send_message skipped: chat_id is empty. "
                "Set TELEGRAM_CHAT_ID in .env or run chat-id detection."
            )
            return False
        try:
            await bot.send_message(chat_id=self.chat_id, text=text, parse_mode=parse_mode)
            return True
        except Exception:
            log.exception("Telegram send_message failed (chat_id=%s)", self.chat_id)
            return False

    async def send_jarvis_alert(self, title: str, body: str) -> bool:
        """Send a formatted alert: bold title, body, signed by Jarvis.

        Uses HTML parse mode and escapes title/body so arbitrary user content
        (underscores, asterisks, brackets — common in emails/calendar entries)
        can't break the Telegram parser and silently drop the message.
        """
        msg = (
            f"🤖 <b>{html.escape(title)}</b>\n\n"
            f"{html.escape(body)}\n\n"
            f"<i>— Jarvis</i>"
        )
        return await self.send_message(msg, parse_mode="HTML")

    # ------------------------------------------------------------------
    async def detect_chat_id(self, timeout_seconds: int = 120) -> Optional[str]:
        """Wait for the next inbound message and persist its chat id to .env.

        Use this on first-run when TELEGRAM_CHAT_ID is empty.
        """
        if not self.bot_token:
            log.warning("Cannot detect chat id: TELEGRAM_BOT_TOKEN is empty.")
            return None
        try:
            from telegram import Update  # type: ignore
            from telegram.ext import Application, MessageHandler, filters  # type: ignore
        except ImportError as exc:
            log.error("python-telegram-bot not installed: %s", exc)
            return None

        app = Application.builder().token(self.bot_token).build()
        captured: dict[str, str] = {}
        done = asyncio.Event()

        async def on_msg(update: Update, _ctx) -> None:
            if update.effective_chat:
                captured["chat_id"] = str(update.effective_chat.id)
                await update.message.reply_text(
                    "Got it, sir. Chat ID captured — Jarvis is online."
                )
                done.set()

        app.add_handler(MessageHandler(filters.ALL, on_msg))

        print(
            "[Jarvis] Send any message to your Telegram bot now "
            f"(waiting up to {timeout_seconds}s)..."
        )

        await app.initialize()
        await app.start()
        await app.updater.start_polling()
        try:
            await asyncio.wait_for(done.wait(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            log.warning("No Telegram message received; aborting chat-id detection.")
        finally:
            await app.updater.stop()
            await app.stop()
            await app.shutdown()

        chat_id = captured.get("chat_id")
        if chat_id:
            self.chat_id = chat_id
            os.environ["TELEGRAM_CHAT_ID"] = chat_id
            self._persist_env("TELEGRAM_CHAT_ID", chat_id)
            log.info("Telegram chat id captured and saved.")
        return chat_id

    @staticmethod
    def _persist_env(key: str, value: str) -> None:
        """Update or append a key=value entry in the .env file."""
        if not ENV_PATH.exists():
            ENV_PATH.write_text(f"{key}={value}\n", encoding="utf-8")
            return
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
        replaced = False
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                replaced = True
                break
        if not replaced:
            lines.append(f"{key}={value}")
        ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
