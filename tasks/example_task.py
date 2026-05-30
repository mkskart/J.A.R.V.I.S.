# EXAMPLE TASK — Copy this file, rename it, and customize it to add a new automation to Jarvis.
# Place any .py file following this pattern in the tasks/ folder and Jarvis will auto-discover it
# (no restart required — Jarvis watches this folder via watchdog).

# A task module needs three top-level constants and one async function.

TASK_NAME = "example_task"
TASK_DESCRIPTION = "An example task showing how to build automations for Jarvis"

# --- Schedule examples -----------------------------------------------------
# Every day at 9am:                   {"trigger": "cron", "hour": 9, "minute": 0}
# Every hour:                          {"trigger": "interval", "hours": 1}
# Every 30 minutes:                    {"trigger": "interval", "minutes": 30}
# Every Monday 7am:                    {"trigger": "cron", "day_of_week": "mon", "hour": 7}
# Once at a specific datetime (ISO):   {"trigger": "date", "run_date": "2026-01-15 09:30:00"}
SCHEDULE = {"trigger": "interval", "hours": 24}


async def run(context) -> str:
    """Entry point — must be `async def run(context) -> str`.

    The `context` object exposes everything Jarvis can do:

        context.brain        — talk to Ollama:        await context.brain.chat([...])
        context.memory       — read/write memories:   await context.memory.add_memory(...)
        context.email        — Gmail tool:            await context.email.get_unread_emails()
        context.calendar     — Google Calendar tool:  await context.calendar.get_todays_events()
        context.telegram     — Telegram bot:          await context.telegram.send_jarvis_alert(...)
        context.browser      — browser-use:           await context.browser.run_browser_task(...)
        context.interpreter  — Open Interpreter:      await context.interpreter.run_system_task(...)
        context.speak(text)  — TTS shorthand:         await context.speak("done")
        context.logger       — Python logger
        context.config       — full parsed config.yaml as a dict

    The return value is stored in data/task_history.json (truncated to 500 chars).
    """
    await context.speak("Example task is running.")
    if context.telegram is not None and context.telegram.configured:
        await context.telegram.send_jarvis_alert(
            "Example Task", "This ran successfully."
        )
    return "Example task completed successfully."
