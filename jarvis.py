"""Jarvis — main entry point.

Boots the runtime context, wires every module, starts the dashboard, and runs
the voice/text loops concurrently. Ctrl+C performs a clean shutdown.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

# Ensure the project root is on sys.path so subpackages import cleanly when
# someone runs `python jarvis.py` from anywhere.
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.context import bootstrap_context  # noqa: E402
from core.scheduler import Scheduler  # noqa: E402
from core.voice_input import VoiceInput  # noqa: E402

from tools.browser_tool import BrowserTool  # noqa: E402
from tools.interpreter_tool import InterpreterTool  # noqa: E402

from tasks.task_loader import TaskLoader  # noqa: E402

from dashboard.server import create_app  # noqa: E402

console = Console()
log = logging.getLogger("jarvis")


BANNER = r"""
     ██╗ █████╗ ██████╗ ██╗   ██╗██╗███████╗
     ██║██╔══██╗██╔══██╗██║   ██║██║██╔════╝
     ██║███████║██████╔╝██║   ██║██║███████╗
██   ██║██╔══██║██╔══██╗╚██╗ ██╔╝██║╚════██║
╚█████╔╝██║  ██║██║  ██║ ╚████╔╝ ██║███████║
 ╚════╝ ╚═╝  ╚═╝╚═╝  ╚═╝  ╚═══╝  ╚═╝╚══════╝
"""


def print_banner() -> None:
    """Splash screen on startup."""
    text = Text(BANNER, style="bold cyan")
    console.print(Panel(text, border_style="cyan", title="At your service, sir."))


# ---------------------------------------------------------------------
# Dependency presence check (gives a clearer error than ImportError later)
# ---------------------------------------------------------------------
REQUIRED_MODULES = [
    "yaml", "dotenv", "httpx", "fastapi", "uvicorn",
    "apscheduler", "rich",
]


def check_dependencies() -> list[str]:
    """Return a list of missing top-level modules (empty when all are present)."""
    missing = []
    for mod in REQUIRED_MODULES:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    return missing


# ---------------------------------------------------------------------
# Dashboard background thread
# ---------------------------------------------------------------------
def start_dashboard_in_thread(context, app) -> threading.Thread:
    """Run uvicorn on a daemon thread so it doesn't block the main asyncio loop."""
    cfg = context.config.get("dashboard", {})
    host = cfg.get("host", "localhost")
    port = int(cfg.get("port", 8080))

    config = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def _serve():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(server.serve())
        except Exception as exc:
            log.error("Dashboard server crashed: %s", exc)

    thread = threading.Thread(target=_serve, daemon=True, name="dashboard")
    thread.start()
    context._uvicorn_server = server  # type: ignore[attr-defined]
    return thread


# ---------------------------------------------------------------------
# Voice loop
# ---------------------------------------------------------------------
async def voice_loop(context) -> None:
    """Wake-word → record → transcribe → handle → speak."""
    voice_in = context.voice_in
    if voice_in is None:
        log.info("Voice input disabled; skipping voice loop.")
        return

    while True:
        context.state["voice_mode"] = "wake"
        ok = await voice_in.wait_for_wake_word()
        if not ok:
            await asyncio.sleep(0.5)
            continue

        voice_in.play_chime()
        console.print("[bold cyan]🎙️  Listening...[/bold cyan]")
        context.state["voice_mode"] = "listening"

        wav = await voice_in.record_until_silence()
        if not wav:
            context.state["voice_mode"] = "idle"
            continue

        text = await voice_in.transcribe(wav)
        if not text:
            context.state["voice_mode"] = "idle"
            continue

        console.print(f"[dim]you:[/dim] {text}")
        context.state["voice_mode"] = "thinking"
        context.state["last_user_text"] = text
        context.push_chat("user", text)

        reply = await _handle_input(context, text)
        context.state["voice_mode"] = "speaking"
        context.state["last_jarvis_text"] = reply
        context.push_chat("assistant", reply)
        if context.voice_out is not None and reply:
            await context.voice_out.speak_async(reply)
        console.print(f"[bold cyan]jarvis:[/bold cyan] {reply}\n")
        context.state["voice_mode"] = "idle"


