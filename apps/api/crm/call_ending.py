"""How one call of our own loop ended, and what has been said so far on one that is still on
(D-1144). Both are for an operator viewing the account, never for the client."""

from __future__ import annotations

from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.events import CallEnding

from apps.api.core.errors import ProblemError
from apps.api.crm.schemas import CallEndingOut, CallWordsSoFarOut, SaidSoFarOut
from apps.api.engine import voice_records as records

#: `before_our_loop_s`: what the phone company counted that our loop did not, on a call nobody
#: else took part in. A transferred call is settled at the phone company's own length.
_ENDING_SQL: Final = (
    "SELECT c.ending, v.id IS NOT NULL, v.cause, v.opened_at IS NOT NULL, v.recorded, "
    "v.reported_at IS NOT NULL, v.settled_at IS NOT NULL, "
    "CASE WHEN v.opened_at IS NOT NULL AND v.handed_over_at IS NULL AND v.reported_at IS NOT NULL "
    "THEN greatest(v.carrier_s - v.duration_s, 0) END, c.recording_url IS NOT NULL "
    "FROM calls c LEFT JOIN voice_calls v ON v.id = c.id WHERE c.id = :id"
)


async def read_ending(session: AsyncSession, call_id: UUID) -> CallEndingOut | None:
    """None for another engine's call, one still on, and one from before this was kept."""
    row = (await session.execute(text(_ENDING_SQL), {"id": call_id})).first()
    if row is None:
        return None
    kept, held, cause, opened, put_away, reported, settled, before_s, linked = row
    if not isinstance(kept, dict) and not (held and settled):
        return None
    told = (
        CallEnding.model_validate(kept)
        if isinstance(kept, dict)
        else CallEnding(how=str(cause or ""), reported=bool(reported))
    )
    recording: Literal["kept", "on_its_way", "none"] = (
        "kept" if linked else "on_its_way" if put_away else "none"
    )
    return CallEndingOut(
        how=told.how,
        reported=told.reported,
        reached_our_loop=bool(opened) if held else None,
        failed_part=told.failed_part,
        failure_category=told.failure_category or None,
        broke=told.broke or None,
        agent_spoke=told.agent_spoke,
        stood_in=told.stood_in,
        before_our_loop_s=before_s,
        recording=recording,
        not_charged=told.unserved,
    )


async def words_so_far(session: AsyncSession, call_id: UUID) -> CallWordsSoFarOut:
    """What our loop last said of a call it still has, redacted like any transcript. Empty until it
    has said something; not live for a call that is over or that another engine runs."""
    from apps.workers.redaction import redact

    found = await session.scalar(text("SELECT 1 FROM calls WHERE id = :id"), {"id": call_id})
    if found is None:
        raise ProblemError.not_found("Call")
    row = await records.load_call(session, call_id)
    if row is None or row.over or row.reported_at is not None or row.carrier_over_at is not None:
        return CallWordsSoFarOut(live=False, turns=[])
    report = row.report()
    return CallWordsSoFarOut(
        live=True,
        turns=[
            SaidSoFarOut(
                speaker=turn.speaker, text_redacted=redact(turn.text).text, start_ms=turn.start_ms
            )
            for turn in (report.turns if report is not None else [])
        ],
    )


__all__ = ["read_ending", "words_so_far"]
