#!/usr/bin/env python3
"""Dispatch a Vexa bot into a Google Meet call.

Usage:
    python dispatch.py https://meet.google.com/abc-defg-hij
    python dispatch.py abc-defg-hij --bot-name "Demo Bot"

    # Also try to register a per-user webhook (see README: this is expected to
    # fail for LAN/loopback URLs because of Vexa's SSRF guard):
    python dispatch.py <url> --register-user-webhook https://your-tunnel.example/vexa/webhook

Env:
    VEXA_API_URL   default http://localhost:18056
    VEXA_API_KEY   required, the vxa_... key printed by `make all`
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

# Load ./.env next to this file (not the shell's cwd) so the scripts work from
# anywhere. Real environment variables always WIN over the file: load_dotenv
# does not override what is already set, so `VEXA_API_KEY=... python dispatch.py`
# still beats the file for one-off overrides.
load_dotenv(Path(__file__).with_name(".env"))

# Google Meet codes look like abc-defg-hij (3-4-3 lowercase letters).
MEET_CODE_RE = re.compile(r"\b([a-z]{3}-[a-z]{4}-[a-z]{3})\b")


def extract_meeting_code(value: str) -> str:
    """Pull the native meeting id out of a Meet URL, or accept a bare code."""
    match = MEET_CODE_RE.search(value.strip().lower())
    if not match:
        raise SystemExit(
            f"Could not find a Google Meet code (abc-defg-hij) in: {value!r}"
        )
    return match.group(1)


def dump(label: str, response: httpx.Response) -> None:
    """Print the full raw response — field names here are what you build against."""
    print(f"\n--- {label}: HTTP {response.status_code} ---")
    try:
        print(json.dumps(response.json(), indent=2))
    except ValueError:
        print(response.text or "(empty body)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a Vexa bot into a Google Meet call.")
    parser.add_argument("meeting", help="Google Meet URL or bare meeting code")
    parser.add_argument("--bot-name", default="BloomOps Bot")
    parser.add_argument(
        "--language",
        default="en",
        help=(
            "Pin the STT language (ISO code) instead of auto-detecting. Auto-detect "
            "costs ~2.4s of CPU on EVERY audio chunk, and because the bot submits "
            "audio serially, that overhead directly reduces how much speech gets "
            "transcribed. Pass --language '' to restore auto-detection."
        ),
    )
    parser.add_argument(
        "--register-user-webhook",
        metavar="URL",
        help="Also PUT this URL to /user/webhook (expect an SSRF rejection for local URLs)",
    )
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
    headers = {"X-API-Key": api_key, "Content-Type": "application/json"}

    with httpx.Client(timeout=30.0) as client:
        if args.register_user_webhook:
            # NOTE: the request body field names for PUT /user/webhook are NOT pinned
            # in Vexa's contract goldens. Confirm against http://localhost:18056/docs
            # and adjust if this 422s.
            body = {
                "webhook_url": args.register_user_webhook,
                "webhook_secret": os.environ.get("VEXA_WEBHOOK_SECRET", ""),
            }
            resp = client.put(f"{api_url}/user/webhook", headers=headers, json=body)
            dump("PUT /user/webhook", resp)

        payload = {
            "platform": "google_meet",
            "native_meeting_id": code,
            "bot_name": args.bot_name,
        }
        # Accepted by the create-bot handler (bot_spawn/router.py: language=body.get("language"))
        # and forwarded to the STT request as its `language` form field. Sending it makes
        # faster-whisper skip per-chunk language detection.
        if args.language:
            payload["language"] = args.language
        print(f"Dispatching bot to google_meet/{code} ...")
        resp = client.post(f"{api_url}/bots", headers=headers, json=payload)
        dump("POST /bots", resp)

        if resp.status_code >= 400:
            return 1

    print(
        "\nBot dispatched. Admit it in the Meet UI, talk for ~30s, then end the call.\n"
        f"Poll the transcript with:\n"
        f"  python poll_transcript.py {code}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