# ---------------------------------------------------------------------
# Shared intent router (used by voice loop; the dashboard has its own copy
# in dashboard/routes/chat.py that also streams to the WebSocket).
# ---------------------------------------------------------------------
async def _handle_input(context, text: str) -> str:
    brain = context.brain
    if brain is None:
        return "Brain offline, sir."

    intent = "conversation"
    try:
        intent = await brain.classify_intent(text)
    except Exception:
        pass
    log.info("intent=%s text=%r", intent, text[:80])

    try:
        if intent == "browser_task" and context.browser is not None:
            return await context.browser.run_browser_task(text)
        if intent == "system_task" and context.device is not None:
            return await context.device.run_system_task(text)
        if intent == "email_task" and context.email is not None:
            unread = await context.email.get_unread_emails(max_results=5)
            if not unread:
                return "Inbox is clear, sir."
            return f"You have {len(unread)} unread:\n" + "\n".join(
                f"- {e['subject']} — {e['from']}" for e in unread
            )
        if intent == "calendar_task" and context.calendar is not None:
            events = await context.calendar.get_todays_events()
            return context.calendar.format_events(events)
        if intent == "memory_query" and context.memory is not None:
            return await context.memory.get_memory_summary()
        if intent == "task_management" and context.scheduler is not None:
            jobs = context.scheduler.get_job_status()
            if not jobs:
                return "No tasks registered."
            return "\n".join(
                f"- {j['name']} [{ 'on' if j['enabled'] else 'off' }] next: {j.get('next_run') or '-'}"
                for j in jobs
            )
    except Exception as exc:
        log.exception("Tool dispatch failed: %s", exc)

    # Default: streaming conversational reply.
    memory_context = ""
    if context.memory is not None:
        try:
            memory_context = await context.memory.format_memory_context(query=text)
        except Exception:
            memory_context = ""

    full = ""
    try:
        async for delta in brain.chat_stream(
            messages=[{"role": "user", "content": text}],
            memory_context=memory_context,
            intent=intent,
        ):
            full += delta
    except Exception as exc:
        log.exception("Chat stream failed: %s", exc)
        return f"My brain hiccuped, sir: {exc}"

    import re
    visible = re.sub(r"<think>[\s\S]*?</think>", "", full).strip()
    if context.memory is not None:
        try:
            await context.memory.add_memory(text, visible)
        except Exception:
            pass
    return visible or "(no response)"


# ---------------------------------------------------------------------
# Telegram chat-id detection on first run
# ---------------------------------------------------------------------
async def maybe_detect_telegram_chat(context) -> None:
    tg = context.telegram
    if tg is None:
        return
    if not tg.bot_token:
        log.info("Telegram disabled (no bot token).")
        return
    if tg.chat_id:
        return
    console.print(
        "[yellow]Telegram chat_id is empty. Send any message to the bot now "
        "and I'll capture it.[/yellow]"
    )
    try:
        chat_id = await tg.detect_chat_id(timeout_seconds=120)
        if chat_id:
            console.print(f"[green]Captured Telegram chat_id: {chat_id}[/green]")
    except Exception as exc:
        log.warning("Telegram detect failed: %s", exc)


