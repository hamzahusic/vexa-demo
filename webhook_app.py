"""Minimal FastAPI receiver for Vexa webhooks.

    uvicorn webhook_app:app --host 0.0.0.0 --port 8000

--host 0.0.0.0 matters: bound to 127.0.0.1 the Docker containers cannot reach it.

Env:
    VEXA_WEBHOOK_SECRET  shared secret; must equal VEXA_SYSTEM_WEBHOOK_SECRET in Vexa's .env
    VEXA_API_URL         default http://localhost:18056
    VEXA_API_KEY         required to fetch the transcript

Envelope shape is pinned by Vexa's contract golden
(core/meetings/contracts/webhook.v1/golden/Envelope.meeting-completed.json):

    {"event_id": "...", "event_type": "meeting.completed", "api_version": "2026-03-01",
     "created_at": "...", "data": {"meeting": {"id": 11367, "platform": "google_meet",
     "native_meeting_id": "abc-defg-hij", "status": "completed", ...}}}

The envelope carries NO transcript — only the identifiers. We fetch the transcript
separately from GET /transcripts/{platform}/{native_meeting_id}.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, Request, Response

from transcript_fmt import fetch_transcript, print_transcript

# Must run before the module-level reads below. transcript_fmt reads its own
# config lazily, so importing it above this line is safe.
load_dotenv(Path(__file__).with_name(".env"))

WEBHOOK_SECRET = os.environ.get("VEXA_WEBHOOK_SECRET", "")

# How stale a delivery's X-Webhook-Timestamp may be before we refuse it. The
# signature covers the timestamp, so an attacker cannot edit it — but without an
# explicit freshness check a captured-and-replayed delivery stays valid forever.
REPLAY_WINDOW_S = int(os.environ.get("VEXA_WEBHOOK_REPLAY_WINDOW_S", "300"))

app = FastAPI(title="Vexa webhook demo")

# The webhook.v1 contract is at-least-once and REQUIRES receivers to dedupe on
# event_id (the same logical event keeps its event_id across redeliveries).
# In-memory is fine for a demo; it resets when you restart uvicorn.
#
# Only events we have FINISHED handling go in here. An event that is still in
# flight, or whose handling failed, is deliberately left out so that Vexa's
# retry gets a second chance instead of being discarded as a duplicate.
_handled_event_ids: set[str] = set()
_inflight_event_ids: set[str] = set()


def verify_signature(raw_body: bytes, signature: str | None, timestamp: str | None) -> bool:
    """Recompute sha256=hmac_sha256(secret, '<timestamp>.<raw_body>').

    Signing scheme per webhook.v1: timestamp-then-payload. Freshness of that
    timestamp is enforced separately by `timestamp_is_fresh`.
    """
    if not WEBHOOK_SECRET:
        print("[warn] VEXA_WEBHOOK_SECRET unset — skipping signature check")
        return True
    if not signature or not timestamp:
        return False

    signed = timestamp.encode() + b"." + raw_body
    expected = hmac.new(WEBHOOK_SECRET.encode(), signed, hashlib.sha256).hexdigest()
    received = signature[7:] if signature.startswith("sha256=") else signature
    ok = hmac.compare_digest(expected, received)

    if not ok:
        # The signing scheme is implemented from webhook.v1's spec, but has never
        # been confirmed against a live Vexa delivery. If the FIRST real delivery
        # lands here, dump both sides rather than guessing.
        print("[debug] signature mismatch")
        print(f"        expected sha256={expected}")
        print(f"        received {signature}")
        print(f"        timestamp={timestamp} body_len={len(raw_body)}")
        print(f"        body[:200]={raw_body[:200]!r}")
    return ok


def timestamp_is_fresh(timestamp: str | None) -> bool:
    """Reject deliveries whose signed timestamp is outside the replay window."""
    if not WEBHOOK_SECRET:
        return True  # signature checking is off entirely; nothing to bound
    if not timestamp:
        return False
    try:
        age = abs(time.time() - int(timestamp))
    except ValueError:
        print(f"[warn] non-numeric X-Webhook-Timestamp: {timestamp!r}", flush=True)
        return False
    if age > REPLAY_WINDOW_S:
        print(
            f"[warn] stale delivery: timestamp is {int(age)}s old "
            f"(window {REPLAY_WINDOW_S}s)",
            flush=True,
        )
        return False
    return True


def handle_completed(meeting: dict, event_id: str) -> None:
    """Fetch and print the transcript. Runs after the 200 has been sent.

    Marks `event_id` handled only on success, so a delivery whose transcript
    fetch failed can be retried by Vexa rather than skipped as a duplicate.
    """
    platform = meeting.get("platform")
    native_id = meeting.get("native_meeting_id")
    try:
        if not platform or not native_id:
            # Malformed beyond repair — retrying cannot help, so treat as handled.
            print(f"[error] meeting missing platform/native_meeting_id: {meeting}")
            if event_id:
                _handled_event_ids.add(event_id)
            return

        print(f"[info] fetching transcript for {platform}/{native_id} ...", flush=True)
        try:
            print_transcript(fetch_transcript(platform, native_id))
        except Exception as exc:  # demo: surface anything that goes wrong
            print(
                f"[error] transcript fetch failed: {exc!r} — "
                f"leaving event_id={event_id} unhandled so a retry can redo it",
                flush=True,
            )
            return

        if event_id:
            _handled_event_ids.add(event_id)
    finally:
        _inflight_event_ids.discard(event_id)


@app.post("/vexa/webhook")
async def vexa_webhook(
    request: Request,
    background: BackgroundTasks,
    x_webhook_signature: str | None = Header(default=None),
    x_webhook_timestamp: str | None = Header(default=None),
) -> Response:
    raw = await request.body()

    if not verify_signature(raw, x_webhook_signature, x_webhook_timestamp):
        print("[warn] rejected delivery: bad signature", flush=True)
        return Response(status_code=401)

    if not timestamp_is_fresh(x_webhook_timestamp):
        print("[warn] rejected delivery: stale or missing timestamp", flush=True)
        return Response(status_code=401)

    try:
        envelope = json.loads(raw)
    except ValueError:
        return Response(status_code=400)

    event_id = envelope.get("event_id", "")
    event_type = envelope.get("event_type", "")
    print(f"[recv] event_type={event_type} event_id={event_id}", flush=True)

    if event_id and event_id in _handled_event_ids:
        print(f"[skip] already handled event_id={event_id}", flush=True)
        return Response(status_code=200)
    if event_id and event_id in _inflight_event_ids:
        print(f"[skip] still in flight event_id={event_id}", flush=True)
        return Response(status_code=200)

    if event_type == "meeting.completed":
        meeting = (envelope.get("data") or {}).get("meeting") or {}
        if event_id:
            _inflight_event_ids.add(event_id)
        # Background so we return 200 well inside Vexa's delivery timeout
        # (VEXA_SYSTEM_WEBHOOK_TIMEOUT_S, default 10s) and never trigger a retry.
        background.add_task(handle_completed, meeting, event_id)
    elif event_type == "bot.failed":
        print(f"[warn] bot failed: {json.dumps(envelope.get('data'), indent=2)}", flush=True)
    else:
        print(f"[info] ignoring event_type={event_type}", flush=True)

    return Response(status_code=200)


@app.get("/health")
async def health() -> dict:
    return {"ok": True}
