"""The call a call-back was booked on, kept true when that call-back changes.

The after-call reading writes the booking into the call: `outcome_tag = call_back_booked` and
a next step "Call back booked for Fri 4 Dec, 1:33 pm". Both are stored words, so a call-back
called off, refused at its time or moved afterwards would leave the call promising it. Every
door that cancels, refuses or moves one calls `restate`, in its own transaction.

Nobody is owed a call once the booking was called off or the dial gate refused it at its time:
a person in the account did it, or the number may not be called any more. So such a call
becomes `answered`, or `transferred` when a person had taken it, and not `needs_you`, unless
the reading left the business another step.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.integrations import service as integrations

#: How a next step that is the booking itself begins (`workers/reading_truth.callback_words`).
BOOKED_WORDS: Final = "Call back booked"

#: Those words with the time after them, as `slot_words` writes it.
_BOOKED_PATTERN: Final = (
    f"^{BOOKED_WORDS}( for [A-Z][a-z]{{2}} [0-9]{{1,2}} [A-Z][a-z]{{2}}, "
    "[0-9]{1,2}:[0-9]{2} [ap]m)?"
)

_CALLS_OF: Final = (
    "SELECT DISTINCT k.id FROM scheduled_callbacks s JOIN calls k "
    "ON (k.id = s.source_call_id OR k.engine_call_id = s.source_execution_id) "
    "WHERE s.id = ANY(:ids)"
)

#: Locked in id order before the facts are read, so a change and the after-call reading
#: (`pipeline._record_outcome` takes the same lock) settle one after the other and the later
#: one sees what the earlier one stored.
_LOCK: Final = "SELECT id FROM calls WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"

#: `to_char` writes the time as `reading_truth.slot_words` does: "Fri 4 Dec, 1:33 pm".
_RESTATE: Final = (
    "WITH now_booked AS ("
    "  SELECT c.id, (SELECT min(s.requested_at) FROM scheduled_callbacks s "
    "    WHERE (s.source_call_id = c.id OR s.source_execution_id = c.engine_call_id) "
    "      AND s.status NOT IN ('cancelled', 'refused')) AS at, "
    "    COALESCE(c.next_step ~ :pattern, false) AS says_booked, "
    "    EXISTS (SELECT 1 FROM handoff_attempts h WHERE h.source_call_id = c.id "
    "      AND h.outcome = 'connected') AS handed_over "
    "  FROM calls c WHERE c.id = ANY(:ids)"
    ") "
    "UPDATE calls c SET "
    "  next_step = CASE WHEN NOT b.says_booked THEN c.next_step WHEN b.at IS NULL THEN NULL "
    "    ELSE regexp_replace(c.next_step, :pattern, :words || ' for ' || "
    "      to_char(b.at AT TIME ZONE 'Asia/Kolkata', 'Dy FMDD Mon, FMHH12:MI am')) END, "
    "  next_step_by = CASE WHEN b.says_booked AND b.at IS NULL THEN 'nobody' "
    "    ELSE c.next_step_by END, "
    "  outcome_tag = CASE WHEN b.at IS NOT NULL "
    "      OR c.outcome_tag IS DISTINCT FROM 'call_back_booked' THEN c.outcome_tag "
    "    WHEN b.handed_over THEN 'transferred' "
    "    WHEN NOT b.says_booked AND COALESCE(btrim(c.next_step), '') <> '' "
    "      AND COALESCE(c.next_step_by, 'business') = 'business' THEN 'needs_you' "
    "    ELSE 'answered' END, "
    "  updated_at = now() "
    "FROM now_booked b WHERE b.id = c.id "
    "  AND (b.says_booked OR (b.at IS NULL AND c.outcome_tag = 'call_back_booked'))"
)


async def restate_calls(session: AsyncSession, call_ids: Sequence[UUID]) -> None:
    """Make each call's outcome and next step say what is booked on it now."""
    if not call_ids:
        return
    ids = {"ids": list(call_ids)}
    await session.execute(text(_LOCK), ids)
    await session.execute(
        text(_RESTATE), {**ids, "pattern": _BOOKED_PATTERN, "words": BOOKED_WORDS}
    )


async def restate(session: AsyncSession, callback_ids: Sequence[UUID]) -> None:
    """`restate_calls` for the calls these call-backs were booked on. Call it after the
    call-back row has changed, in the same transaction."""
    if not callback_ids:
        return
    calls = (await session.execute(text(_CALLS_OF), {"ids": list(callback_ids)})).scalars().all()
    await restate_calls(session, calls)
    if calls:
        # A system told "call back booked" hears that it no longer is.
        await integrations.enqueue_outcome_updates(session, calls)


__all__ = ["BOOKED_WORDS", "restate", "restate_calls"]
