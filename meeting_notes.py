"""Turn a Vexa transcript into meeting notes + action items via the Claude API.

The output shape is not invented here — every field and every bound below is
copied from operations-portal-backend, so a result that validates can be POSTed
to the portal unchanged:

    notes         -> PATCH /api/meetings/{id}/notes
                     body {"notes": <str>, "expected_notes_updated_at": <stamp>}
                     src/shared/schemas/meeting.py: MeetingNotesUpdate,
                     NOTES_MAX_LENGTH = 50_000

    action_items  -> POST  /api/meetings/{id}/action-items
                     body {"title", "description", "assignee_id", "due_date"}
                     src/shared/schemas/meeting_action_item.py: ActionItemCreate,
                     TITLE_MAX_LENGTH = 255, DESCRIPTION_MAX_LENGTH = 2_000

`assignee_id` is always null. It is an employees.id UUID and the transcript only
carries speaker labels, so the name Claude heard is reported separately as
`assignee_name` for a human to resolve. That is a valid item, not a degraded
one: MeetingActionItem.assignee_id is nullable precisely so an item can be
raised now and picked up later.

Two things are deliberately NOT set here because the server owns them:
`category` (always from_meeting for a meeting item) and `status` (always open).

Env:
    ANTHROPIC_API_KEY  required
    ANTHROPIC_MODEL    optional, defaults to DEFAULT_MODEL below
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# Sonnet 5 is the default rather than Opus 5: this is bounded extraction from a
# text the model is handed in full, which Sonnet does well, and a meeting is
# transcribed often enough that per-run cost and latency matter. Override with
# ANTHROPIC_MODEL=claude-opus-5 for long or messy calls.
DEFAULT_MODEL = "claude-sonnet-5"

# Mirrors of the portal's own limits. Kept as named constants (not inline
# numbers) so the link back to the schema they come from stays visible.
NOTES_MAX_LENGTH = 50_000
TITLE_MAX_LENGTH = 255
DESCRIPTION_MAX_LENGTH = 2_000

# One retry, not more. A second failure is a prompt/schema problem that another
# identical attempt will not fix, and each attempt costs a full call.
MAX_ATTEMPTS = 2

TOOL_NAME = "record_meeting_output"


def title_from_description(description: str) -> str:
    """Derive a list-line title from a body of text.

    Reimplements the portal's own helper of the same name
    (src/shared/schemas/meeting_action_item.py) rather than inventing a second
    truncation rule: the portal applies exactly this when a caller omits
    `title`, so a title derived here and one derived there are the same string.

    Cuts at TITLE_MAX_LENGTH then backs off to the last whitespace so the line
    never ends mid-word; a run that long with no space falls back to the hard
    cut, since the column is NOT NULL and an awkward title beats an empty one.
    """
    text = description.strip()
    if len(text) <= TITLE_MAX_LENGTH:
        return text
    clipped = text[:TITLE_MAX_LENGTH]
    on_word_boundary = clipped.rsplit(None, 1)[0] if " " in clipped else ""
    return on_word_boundary or clipped


# Strings a model reaches for instead of null. Normalised away before validation
# so "TBD" does not become a literal assignee named TBD.
_NULLISH = {"", "none", "null", "n/a", "na", "tbd", "unknown", "unassigned", "-"}


def _nullish(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() in _NULLISH


class ActionItemDraft(BaseModel):
    """One extracted action item, in POST /action-items shape.

    `extra="forbid"` is the point of this class: a field the model invented is
    a signal the prompt drifted, and it should fail loudly here rather than be
    silently dropped and noticed only when the portal stores something
    different from what was reviewed.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=TITLE_MAX_LENGTH)
    description: str = Field(min_length=1, max_length=DESCRIPTION_MAX_LENGTH)
    # The speaker label from the transcript, not an employee record. Null when
    # the commitment was made with nobody named.
    assignee_name: Optional[str] = None
    due_date: Optional[date] = None

    @field_validator("title", "description", mode="before")
    @classmethod
    def strip_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("assignee_name", mode="before")
    @classmethod
    def blank_to_none(cls, value: Any) -> Any:
        if _nullish(value):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("due_date", mode="before")
    @classmethod
    def normalise_due_date(cls, value: Any) -> Any:
        """Accept an ISO datetime where a date is wanted; reject prose.

        "2026-08-15T00:00:00Z" is a near miss worth salvaging. "next Friday" is
        not — the model was told to resolve relative dates itself, so leaving it
        unresolved is a real failure and should reach the retry.
        """
        if _nullish(value):
            return None
        if isinstance(value, str) and "T" in value:
            return value.split("T", 1)[0]
        return value


