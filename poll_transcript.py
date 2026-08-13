#!/usr/bin/env python3
"""Fallback path: poll for the transcript instead of waiting on a webhook.

Vexa's webhook delivery is documented by its own maintainers as never having
fired against a real external receiver, so this script proves the
join -> transcribe -> retrieve leg independently of it.

Once the transcript is in, it is passed to the Claude API to produce meeting
notes and action items in the exact shape operations-portal-backend accepts,
and the validated result is written to notes_<code>.json. That step is skipped
when ANTHROPIC_API_KEY is unset, so the transcript path works without it.

Usage:
    python poll_transcript.py abc-defg-hij
    python poll_transcript.py https://meet.google.com/abc-defg-hij --once
    python poll_transcript.py abc-defg-hij --no-notes
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

from dispatch import extract_meeting_code
from transcript_fmt import fetch_transcript, format_transcript, print_transcript

load_dotenv(Path(__file__).with_name(".env"))

TERMINAL_STATUSES = {"completed", "failed", "stopped"}


def summarize(payload: dict, code: str, out_path: str | None) -> int:
    """Generate notes + action items from a finished transcript.

    Imported lazily so that a run with --no-notes, or one on a machine where the
    anthropic SDK was never installed, still fetches transcripts normally.

    Returns an exit code: a *requested* summary that fails is a real failure and
    reports 1, while an unconfigured or impossible one is a skip and reports 0 —
    the transcript above it printed fine either way.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "[skip] notes: ANTHROPIC_API_KEY is not set.\n"
            "       Add it to ./.env to get notes and action items:\n"
            "         ANTHROPIC_API_KEY=sk-ant-...",
            flush=True,
        )
        return 0

    if not (payload.get("segments") or []):
        print("[skip] notes: nothing was transcribed, so there is nothing to summarize.")
        return 0

    from meeting_notes import (
        DEFAULT_MODEL,
        _reference_date,
        generate,
        print_notes,
        save_notes,
    )

    model = os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL
    print(f"\n[ai] generating notes + action items with {model} ...", flush=True)

    try:
        notes = generate(
            format_transcript(payload),
            meeting_date=_reference_date(payload),
            model=model,
        )
    except Exception as exc:
        print(f"[error] notes generation failed: {exc}", flush=True)
        return 1

    print_notes(notes)
    destination = out_path or str(Path(__file__).with_name(f"notes_{code}.json"))
    try:
        save_notes(notes, payload, destination, model)
    except OSError as exc:
        print(f"[error] could not write {destination}: {exc}", flush=True)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Poll Vexa for a meeting transcript.")
    parser.add_argument("meeting", help="Google Meet URL or bare meeting code")
    parser.add_argument("--interval", type=float, default=10.0, help="seconds between polls")
    parser.add_argument("--once", action="store_true", help="fetch once and exit")
    parser.add_argument(
        "--no-notes",
        action="store_true",
        help="just print the transcript; skip the Claude notes/action-items step",
    )
    parser.add_argument(
        "--notes-out",
        metavar="PATH",
        help="where to write the JSON (default: ./notes_<meeting-code>.json)",
    )
    args = parser.parse_args()

    code = extract_meeting_code(args.meeting)

    while True:
        try:
            payload = fetch_transcript("google_meet", code)
        except httpx.HTTPStatusError as exc:
            print(f"[warn] HTTP {exc.response.status_code}: {exc.response.text[:200]}")
            if args.once:
                return 1
            time.sleep(args.interval)
            continue

        status = payload.get("status", "?")
        segments = payload.get("segments") or []
        print(f"[poll] status={status} segments={len(segments)}", flush=True)

        if args.once or status in TERMINAL_STATUSES:
            print_transcript(payload)
            if args.no_notes:
                return 0
            return summarize(payload, code, args.notes_out)

        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(130)
