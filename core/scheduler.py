"""APScheduler-based async scheduler.

Jobs are sourced from `tasks.task_loader`. We expose helpers to fetch job status
for the dashboard and emit Telegram alerts on job failures.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

log = logging.getLogger(__name__)

HISTORY_PATH = Path(__file__).resolve().parent.parent / "data" / "task_history.json"


class Scheduler:
    """Wraps AsyncIOScheduler with task-history persistence and Telegram on failure."""

    def __init__(self, context, timezone: str = "America/Chicago"):
        self.context = context
        self.timezone = timezone
        self._scheduler = AsyncIOScheduler(timezone=timezone)
        self._jobs: dict[str, dict[str, Any]] = {}
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not HISTORY_PATH.exists():
            HISTORY_PATH.write_text("[]", encoding="utf-8")

    # ------------------------------------------------------------------
    def start(self) -> None:
        """Start the underlying APScheduler."""
        if not self._scheduler.running:
            self._scheduler.start()
            log.info("Scheduler started in tz=%s", self.timezone)

    def shutdown(self) -> None:
        """Stop the scheduler without waiting for pending jobs."""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            log.info("Scheduler stopped.")

    # ------------------------------------------------------------------
    def register_task(
        self,
        name: str,
        description: str,
        schedule: dict[str, Any],
        run_coro,
    ) -> None:
        """Register a single task with the scheduler.

        `run_coro` is an async callable accepting the JarvisContext and returning a string.
        """
        trigger = self._build_trigger(schedule)
        if trigger is None:
            log.warning("Skipping task %s: invalid schedule %s", name, schedule)
            return

        async def wrapper():
            # Logged BEFORE the enabled check / _run_task so we can tell
            # from the log whether APScheduler is firing jobs at all.
            log.info("Scheduler executing task: %s", name)
            await self._run_task(name, run_coro)

        job = self._scheduler.add_job(wrapper, trigger=trigger, id=name, replace_existing=True)
        self._jobs[name] = {
            "name": name,
            "description": description,
            "schedule": schedule,
            "enabled": True,
            "last_run": None,
            "last_result": None,
            "last_error": None,
            "job_id": job.id,
        }
        log.info("Registered task: %s (%s)", name, schedule)

    def _build_trigger(self, schedule: dict[str, Any]):
        kwargs = dict(schedule)
        kind = kwargs.pop("trigger", None)
        try:
            if kind == "cron":
                return CronTrigger(timezone=self.timezone, **kwargs)
            if kind == "interval":
                return IntervalTrigger(timezone=self.timezone, **kwargs)
            if kind == "date":
                return DateTrigger(timezone=self.timezone, **kwargs)
        except Exception as exc:
            log.error("Trigger build failed: %s", exc)
        return None

    # ------------------------------------------------------------------
    async def _run_task(self, name: str, run_coro) -> None:
        info = self._jobs.get(name, {})
        if not info.get("enabled", True):
            log.info("Skipping disabled task: %s", name)
            return

        log.info("Task starting: %s", name)
        started = datetime.utcnow()
        result: Optional[str] = None
        error: Optional[str] = None
        try:
            result = await run_coro(self.context)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            log.exception("Task %s raised an error", name)
            if self.context.telegram is not None:
                try:
                    await self.context.telegram.send_jarvis_alert(
                        f"Task failed: {name}", error
                    )
                except Exception:
                    pass

        info["last_run"] = started.isoformat()
        info["last_result"] = result
        info["last_error"] = error
        self._append_history(name, started, result, error)
        log.info("Task finished: %s (ok=%s)", name, error is None)

    def _append_history(
        self, name: str, started: datetime, result: Optional[str], error: Optional[str]
    ) -> None:
        """Write a single line of history to data/task_history.json."""
        try:
            log_data = json.loads(HISTORY_PATH.read_text(encoding="utf-8") or "[]")
        except Exception:
            log_data = []
        log_data.append(
            {
                "name": name,
                "started_at": started.isoformat(),
                "ok": error is None,
                "result": (result or "")[:500],
                "error": error,
            }
        )
        # Cap history to the last 500 entries.
        log_data = log_data[-500:]
        HISTORY_PATH.write_text(json.dumps(log_data, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # Dashboard helpers
    # ------------------------------------------------------------------
    def get_job_status(self) -> list[dict[str, Any]]:
        """Snapshot of every registered task for the dashboard."""
        out = []
        for name, info in self._jobs.items():
            job = self._scheduler.get_job(name)
            next_run = job.next_run_time.isoformat() if job and job.next_run_time else None
            out.append({**info, "next_run": next_run})
        return out

    async def run_now(self, name: str) -> bool:
        """Fire a task immediately, off-schedule."""
        job = self._scheduler.get_job(name)
        if job is None:
            return False
        await asyncio.to_thread(job.modify, next_run_time=datetime.utcnow())
        return True

    def set_enabled(self, name: str, enabled: bool) -> bool:
        """Pause or resume a task without removing it."""
        if name not in self._jobs:
            return False
        self._jobs[name]["enabled"] = enabled
        job = self._scheduler.get_job(name)
        if job:
            if enabled:
                job.resume()
            else:
                job.pause()
        return True
