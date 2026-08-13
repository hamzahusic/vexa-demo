#!/usr/bin/env python3
"""Ask a Vexa bot to leave a meeting — the counterpart to dispatch.py.

Usage:
    python stop_bot.py https://meet.google.com/abc-defg-hij
    python stop_bot.py abc-defg-hij

This is a GRACEFUL leave, not a kill. DELETE /bots/{platform}/{native_meeting_id}
sets the meeting's `stop_requested` flag and publishes {"action": "leave"} to the
bot's redis command channel; the bot hears it, leaves the call, and emits a
terminal lifecycle event. The run is classified `completed(stopped)` — a user
stop is never counted as a failure. If the bot does not respond, meeting-api
tears the container down as a backstop.

Use it when you don't want to wait out the 10-minute aloneness timer.

Config comes from ./.env (see .env.example) or the real environment.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from dispatch import dump, extract_meeting_code

load_dotenv(Path(__file__).with_name(".env"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Tell a Vexa bot to leave its meeting.")
    parser.add_argument("meeting", help="Google Meet URL or bare meeting code")
    parser.add_argument("--platform", default="google_meet")
    args = parser.parse_args()

    api_url = os.environ.get("VEXA_API_URL", "http://localhost:18056").rstrip("/")
    api_key = os.environ.get("VEXA_API_KEY", "")
    if not api_key:
        raise SystemExit(
            "VEXA_API_KEY is not set.\n"
            "Put it in ./.env (see .env.example), or export it:\n"
            "  export VEXA_API_KEY=vxa_...   # the key printed by `make all`"
        )

    code = extract_meeting_code(args.meeting)
    url = f"{api_url}/bots/{args.platform}/{code}"

    print(f"Asking the bot to leave {args.platform}/{code} ...")
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.delete(url, headers={"X-API-Key": api_key})
    except httpx.HTTPError as exc:
        raise SystemExit(f"Could not reach Vexa at {api_url}: {exc!r}")

    dump("DELETE /bots", resp)

    # 404 means there is no ACTIVE meeting for this code — already stopped, already
    # finished, or never dispatched. Not worth an error exit for a stop command.
    if resp.status_code == 404:
        print("\nNo active bot for that code — nothing to stop.")
        return 0
    if resp.status_code >= 400:
        return 1

    print(
        "\nLeave requested. The bot exits within a few seconds and the meeting is\n"
        f"finalized as completed(stopped). Fetch the transcript with:\n"
        f"  python poll_transcript.py {code}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(130)