class MeetingNotes(BaseModel):
    """The full generated result: the notes body plus every action item."""

    model_config = ConfigDict(extra="forbid")

    notes: str = Field(min_length=1, max_length=NOTES_MAX_LENGTH)
    action_items: list[ActionItemDraft] = Field(default_factory=list)

    @field_validator("notes", mode="before")
    @classmethod
    def strip_notes(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


# Tool use rather than "reply with JSON": the schema is enforced by the API on
# the way out, so the pydantic pass below is a second line of defence against a
# well-formed-but-wrong result rather than the only one.
#
# Every property is listed in `required`, with null allowed where the value is
# genuinely optional. Optional-and-absent and present-and-null are the same
# thing to us, and a model asked for all fields omits far fewer of them.
NOTES_TOOL: dict[str, Any] = {
    "name": TOOL_NAME,
    "description": (
        "Record the notes and action items extracted from a meeting transcript. "
        "Call this exactly once, with everything you extracted."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "notes": {
                "type": "string",
                "maxLength": NOTES_MAX_LENGTH,
                "description": (
                    "The meeting write-up in Markdown. Use '## ' headings. Cover what "
                    "was discussed, what was decided, and anything left open. Written "
                    "for somebody who missed the call."
                ),
            },
            "action_items": {
                "type": "array",
                "description": (
                    "Concrete follow-ups somebody committed to. Empty array if the "
                    "meeting produced none — that is a normal outcome."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "maxLength": TITLE_MAX_LENGTH,
                            "description": (
                                "One short imperative line, e.g. 'Send the revised "
                                "timeline to the client'. No trailing period."
                            ),
                        },
                        "description": {
                            "type": "string",
                            "maxLength": DESCRIPTION_MAX_LENGTH,
                            "description": (
                                "One to three sentences of context: what was asked "
                                "for, by whom, and why."
                            ),
                        },
                        "assignee_name": {
                            "type": ["string", "null"],
                            "description": (
                                "The speaker name responsible, copied EXACTLY as it "
                                "appears in the transcript. Null if no one was named."
                            ),
                        },
                        "due_date": {
                            "type": ["string", "null"],
                            "description": (
                                "Deadline as YYYY-MM-DD, already resolved against the "
                                "meeting date given in the prompt. Null if none was "
                                "stated. Never write a relative phrase here."
                            ),
                        },
                    },
                    "required": ["title", "description", "assignee_name", "due_date"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["notes", "action_items"],
        "additionalProperties": False,
    },
}


SYSTEM_PROMPT = """\
You write up meetings from automatic speech-to-text transcripts.

The transcript is machine-generated from a live call. Expect misheard words,
missing punctuation, dropped sentences, and speaker labels that are sometimes
wrong. Whole stretches of the conversation may simply be absent.

Rules:

1. Report only what is in the transcript. Never add a decision, a number, a
   date, a name or a commitment that was not said. This matters more than
   producing a full-looking write-up.
2. Where the transcript is garbled or clearly cut off, say so in the notes
   (e.g. "the transcript breaks off here") instead of guessing at the meaning.
3. An action item requires somebody actually committing to something, or being
   asked to do it. An idea nobody took on is not an action item. If the meeting
   produced none, return an empty array — do not manufacture filler.
4. Copy speaker names exactly as they appear. Do not correct or expand them.
5. Resolve every relative deadline ("by Friday", "end of next week") against the
   meeting date you are given, and emit YYYY-MM-DD. If a deadline is too vague
   to resolve to a specific day, use null rather than guessing.
6. Write in English regardless of the language spoken.

Record your result by calling the record_meeting_output tool."""


def _reference_date(payload: dict) -> date:
    """The day the meeting happened — what relative deadlines resolve against.

    Vexa's start_time is ISO-8601 and may end in 'Z', which datetime.fromisoformat
    only accepts from Python 3.11. Falls back to today when the field is absent
    or unparseable; being a day off on "by Friday" beats refusing to run.
    """
    raw = payload.get("start_time")
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        except ValueError:
            pass
    return datetime.now(timezone.utc).date()


def build_prompt(transcript_text: str, meeting_date: date) -> str:
    return (
        f"Meeting date: {meeting_date.isoformat()} "
        f"(resolve every relative deadline against this date)\n\n"
        f"Transcript:\n<transcript>\n{transcript_text}\n</transcript>"
    )


def _format_errors(exc: ValidationError) -> str:
    """Render pydantic errors as a short list the model can act on."""
    lines = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "(root)"
        lines.append(f"- {location}: {err['msg']}")
    return "\n".join(lines)


def _tool_input(message: Any) -> tuple[str, dict]:
    """Pull the tool call out of the response. Raises if the model didn't make one."""
    for block in message.content:
        if getattr(block, "type", None) == "tool_use" and block.name == TOOL_NAME:
            return block.id, dict(block.input)
    raise RuntimeError(
        f"Claude returned no {TOOL_NAME} tool call "
        f"(stop_reason={getattr(message, 'stop_reason', '?')})"
    )


def generate(
    transcript_text: str,
    *,
    meeting_date: date,
    api_key: str | None = None,
    model: str | None = None,
) -> MeetingNotes:
    """Generate notes + action items. Raises on an unusable result.

    Validation failures are fed back to the model as a tool_result error, which
    is the shape it already understands, and retried once. Anything still
    invalid after that is raised rather than returned half-checked.
    """
    from anthropic import Anthropic  # imported here so --no-notes runs without it

    key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set.\n"
            "Add it to ./.env (see .env.example):\n"
            "  ANTHROPIC_API_KEY=sk-ant-..."
        )

    client = Anthropic(api_key=key)
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": build_prompt(transcript_text, meeting_date)}
    ]
    last_error: ValidationError | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        message = client.messages.create(
            model=model or os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL,
            max_tokens=8192,
            system=SYSTEM_PROMPT,
            tools=[NOTES_TOOL],
            # Force the call: without this the model may answer in prose, and a
            # prose answer is exactly the unparseable case this module exists
            # to rule out.
            tool_choice={"type": "tool", "name": TOOL_NAME},
            messages=messages,
        )
        tool_use_id, raw = _tool_input(message)

        try:
            return MeetingNotes.model_validate(raw)
        except ValidationError as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS:
                break
            print(
                f"[warn] attempt {attempt}: result failed validation, retrying\n"
                f"{_format_errors(exc)}",
                flush=True,
            )
            messages.append({"role": "assistant", "content": message.content})
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "is_error": True,
                            "content": (
                                "Rejected. Fix these and call the tool again:\n"
                                f"{_format_errors(exc)}"
                            ),
                        }
                    ],
                }
            )

    raise RuntimeError(
        f"Claude's output still failed validation after {MAX_ATTEMPTS} attempts:\n"
        f"{_format_errors(last_error)}" if last_error else "validation failed"
    )


