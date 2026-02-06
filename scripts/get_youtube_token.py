#!/usr/bin/env python3
"""
One-time script to get YouTube OAuth2 refresh token.

Run this locally (not in Docker) to authenticate via browser.
"""

import os
import sys

# Add parent dir to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google_auth_oauthlib.flow import InstalledAppFlow
from dotenv import load_dotenv

load_dotenv()

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

def main():
    client_id = os.getenv("YOUTUBE_CLIENT_ID")
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET")

    if not client_id or not client_secret:
        print("Error: YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET must be set in .env")
        sys.exit(1)

    # Create OAuth flow from client secrets
    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost:8080/"]
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)

    print("Opening browser for YouTube authentication...")
    print("(If browser doesn't open, check the URL in terminal)")
    print()

    credentials = flow.run_local_server(port=8080)

    print()
    print("=" * 60)
    print("SUCCESS! Add this to your .env file:")
    print("=" * 60)
    print()
    print(f"YOUTUBE_REFRESH_TOKEN={credentials.refresh_token}")
    print()
    print("=" * 60)


if __name__ == "__main__":
    main()
