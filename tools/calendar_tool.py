import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from llm import llm_respond

_TOKEN_PATH = os.environ.get("GOOGLE_TOKEN", "token.json")
_service = None


def _get_service():
    global _service
    if _service is None:
        if not os.path.exists(_TOKEN_PATH):
            return None
        creds = Credentials.from_authorized_user_file(_TOKEN_PATH)
        _service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return _service


def _format_event(event: dict) -> str:
    summary = event.get("summary", "Untitled event")
    start = event.get("start", {})
    when = start.get("dateTime") or start.get("date") or ""
    if "T" in when:
        try:
            dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
            when = dt.astimezone().strftime("%-I:%M %p") if hasattr(dt, "astimezone") else dt.strftime("%H:%M")
        except ValueError:
            pass
    return f"{summary} at {when}" if when else summary


async def handle_calendar(text: str) -> str:
    service = _get_service()
    if service is None:
        return "Calendar isn't connected yet — drop a token.json in the project root."

    text_lower = text.lower()

    if "today" in text_lower or "schedule" in text_lower or ("what" in text_lower and ("on" in text_lower or "have" in text_lower)):
        now = datetime.now(timezone.utc)
        end = now + timedelta(days=1)

        events_result = service.events().list(
            calendarId="primary",
            timeMin=now.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
        ).execute()

        events = events_result.get("items", [])
        if not events:
            return "Nothing on your calendar today."

        formatted = [_format_event(e) for e in events[:3]]
        return "Today: " + "; ".join(formatted)

    return await llm_respond(text)
