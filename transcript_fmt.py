"""Fetch a transcript from Vexa and format it as readable 'Speaker: text' lines.

Response shape is pinned by Vexa's contract golden
(core/gateway/contracts/api.v1/golden/TranscriptionResponse.example.json):

    {
      "id": 42, "platform": "google_meet", "native_meeting_id": "abc-defg-hij",
      "status": "active", "start_time": ..., "end_time": ...,
      "segments": [
        {"start": 1.0, "end": 2.5, "text": "This is Anna.",
         "language": "en", "speaker": "spk-Anna", "completed": true}
      ]
    }
"""
from __future__ import annotations

import os

import httpx

def api_url() -> str:
    return os.environ.get("VEXA_API_URL", "http://localhost:18056").rstrip("/")


def api_key() -> str:
    return os.environ.get("VEXA_API_KEY", "")


def fetch_transcript(platform: str, native_meeting_id: str, timeout: float = 30.0) -> dict:
    """GET /transcripts/{platform}/{native_meeting_id}. Raises on HTTP error.

    Reads the env at CALL time, not import time. Import-time reads meant that
    whether a value was seen depended on whether load_dotenv() happened to run
    before this module was imported — which made .env support order-dependent
    and, when it lost the race, produced a silent 401 instead of an error.
    """
    resp = httpx.get(
        f"{api_url()}/transcripts/{platform}/{native_meeting_id}",
        headers={"X-API-Key": api_key()},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def _clean_speaker(raw: str | None) -> str:
    """'spk-Anna' -> 'Anna'. Unattributed segments become 'Unknown'."""
    if not raw:
        return "Unknown"
    return raw[4:] if raw.startswith("spk-") else raw


def format_transcript(payload: dict) -> str:
    """Render segments as 'Speaker: text', merging consecutive lines per speaker."""
    segments = payload.get("segments") or []
    if not segments:
        return "(no segments — the bot recorded nothing, or STT is not configured)"

    lines: list[str] = []
    current_speaker: str | None = None
    buffer: list[str] = []

    for seg in segments:
        speaker = _clean_speaker(seg.get("speaker"))
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if speaker != current_speaker:
            if buffer:
                lines.append(f"{current_speaker}: {' '.join(buffer)}")
            current_speaker = speaker
            buffer = [text]
        else:
            buffer.append(text)

    if buffer:
        lines.append(f"{current_speaker}: {' '.join(buffer)}")

    return "\n".join(lines) if lines else "(segments present but all empty)"


def print_transcript(payload: dict) -> None:
    meeting_id = payload.get("native_meeting_id", "?")
    status = payload.get("status", "?")
    count = len(payload.get("segments") or [])
    print("\n" + "=" * 60)
    print(f"TRANSCRIPT  {payload.get('platform', '?')}/{meeting_id}")
    print(f"status={status}  segments={count}")
    print("=" * 60)
    print(format_transcript(payload))
    print("=" * 60 + "\n", flush=True)
