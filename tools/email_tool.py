"""Gmail integration via the Google API client.

OAuth2 flow:
1. User drops a credentials file at data/google_credentials.json.
2. First run pops a browser to authorize. Token saved to data/google_token.json.
3. Subsequent runs reuse the token (auto-refreshes if needed).
"""

from __future__ import annotations

import asyncio
import base64
import logging
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


class GoogleAuth:
    """Shared OAuth credentials loader for Gmail + Calendar tools."""

    def __init__(self, credentials_path: Path | str, token_path: Path | str,
                 scopes: list[str] = None):
        self.credentials_path = Path(credentials_path)
        self.token_path = Path(token_path)
        self.scopes = scopes or DEFAULT_SCOPES
        self._creds = None

    def get_credentials(self):
        """Return valid google.oauth2.credentials.Credentials, refreshing/prompting as needed."""
        if self._creds is not None and self._creds.valid:
            return self._creds

        try:
            from google.auth.transport.requests import Request  # type: ignore
            from google.oauth2.credentials import Credentials  # type: ignore
            from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
        except ImportError as exc:
            log.error("Google auth libraries not installed: %s", exc)
            return None

        creds = None
        if self.token_path.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(self.token_path), self.scopes)
            except Exception as exc:
                log.warning("Failed to load saved token: %s", exc)
                creds = None

        if creds is None or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                except Exception as exc:
                    log.warning("Token refresh failed: %s", exc)
                    creds = None

        if creds is None or not creds.valid:
            if not self.credentials_path.exists():
                log.error(
                    "Google credentials missing at %s. Download an OAuth client JSON "
                    "from console.cloud.google.com (Desktop app) and place it there.",
                    self.credentials_path,
                )
                return None
            flow = InstalledAppFlow.from_client_secrets_file(
                str(self.credentials_path), self.scopes
            )
            creds = flow.run_local_server(port=0)
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
            log.info("Google credentials saved to %s", self.token_path)

        self._creds = creds
        return creds


class EmailTool:
    """Async-friendly Gmail read/send wrapper."""

    def __init__(self, auth: GoogleAuth):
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
        self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    # ------------------------------------------------------------------
    async def get_unread_emails(self, max_results: int = 10) -> list[dict[str, Any]]:
        """Return list of recent unread emails (newest first)."""
        return await asyncio.to_thread(self._get_unread_sync, max_results)

    def _get_unread_sync(self, max_results: int) -> list[dict[str, Any]]:
        svc = self._service_sync()
        if svc is None:
            return []
        try:
            resp = svc.users().messages().list(
                userId="me", q="is:unread", maxResults=max_results
            ).execute()
            ids = [m["id"] for m in resp.get("messages", [])]
            return [self._summarize_message(svc, mid) for mid in ids]
        except Exception as exc:
            log.error("Gmail list failed: %s", exc)
            return []

    def _summarize_message(self, svc, msg_id: str) -> dict[str, Any]:
        m = svc.users().messages().get(
            userId="me", id=msg_id, format="metadata",
            metadataHeaders=["Subject", "From", "Date"],
        ).execute()
        headers = {h["name"]: h["value"] for h in m.get("payload", {}).get("headers", [])}
        return {
            "id": msg_id,
            "subject": headers.get("Subject", "(no subject)"),
            "from": headers.get("From", "(unknown)"),
            "date": headers.get("Date", ""),
            "snippet": m.get("snippet", ""),
        }

    async def get_email_by_id(self, email_id: str) -> Optional[dict[str, Any]]:
        """Full message body for a single email."""
        return await asyncio.to_thread(self._get_full_sync, email_id)

    def _get_full_sync(self, email_id: str) -> Optional[dict[str, Any]]:
        svc = self._service_sync()
        if svc is None:
            return None
        try:
            m = svc.users().messages().get(userId="me", id=email_id, format="full").execute()
        except Exception as exc:
            log.error("Gmail get failed: %s", exc)
            return None
        headers = {h["name"]: h["value"] for h in m.get("payload", {}).get("headers", [])}
        body = self._extract_body(m.get("payload", {}))
        return {
            "id": email_id,
            "subject": headers.get("Subject", "(no subject)"),
            "from": headers.get("From", "(unknown)"),
            "to": headers.get("To", ""),
            "date": headers.get("Date", ""),
            "snippet": m.get("snippet", ""),
            "body": body,
        }

    @staticmethod
    def _extract_body(payload: dict[str, Any]) -> str:
        """Depth-first scan for the first text/plain body in the MIME tree."""
        if not payload:
            return ""
        if payload.get("mimeType", "").startswith("text/plain"):
            data = payload.get("body", {}).get("data", "")
            if data:
                try:
                    return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                except Exception:
                    return ""
        for part in payload.get("parts", []) or []:
            body = EmailTool._extract_body(part)
            if body:
                return body
        return ""

    async def send_email(self, to: str, subject: str, body: str) -> bool:
        """Send a plaintext email. Returns True on success."""
        return await asyncio.to_thread(self._send_sync, to, subject, body)

    def _send_sync(self, to: str, subject: str, body: str) -> bool:
        svc = self._service_sync()
        if svc is None:
            return False
        try:
            mime = MIMEText(body)
            mime["to"] = to
            mime["subject"] = subject
            raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("utf-8")
            svc.users().messages().send(userId="me", body={"raw": raw}).execute()
            return True
        except Exception as exc:
            log.error("Gmail send failed: %s", exc)
            return False

    async def search_emails(self, query: str) -> list[dict[str, Any]]:
        """Gmail search-query syntax (e.g., 'from:foo subject:bar')."""
        return await asyncio.to_thread(self._search_sync, query)

    def _search_sync(self, query: str) -> list[dict[str, Any]]:
        svc = self._service_sync()
        if svc is None:
            return []
        try:
            resp = svc.users().messages().list(
                userId="me", q=query, maxResults=20
            ).execute()
            ids = [m["id"] for m in resp.get("messages", [])]
            return [self._summarize_message(svc, mid) for mid in ids]
        except Exception as exc:
            log.error("Gmail search failed: %s", exc)
            return []
