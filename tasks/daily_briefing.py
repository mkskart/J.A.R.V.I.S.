"""Built-in daily briefing task — 8 AM weather/email/calendar/memory summary.

Every step (calendar, email, memory, LLM synthesis, TTS, Telegram) is logged
on entry and exit and wrapped in its own try/except so one failure can't take
down the whole task silently. The entire run() body sits inside an
asyncio.timeout(120) so a hung dependency raises TimeoutError instead of
freezing the scheduler forever.
"""

from __future__ import annotations

import asyncio
import logging
import time

TASK_NAME = "daily_briefing"
TASK_DESCRIPTION = "Morning briefing with emails, calendar, and memory summary"
SCHEDULE = {"trigger": "cron", "hour": 8, "minute": 0}

logger = logging.getLogger(__name__)

TASK_TIMEOUT_SECONDS = 120


async def run(context) -> str:
    """Outer wrapper: enforce a hard timeout and log any uncaught exception."""
    logger.info("daily_briefing.run() ENTER (timeout=%ss)", TASK_TIMEOUT_SECONDS)
    started = time.monotonic()
    try:
        async with asyncio.timeout(TASK_TIMEOUT_SECONDS):
            result = await _run_briefing(context)
        logger.info(
            "daily_briefing.run() EXIT ok (chars=%d, elapsed=%.2fs)",
            len(result),
            time.monotonic() - started,
        )
        return result
    except asyncio.TimeoutError:
        logger.exception(
            "daily_briefing.run() TIMED OUT after %ss — one of the steps hung. "
            "Check the last 'Step N:' log line to see which one.",
            TASK_TIMEOUT_SECONDS,
        )
        return f"Briefing timed out after {TASK_TIMEOUT_SECONDS}s — see logs."
    except Exception:
        logger.exception("daily_briefing.run() CRASHED with uncaught exception")
        return "Briefing failed — see logs for traceback."


async def _run_briefing(context) -> str:
    cfg = context.config.get("scheduler", {}).get("daily_briefing", {})
    user_name = context.config.get("jarvis", {}).get("user_name", "Sir")
    logger.info(
        "daily_briefing config: include_calendar=%s include_emails=%s user=%s",
        cfg.get("include_calendar", True),
        cfg.get("include_emails", True),
        user_name,
    )

    pieces: list[str] = []

    # --- Step 1: Calendar --------------------------------------------
    logger.info("Step 1: fetching calendar")
    try:
        if not cfg.get("include_calendar", True):
            logger.info("Step 1: calendar SKIPPED (disabled in config)")
        elif context.calendar is None:
            logger.warning("Step 1: calendar SKIPPED (context.calendar is None)")
        else:
            t0 = time.monotonic()
            events = await context.calendar.get_todays_events()
            logger.info(
                "Step 1: calendar OK (%d events, %.2fs)",
                len(events) if events else 0,
                time.monotonic() - t0,
            )
            if events:
                rendered = context.calendar.format_events(events)
                pieces.append(f"Today's schedule:\n{rendered}")
            else:
                pieces.append("Your calendar is clear today.")
    except Exception:
        logger.exception("Step 1: calendar FAILED")

    # --- Step 2: Email -----------------------------------------------
    logger.info("Step 2: fetching email")
    try:
        if not cfg.get("include_emails", True):
            logger.info("Step 2: email SKIPPED (disabled in config)")
        elif context.email is None:
            logger.warning("Step 2: email SKIPPED (context.email is None)")
        else:
            t0 = time.monotonic()
            unread = await context.email.get_unread_emails(max_results=5)
            logger.info(
                "Step 2: email OK (%d unread, %.2fs)",
                len(unread) if unread else 0,
                time.monotonic() - t0,
            )
            if unread:
                bullets = "\n".join(
                    f"- {e['subject']} (from {e['from']})" for e in unread[:3]
                )
                pieces.append(f"You have {len(unread)} unread emails. Top messages:\n{bullets}")
            else:
                pieces.append("Inbox is clear — no unread mail.")
    except Exception:
        logger.exception("Step 2: email FAILED")

    # --- Step 3: Memory summary --------------------------------------
    logger.info("Step 3: fetching memory summary")
    try:
        if context.memory is None:
            logger.warning("Step 3: memory SKIPPED (context.memory is None)")
        else:
            t0 = time.monotonic()
            summary = await context.memory.get_memory_summary()
            logger.info(
                "Step 3: memory OK (%d chars, %.2fs)",
                len(summary) if summary else 0,
                time.monotonic() - t0,
            )
            if summary:
                pieces.append(summary)
    except Exception:
        logger.exception("Step 3: memory FAILED")

    raw = "\n\n".join(pieces) if pieces else "No briefing items available."
    logger.info("Assembled raw briefing (%d chars from %d pieces)", len(raw), len(pieces))

    # --- Step 4: LLM synthesis ---------------------------------------
    logger.info("Step 4: generating briefing via LLM")
    briefing = raw
    try:
        if context.brain is None:
            logger.warning("Step 4: LLM SKIPPED (context.brain is None)")
        else:
            t0 = time.monotonic()
            prompt = (
                f"Good morning, {user_name}. Synthesize the following data into a concise "
                "morning briefing (max 6 sentences). Speak in first person, professional and warm, "
                "the voice of a personal assistant. Do not list every detail — pick what matters.\n\n"
                f"DATA:\n{raw}\n\nBRIEFING:"
            )
            briefing = await context.brain.chat(
                messages=[{"role": "user", "content": prompt}],
                memory_context="",
            )
            logger.info(
                "Step 4: LLM OK (%d chars, %.2fs)",
                len(briefing) if briefing else 0,
                time.monotonic() - t0,
            )
    except Exception:
        logger.exception("Step 4: LLM FAILED; falling back to raw text")
        briefing = raw

    # --- Step 5: TTS --------------------------------------------------
    logger.info("Step 5: speaking briefing via TTS")
    try:
        if context.voice_out is None:
            logger.warning("Step 5: TTS SKIPPED (context.voice_out is None)")
        else:
            t0 = time.monotonic()
            await context.voice_out.speak_async(briefing)
            logger.info("Step 5: TTS OK (%.2fs)", time.monotonic() - t0)
    except Exception:
        logger.exception("Step 5: TTS FAILED")

    # --- Step 6: Telegram --------------------------------------------
    logger.info("Step 6: sending Telegram")
    try:
        tg = context.telegram
        if tg is None:
            logger.warning("Step 6: Telegram SKIPPED (context.telegram is None)")
        elif not tg.configured:
            logger.warning(
                "Step 6: Telegram SKIPPED (not configured): "
                "bot_token=%s chat_id=%s. Check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.",
                "set" if tg.bot_token else "MISSING",
                "set" if tg.chat_id else "MISSING",
            )
        else:
            t0 = time.monotonic()
            sent = await tg.send_jarvis_alert("Morning Briefing", briefing)
            if sent:
                logger.info(
                    "Step 6: Telegram OK (chat_id=%s, %.2fs)",
                    tg.chat_id,
                    time.monotonic() - t0,
                )
            else:
                logger.error(
                    "Step 6: Telegram send_jarvis_alert returned False "
                    "(see earlier telegram_tool log lines for the underlying cause)"
                )
    except Exception:
        logger.exception("Step 6: Telegram FAILED with exception")

    return briefing