def to_portal_payload(notes: MeetingNotes, payload: dict, model: str) -> dict:
    """Serialize to the JSON that gets written to disk.

    `action_items[*]` is the literal POST body for
    POST /api/meetings/{id}/action-items, plus `assignee_name` alongside it.
    The portal's ActionItemCreate ignores fields it does not declare, so the
    body can be sent as-is; the name is there for whoever resolves it to a real
    employee id first.
    """
    return {
        "meeting": {
            "platform": payload.get("platform"),
            "native_meeting_id": payload.get("native_meeting_id"),
            "start_time": payload.get("start_time"),
            "segments": len(payload.get("segments") or []),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "model": model,
        },
        # PATCH /api/meetings/{id}/notes wants expected_notes_updated_at too —
        # it is the optimistic-concurrency token and must be the stamp actually
        # read back from the portal, so it cannot be filled in from here.
        "notes": notes.notes,
        "action_items": [
            {
                "title": item.title,
                "description": item.description,
                "assignee_id": None,
                "assignee_name": item.assignee_name,
                "due_date": item.due_date.isoformat() if item.due_date else None,
            }
            for item in notes.action_items
        ],
    }


def print_notes(notes: MeetingNotes) -> None:
    print("\n" + "=" * 60)
    print("MEETING NOTES")
    print("=" * 60)
    print(notes.notes)

    print("\n" + "=" * 60)
    print(f"ACTION ITEMS  ({len(notes.action_items)})")
    print("=" * 60)
    if not notes.action_items:
        print("(none — nobody committed to a follow-up)")
    for index, item in enumerate(notes.action_items, start=1):
        print(f"\n{index}. {item.title}")
        print(f"   {item.description}")
        meta = [
            f"assignee: {item.assignee_name or '(unassigned)'}",
            f"due: {item.due_date.isoformat() if item.due_date else '(none)'}",
        ]
        print(f"   {'   '.join(meta)}")
    print("=" * 60 + "\n", flush=True)


def save_notes(notes: MeetingNotes, payload: dict, path: str, model: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            to_portal_payload(notes, payload, model),
            handle,
            indent=2,
            ensure_ascii=False,
        )
        handle.write("\n")
    print(f"[saved] {path}", flush=True)
