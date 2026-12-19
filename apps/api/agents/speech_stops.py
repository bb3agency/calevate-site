"""What our own call loop stopped before a caller heard it, kept per call and counted.

The loop's report says how often each kind of mistake was stopped (`whyb_shared.speech_stops`).
`calls.speech_stops` holds it: kinds, ways and counts, never words (hard rule 6). The counts sit
beside `call_mistakes`, which holds what did reach the caller."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.speech_stops import SpeechStop


async def keep_speech_stops(
    session: AsyncSession, *, call_id: UUID, stops: Sequence[SpeechStop]
) -> None:
    """Replace the call's counts, so a call read again is never counted twice. Nothing to keep
    leaves the column as it is: a call read before its report came has none yet."""
    if not stops:
        return
    await session.execute(
        text("UPDATE calls SET speech_stops = CAST(:stops AS jsonb) WHERE id = :id"),
        {"id": call_id, "stops": json.dumps([stop.model_dump() for stop in stops])},
    )


async def speech_stops_by_kind(session: AsyncSession, since: datetime) -> dict[str, int]:
    """How often each kind was dropped or retried on every client's calls since `since`. A kind
    the model was only reminded of is left out: whether the reminder held is what
    `call_mistakes` shows. Called from an `admin_session()`, as `call_mistake_scan` is: the scan
    enters each client under its own tenant id, and only an admin session can list the clients."""
    rows = await session.execute(
        text(
            "SELECT kind, sum(stopped)::bigint FROM speech_stop_scan(:since) "
            "WHERE action IN ('dropped', 'retried') GROUP BY kind"
        ),
        {"since": since},
    )
    return {str(kind): int(stopped) for kind, stopped in rows.all()}


__all__ = ["keep_speech_stops", "speech_stops_by_kind"]
