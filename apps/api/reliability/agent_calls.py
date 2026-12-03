"""Are an engine agent's calls all kept on our side, so that deleting it loses nothing?

On an engine whose delete takes the agent's calls with it
(`EngineCapabilities.agent_delete_removes_calls`), a call is ours only once it is metered and
its recording is in our storage. `calls.status` does not say so: it reads `completed` at the
hang-up, minutes before the engine's record is final and the post-call job has read it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from calevate_shared.engine import VoiceEngine
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.deletion import RECORDING_FLOOR_DAYS
from apps.api.db.session import tenant_session
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON

#: Calls on one engine agent that may not be ours yet, oldest first.
#:
#: * An inbound call names no engine agent (`calls.engine_agent_ref` is NULL), so it counts when
#:   it ran on this engine for the same agent of ours.
#: * `platform_min` is the minute every metered call has; `forwarding_test_min` is the one row of
#:   our own forwarding check (`meter_test_arrival`).
#: * A missing recording is asked about only inside the retention floor: after it a sweep may
#:   have removed our copy, which looks the same.
_MAYBE_OWED_SQL: Final = text(
    "WITH mine AS (SELECT c.*, "
    "COALESCE(c.ended_at, c.created_at + make_interval(secs => COALESCE(c.duration_s, 0))) "
    "AS over_at, "
    "EXISTS (SELECT 1 FROM usage_events u WHERE u.tenant_id = c.tenant_id AND u.call_id = c.id "
    "AND u.unit_type IN ('platform_min', 'forwarding_test_min')) AS metered "
    "FROM calls c WHERE c.tenant_id = :tid AND (c.engine_agent_ref = :ref "
    "OR (c.engine_agent_ref IS NULL AND c.agent_id = :aid "
    "AND starts_with(c.engine_call_id, :engine || ':')))) "
    "SELECT id, engine_call_id, over_at, "
    "status IN ('queued', 'ringing', 'in_progress') OR NOT metered, "
    "recording_url IS NULL, transfer_recording_url IS NULL FROM mine "
    "WHERE (status IN ('queued', 'ringing', 'in_progress') "
    "AND created_at > now() - make_interval(secs => :horizon)) "
    "OR (status IN ('completed', 'voicemail') AND (NOT metered "
    "OR (over_at > now() - make_interval(days => :floor) AND erased_subject_ref IS NULL "
    "AND engine_content_deleted_at IS NULL AND (recording_url IS NULL "
    "OR (transfer_recording_url IS NULL AND EXISTS (SELECT 1 FROM handoff_attempts h "
    "WHERE h.tenant_id = mine.tenant_id AND h.source_call_id = mine.id)))))) "
    "ORDER BY over_at"
)


@dataclass(frozen=True, slots=True)
class CallNotKept:
    call_id: UUID
    #: When the call ended, or was placed if it has not.
    since: datetime


async def call_not_kept(
    engine: VoiceEngine, *, tenant_id: UUID, agent_id: UUID, engine_agent_ref: str
) -> CallNotKept | None:
    """The oldest call on this engine agent that is still running, not metered, or has a
    recording at the engine and no copy here; None when every one is ours.

    Whether a call without a copy was recorded at all is the engine's to say, so it is asked;
    an engine that does not answer raises, and the caller keeps the agent."""
    async with tenant_session(tenant_id) as session:
        rows = await _maybe_owed(
            session, engine, tenant_id=tenant_id, agent_id=agent_id, ref=engine_agent_ref
        )
    return await _first_owed(engine, rows, ref=engine_agent_ref)


async def call_not_kept_in(
    session: AsyncSession,
    engine: VoiceEngine,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    engine_agent_ref: str,
) -> CallNotKept | None:
    """`call_not_kept`, read in the caller's own tenant session: for one that already holds a
    second connection and must not take a third."""
    rows = await _maybe_owed(
        session, engine, tenant_id=tenant_id, agent_id=agent_id, ref=engine_agent_ref
    )
    return await _first_owed(engine, rows, ref=engine_agent_ref)


async def _maybe_owed(
    session: AsyncSession, engine: VoiceEngine, *, tenant_id: UUID, agent_id: UUID, ref: str
) -> Sequence[Row[Any]]:
    return (
        await session.execute(
            _MAYBE_OWED_SQL,
            {
                "tid": tenant_id,
                "aid": agent_id,
                "ref": ref,
                "engine": engine.name,
                "horizon": ENGINE_LINE_HORIZON.total_seconds(),
                "floor": RECORDING_FLOOR_DAYS,
            },
        )
    ).all()


async def _first_owed(
    engine: VoiceEngine, rows: Sequence[Row[Any]], *, ref: str
) -> CallNotKept | None:
    for call_id, engine_call_id, over_at, unsettled, no_copy, no_transfer_copy in rows:
        owed = CallNotKept(call_id=UUID(str(call_id)), since=over_at)
        if unsettled:
            return owed
        told = await engine.get_execution(str(engine_call_id))
        if told.engine_agent_ref not in (None, ref):
            continue
        handed = told.handoff.recording_url if told.handoff is not None else None
        if (no_copy and told.recording_url) or (no_transfer_copy and handed):
            return owed
    return None


__all__ = ["CallNotKept", "call_not_kept", "call_not_kept_in"]
