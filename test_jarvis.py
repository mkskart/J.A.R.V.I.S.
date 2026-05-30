"""Smoke tests for Jarvis components.

These tests stub external services so they run without Ollama, a microphone,
network access, or Google credentials. They confirm wiring and basic
contracts; integration testing happens by running `python jarvis.py`.

Run:  python -m unittest test_jarvis.py
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


class ImportSmokeTests(unittest.TestCase):
    """If imports break, everything else breaks. Catch that first."""

    def test_core_imports(self):
        import core.brain  # noqa: F401
        import core.context  # noqa: F401
        import core.memory  # noqa: F401
        import core.scheduler  # noqa: F401
        import core.voice_input  # noqa: F401
        import core.voice_output  # noqa: F401

    def test_tools_imports(self):
        import tools.browser_tool  # noqa: F401
        import tools.calendar_tool  # noqa: F401
        import tools.email_tool  # noqa: F401
        import tools.interpreter_tool  # noqa: F401
        import tools.telegram_tool  # noqa: F401

    def test_tasks_imports(self):
        import tasks.daily_briefing  # noqa: F401
        import tasks.example_task  # noqa: F401
        import tasks.task_loader  # noqa: F401

    def test_dashboard_imports(self):
        import dashboard.server  # noqa: F401
        import dashboard.routes.chat  # noqa: F401
        import dashboard.routes.memory  # noqa: F401
        import dashboard.routes.status  # noqa: F401
        import dashboard.routes.tasks  # noqa: F401


class BrainTests(unittest.IsolatedAsyncioTestCase):
    async def test_intent_classification_fallback(self):
        from core.brain import Brain

        b = Brain()

        async def fake_chat(messages, **kwargs):
            return "browser_task"

        with patch.object(b, "chat", side_effect=fake_chat):
            self.assertEqual(await b.classify_intent("search google"), "browser_task")

    async def test_intent_invalid_defaults_to_conversation(self):
        from core.brain import Brain

        b = Brain()

        async def fake_chat(messages, **kwargs):
            return "asparagus"

        with patch.object(b, "chat", side_effect=fake_chat):
            self.assertEqual(await b.classify_intent("hi"), "conversation")

    def test_system_prompt_contains_user_name(self):
        from core.brain import Brain

        b = Brain(user_name="Karthik")
        p = b.build_system_prompt(memory_context="- likes coffee")
        self.assertIn("Karthik", p)
        self.assertIn("- likes coffee", p)


class MemoryFallbackTests(unittest.IsolatedAsyncioTestCase):
    """If Mem0 isn't installed, the fallback SQLite store still works."""

    async def test_add_and_search_fallback(self):
        import tempfile

        from core.memory import Memory

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mem.db"
            mem = Memory(db_path=db)
            # Force fallback even if Mem0 is installed (test reproducibility).
            mem._mem0 = None
            mem._init_fallback()

            await mem.add_memory("I live in Austin", "Got it.")
            results = await mem.get_relevant_memories("Austin")
            self.assertTrue(any("Austin" in (r.get("memory") or "") for r in results))

            all_ = await mem.get_all_memories()
            self.assertEqual(len(all_), 1)


class TaskLoaderTests(unittest.TestCase):
    def test_task_modules_have_required_attrs(self):
        import tasks.daily_briefing as db
        import tasks.example_task as ex

        for mod in (db, ex):
            self.assertTrue(hasattr(mod, "TASK_NAME"))
            self.assertTrue(hasattr(mod, "TASK_DESCRIPTION"))
            self.assertTrue(hasattr(mod, "SCHEDULE"))
            self.assertTrue(callable(getattr(mod, "run")))


class DashboardAppTests(unittest.TestCase):
    """The FastAPI app should build without touching the network."""

    def test_create_app_smoke(self):
        from dashboard.server import create_app

        fake_ctx = MagicMock()
        fake_ctx.config = {"dashboard": {"host": "localhost", "port": 8080}}
        fake_ctx.scheduler = None
        fake_ctx.brain = None
        fake_ctx.memory = None
        app = create_app(fake_ctx)
        self.assertIsNotNone(app)


if __name__ == "__main__":
    unittest.main()
