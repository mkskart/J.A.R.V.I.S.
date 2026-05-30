"""Google Calendar integration.

Reuses GoogleAuth from email_tool so a single OAuth flow covers both services.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Optional

log = logging.getLogger(__name__)


class CalendarTool:
    """Async wrapper for Google Calendar primary calendar reads + writes."""

    def __init__(self, auth):
        self.auth = auth
        self._service = None

    def _service_sync(self):
        if self._service is not None:
            return self._service
        try:
            from googleapiclient.discovery import build  # type: ignore
        except ImportError as exc:
            log.error("googleapiclient not installed: %s", exc)
            return None
        creds = self.auth.get_credentials()
        if creds is None:
            return None
        self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    # ------------------------------------------------------------------
    async def get_todays_events(self) -> list[dict[str, Any]]:
        """All events on the local-day window starting at midnight."""
        return await asyncio.to_thread(self._todays_sync)

    def _todays_sync(self) -> list[dict[str, Any]]:
        now = datetime.now().astimezone()
        start = datetime.combine(now.date(), dtime.min, tzinfo=now.tzinfo)
        end = start + timedelta(days=1)
        return self._list(start, end)

    async def get_upcoming_events(self, days: int = 7) -> list[dict[str, Any]]:
        """Events from now through `days` ahead, sorted by start time."""
        return await asyncio.to_thread(self._upcoming_sync, days)

    def _upcoming_sync(self, days: int) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        return self._list(now, now + timedelta(days=days))

    def _list(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        svc = self._service_sync()
        if svc is None:
            return []
        try:
            resp = svc.events().list(
                calendarId="primary",
                timeMin=start.isoformat(),
                timeMax=end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
            ).execute()
        except Exception as exc:
            log.error("Calendar list failed: %s", exc)
            return []
        events = []
        for ev in resp.get("items", []):
            events.append({
                "id": ev.get("id"),
                "title": ev.get("summary", "(no title)"),
                "start": (ev.get("start") or {}).get("dateTime")
                        or (ev.get("start") or {}).get("date"),
                "end": (ev.get("end") or {}).get("dateTime")
                      or (ev.get("end") or {}).get("date"),
                "location": ev.get("location", ""),
                "description": ev.get("description", ""),
            })
        return events

    async def get_next_event(self) -> Optional[dict[str, Any]]:
        """The single next upcoming event, or None if calendar is empty."""
        events = await self.get_upcoming_events(days=14)
        return events[0] if events else None

    async def create_event(
        self,
        title: str,
        start_datetime: datetime,
        end_datetime: datetime,
        description: str = "",
        location: str = "",
    ) -> bool:
        """Create a single event on the primary calendar."""
        return await asyncio.to_thread(
            self._create_sync, title, start_datetime, end_datetime, description, location
        )

    def _create_sync(self, title, start_dt, end_dt, description, location) -> bool:
        svc = self._service_sync()
        if svc is None:
            return False
        try:
            event_body = {
                "summary": title,
                "description": description,
                "location": location,
                "start": {"dateTime": start_dt.isoformat()},
                "end": {"dateTime": end_dt.isoformat()},
            }
            svc.events().insert(calendarId="primary", body=event_body).execute()
            return True
        except Exception as exc:
            log.error("Calendar create failed: %s", exc)
            return False

    @staticmethod
    def format_events(events: list[dict[str, Any]]) -> str:
        """Render a list of events as a human-readable bullet list."""
        if not events:
            return "Your calendar is clear, sir."
        lines = []
        for ev in events:
            start_raw = ev.get("start", "")
            try:
                start_pretty = datetime.fromisoformat(start_raw.replace("Z", "+00:00")).strftime(
                    "%a %I:%M %p"
                )
            except Exception:
                start_pretty = start_raw
            loc = f" @ {ev['location']}" if ev.get("location") else ""
            lines.append(f"- {start_pretty}: {ev['title']}{loc}")
        return "\n".join(lines)
