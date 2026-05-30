"""One-shot helper to authorize Gmail + Calendar before the first Jarvis launch.

Usage:
    1. Create an OAuth Desktop client at console.cloud.google.com.
    2. Download credentials.json and place it at data/google_credentials.json.
    3. Run: python google_auth.py
    4. A browser window opens; sign in; the token is saved to data/google_token.json.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.context import load_config  # noqa: E402
from tools.email_tool import GoogleAuth  # noqa: E402


def main() -> None:
    cfg = load_config()
    google_cfg = cfg.get("google", {})
    creds_path = ROOT / google_cfg.get("credentials_path", "data/google_credentials.json")
    token_path = ROOT / google_cfg.get("token_path", "data/google_token.json")

    if not creds_path.exists():
        print(f"[ERROR] credentials file missing at {creds_path}")
        print(
            "Create an OAuth 2.0 Desktop client at console.cloud.google.com,\n"
            "download the JSON, and save it to the path above."
        )
        sys.exit(1)

    auth = GoogleAuth(
        credentials_path=creds_path,
        token_path=token_path,
        scopes=google_cfg.get("scopes"),
    )
    creds = auth.get_credentials()
    if creds is None:
        print("[ERROR] OAuth flow failed.")
        sys.exit(1)
    print(f"[OK] Token saved to {token_path}")
    print("Gmail and Calendar are ready, sir.")


if __name__ == "__main__":
    main()