# ---------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------
async def main_async() -> None:
    print_banner()

    missing = check_dependencies()
    if missing:
        console.print(
            f"[red]Missing dependencies:[/red] {', '.join(missing)}\n"
            "Run [cyan]setup.bat[/cyan] (or [cyan]pip install -r requirements.txt[/cyan])."
        )
        return

    context = bootstrap_context()
    log.info("Booting Jarvis...")
    # brain / memory / voice_out / email / calendar / telegram are wired by
    # bootstrap_context(). The rest of the modules below depend on knowing
    # config that isn't tied to a task-runtime context.
    jarvis_cfg = context.config.get("jarvis", {})
    ollama_cfg = context.config.get("ollama", {})
    voice_cfg = context.config.get("voice", {})

    # --- Voice input (mic + wake word) -------------------------------
    context.voice_in = VoiceInput(
        whisper_model=voice_cfg.get("whisper_model", "base"),
        wake_keyword=jarvis_cfg.get("wake_word", "jarvis"),
        mic_index=voice_cfg.get("microphone_index"),
        silence_threshold_ms=voice_cfg.get("silence_threshold_ms", 800),
        energy_threshold=voice_cfg.get("energy_threshold", 300),
        max_listen_seconds=voice_cfg.get("max_listen_seconds", 10),
    )

    # --- Local-action tools ------------------------------------------
    context.browser = BrowserTool(
        ollama_model=ollama_cfg.get("model"),
        ollama_base_url=ollama_cfg.get("base_url"),
    )
    from tools.device_tool import DeviceTool

    context.device = DeviceTool(
        laptop_base_url=context.config.get("devices", {})
        .get("laptop", {})
        .get("base_url", "http://localhost:8765")
    )

    # --- Scheduler + tasks -------------------------------------------
    context.scheduler = Scheduler(
        context, timezone=context.config.get("scheduler", {}).get("timezone", "UTC")
    )
    context.task_loader = TaskLoader(context, context.scheduler)
    context.task_loader.load_all()
    context.task_loader.start_hot_reload()
    context.scheduler.start()

    # --- Dashboard ----------------------------------------------------
    app = create_app(context)
    start_dashboard_in_thread(context, app)
    dash_cfg = context.config.get("dashboard", {})
    url = f"http://{dash_cfg.get('host', 'localhost')}:{dash_cfg.get('port', 8080)}"
    console.print(f"[green]Dashboard:[/green] {url}")
    if dash_cfg.get("auto_open_browser", True):
        try:
            webbrowser.open(url)
        except Exception:
            pass

    # --- Ollama health -----------------------------------------------
    console.print("[dim]Checking Ollama...[/dim]")
    if not await context.brain.is_available():
        console.print(
            "[yellow]Ollama isn't reachable. Install from https://ollama.com/download "
            "and run [bold]ollama pull deepseek-r1:8b[/bold]. "
            "Continuing — voice/dashboard work, but conversation needs Ollama.[/yellow]"
        )
        ready = await context.brain.wait_until_available(max_wait=30)
        if not ready:
            console.print("[yellow]Continuing without Ollama. Some features disabled.[/yellow]")

    # --- Telegram chat id (only the first time) -----------------------
    await maybe_detect_telegram_chat(context)

    # --- Greet --------------------------------------------------------
    user_name = context.config.get("jarvis", {}).get("user_name", "Sir")
    greeting = f"Online and at your service, {user_name}."
    console.print(f"[bold cyan]jarvis:[/bold cyan] {greeting}")
    if context.voice_out is not None:
        await context.voice_out.speak_async(greeting)

    # --- Run loops ----------------------------------------------------
    voice_task = asyncio.create_task(voice_loop(context), name="voice_loop")
    stop_event = asyncio.Event()

    # --- Inbound Telegram (long-poll) — same brain path as voice/dashboard ---
    tg_task = None
    if context.config.get("telegram", {}).get("poll_enabled", True):
        from tools.telegram_listener import telegram_receive_loop

        tg_task = asyncio.create_task(
            telegram_receive_loop(context, stop_event), name="telegram_loop"
        )

    def _on_signal(*_):
        log.info("Shutdown requested.")
        stop_event.set()

    try:
        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)
    except Exception:
        # On Windows the asyncio signal handlers can be flaky; KeyboardInterrupt
        # below will still catch Ctrl+C.
        pass

    try:
        await stop_event.wait()
    except KeyboardInterrupt:
        pass

    log.info("Shutting down...")
    stop_event.set()
    voice_task.cancel()
    try:
        await voice_task
    except (asyncio.CancelledError, Exception):
        pass

    if tg_task is not None:
        tg_task.cancel()
        await asyncio.gather(tg_task, return_exceptions=True)

    try:
        context.task_loader.stop_hot_reload()
    except Exception:
        pass
    try:
        context.scheduler.shutdown()
    except Exception:
        pass
    try:
        context.voice_in.close()
    except Exception:
        pass
    try:
        context.voice_out.shutdown()
    except Exception:
        pass
    try:
        srv = getattr(context, "_uvicorn_server", None)
        if srv is not None:
            srv.should_exit = True
    except Exception:
        pass
    console.print("[dim]Goodbye, sir.[/dim]")


def main() -> None:
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
