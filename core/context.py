"""Shared runtime context — settings, logging, and a registry of live modules.

Every long-lived module (brain, memory, tools, scheduler) is attached to a single
JarvisContext instance and threaded through tasks. This keeps construction
explicit and makes the system trivially testable: swap a module for a fake on the
context and the rest of the codebase keeps working.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml
from dotenv import load_dotenv
from rich.logging import RichHandler

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_config(path: Path | str = ROOT_DIR / "config.yaml") -> dict[str, Any]:
    """Read the YAML config from disk. Raises FileNotFoundError if missing."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"config.yaml not found at {config_path}")
    with config_path.open("r", encoding="utf-8") as fp:
        return yaml.safe_load(fp) or {}


def load_env() -> None:
    """Load secrets from .env (no-op if file is absent)."""
    load_dotenv(ROOT_DIR / ".env", override=False)


def configure_logging(config: dict[str, Any]) -> logging.Logger:
    """Configure root logging with a rotating file handler plus rich console output."""
    log_cfg = config.get("logging", {})
    level = getattr(logging, log_cfg.get("level", "INFO").upper(), logging.INFO)
    log_dir = ROOT_DIR / log_cfg.get("log_dir", "data/logs")
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)
    # Wipe any pre-existing handlers so reruns in the same process don't double-log.
    for h in list(root.handlers):
        root.removeHandler(h)

    rich_handler = RichHandler(rich_tracebacks=True, show_path=False, markup=True)
    rich_handler.setLevel(level)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "jarvis.log",
        maxBytes=log_cfg.get("max_bytes", 5 * 1024 * 1024),
        backupCount=log_cfg.get("backup_count", 7),
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s")
    )

    root.addHandler(rich_handler)
    root.addHandler(file_handler)
    return logging.getLogger("jarvis")


@dataclass
class JarvisContext:
    """Single source of truth for live modules and config at runtime.

    Modules are attached after construction so we can build them in dependency order.
    Tasks receive this context and call .brain / .memory / .speak / etc.
    """

    config: dict[str, Any]
    logger: logging.Logger
    started_at: datetime = field(default_factory=datetime.utcnow)

    # Modules (assigned post-init by jarvis.py).
    brain: Any = None
    memory: Any = None
    voice_in: Any = None
    voice_out: Any = None
    browser: Any = None
    interpreter: Any = None
    email: Any = None
    calendar: Any = None
    telegram: Any = None
    scheduler: Any = None
    task_loader: Any = None
    dashboard: Any = None

    # Mutable runtime state for the dashboard.
    state: dict[str, Any] = field(
        default_factory=lambda: {
            "voice_mode": "idle",       # idle | listening | thinking | speaking
            "last_user_text": "",
            "last_jarvis_text": "",
            "chat_history": [],
        }
    )

    def uptime_seconds(self) -> float:
        """Seconds since the context was created."""
        return (datetime.utcnow() - self.started_at).total_seconds()

    async def speak(self, text: str) -> None:
        """Convenience accessor for task code: `await context.speak('hi')`."""
        if self.voice_out is None:
            self.logger.info("[speak-noop] %s", text)
            return
        await self.voice_out.speak_async(text)

    def env(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Fetch an env var without sprinkling os.getenv everywhere."""
        return os.getenv(key, default)

    def push_chat(self, role: str, text: str) -> None:
        """Append to the rolling in-memory chat log for the dashboard."""
        self.state["chat_history"].append(
            {"role": role, "text": text, "ts": datetime.utcnow().isoformat()}
        )
        # Bound the in-memory history so a long session doesn't balloon.
        if len(self.state["chat_history"]) > 500:
            self.state["chat_history"] = self.state["chat_history"][-500:]


def bootstrap_context() -> JarvisContext:
    """One-call helper: load env+config+logging AND fully wire core modules.

    Returns a context with brain / memory / voice_out / email / calendar /
    telegram all initialized. jarvis.py adds the rest (voice_in, browser,
    interpreter, scheduler, task_loader, dashboard) after this returns.
    Tasks that grab a context through the scheduler can rely on these six
    being present.
    """
    load_env()
    config = load_config()
    logger = configure_logging(config)
    context = JarvisContext(config=config, logger=logger)

    jarvis_cfg = config.get("jarvis", {})
    ollama_cfg = config.get("ollama", {})
    voice_cfg = config.get("voice", {})
    mem_cfg = config.get("memory", {})
    google_cfg = config.get("google", {})
    user_name = jarvis_cfg.get("user_name", "Sir")

    # --- Brain (Ollama wrapper) --------------------------------------
    try:
        from core.brain import Brain  # local import to avoid import cycles

        context.brain = Brain(
            model=ollama_cfg.get("model", "deepseek-r1:8b"),
            base_url=ollama_cfg.get("base_url", "http://localhost:11434"),
            temperature=ollama_cfg.get("temperature", 0.7),
            request_timeout=ollama_cfg.get("request_timeout", 120),
            user_name=user_name,
        )
    except Exception:
        logger.exception("bootstrap: Brain init failed")

    # --- Memory (Mem0 / SQLite fallback) -----------------------------
    try:
        from core.memory import Memory

        context.memory = Memory(
            db_path=ROOT_DIR / mem_cfg.get("db_path", "data/memory.db"),
            ollama_model=ollama_cfg.get("model", "deepseek-r1:8b"),
            ollama_base_url=ollama_cfg.get("base_url", "http://localhost:11434"),
            embedder_model=mem_cfg.get("embedder_model", "all-MiniLM-L6-v2"),
            max_per_context=mem_cfg.get("max_memories_per_context", 15),
            user_id=mem_cfg.get("user_id", "jarvis_user"),
        )
    except Exception:
        logger.exception("bootstrap: Memory init failed")

    # --- Voice output (pyttsx3) --------------------------------------
    try:
        from core.voice_output import VoiceOutput

        context.voice_out = VoiceOutput(
            rate=voice_cfg.get("tts_rate", 175),
            volume=voice_cfg.get("tts_volume", 0.9),
        )
    except Exception:
        logger.exception("bootstrap: VoiceOutput init failed")

    # --- Google email + calendar -------------------------------------
    try:
        from tools.email_tool import EmailTool, GoogleAuth
        from tools.calendar_tool import CalendarTool

        auth = GoogleAuth(
            credentials_path=ROOT_DIR / google_cfg.get(
                "credentials_path", "data/google_credentials.json"
            ),
            token_path=ROOT_DIR / google_cfg.get("token_path", "data/google_token.json"),
            scopes=google_cfg.get("scopes"),
        )
        context.email = EmailTool(auth)
        context.calendar = CalendarTool(auth)
    except Exception:
        logger.exception("bootstrap: EmailTool/CalendarTool init failed")

    # --- Telegram ----------------------------------------------------
    try:
        from tools.telegram_tool import TelegramTool

        context.telegram = TelegramTool()
    except Exception:
        logger.exception("bootstrap: TelegramTool init failed")

    logger.info(
        "bootstrap_context wired: brain=%s memory=%s voice_out=%s email=%s calendar=%s telegram=%s",
        context.brain is not None,
        context.memory is not None,
        context.voice_out is not None,
        context.email is not None,
        context.calendar is not None,
        context.telegram is not None,
    )
    return context
