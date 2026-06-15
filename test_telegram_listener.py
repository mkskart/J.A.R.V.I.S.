"""Unit tests for the inbound Telegram listener.

These avoid importing the heavy `jarvis` / `python-telegram-bot` modules by
injecting a fake `handle_input` into `dispatch_message` — the same seam
production uses to lazily resolve `jarvis._handle_input`. So they assert the
security gate and the round-trip without any network, bot token, or model.

Run:  python -m unittest test_telegram_listener.py
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tools.telegram_listener import _chunks, dispatch_message  # noqa: E402


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_message_roundtrips_and_sends(self):
        """An authorized chat reaches _handle_input and its reply is sent back."""
        ctx = types.SimpleNamespace()
        handle = AsyncMock(return_value="pong, sir.")
        send = AsyncMock()

        ok = await dispatch_message(
            ctx, chat_id="123", text="ping", allowed_chat_id="123",
            send=send, handle_input=handle,
        )

        self.assertTrue(ok)
        handle.assert_awaited_once_with(ctx, "ping")
        send.assert_awaited()
        sent = "".join(call.args[0] for call in send.await_args_list)
        self.assertIn("pong", sent)

    async def test_unauthorized_chat_is_dropped_before_handle(self):
        """A foreign chat id must be dropped BEFORE _handle_input — the security rule."""
        ctx = types.SimpleNamespace()
        handle = AsyncMock(return_value="should not run")
        send = AsyncMock()

        ok = await dispatch_message(
            ctx, chat_id="999", text="refactor the auth module with claude code",
            allowed_chat_id="123", send=send, handle_input=handle,
        )

        self.assertFalse(ok)
        handle.assert_not_awaited()   # _handle_input never reached
        send.assert_not_awaited()     # nothing sent back

    async def test_empty_allowlist_drops_everything(self):
        """No authorized chat id configured => accept nothing."""
        ctx = types.SimpleNamespace()
        handle = AsyncMock(return_value="x")
        send = AsyncMock()

        ok = await dispatch_message(
            ctx, chat_id="123", text="hi", allowed_chat_id="",
            send=send, handle_input=handle,
        )

        self.assertFalse(ok)
        handle.assert_not_awaited()

    def test_long_reply_is_chunked_under_cap(self):
        """Replies over Telegram's 4096 cap are split into multiple sends."""
        parts = list(_chunks("A" * 9000))
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 4096 for p in parts))


if __name__ == "__main__":
    unittest.main()
