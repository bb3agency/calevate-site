"""Whether an open problem can still happen (D-1135).

The healer works on what calls showed. A call of a retired engine (`engine_scope.
is_retired_handle`), an agent that is archived or deleted and a client that is closed can show
nothing again, so a problem known only from them is closed with its reason rather than checked
for ever or handed to a person.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine_scope import UNNAMED_HANDLE_PATTERN, UNNAMED_HANDLES

from apps.api.core.settings import get_settings
from apps.api.healer.incidents import ClosedReason, Incident

#: How far before a line or health problem opened its calls are read: more than the windows
#: the scorer opens one from (`health.SUSTAINED_WINDOWS`, the ring-back window).
EVIDENCE_BEFORE: Final = timedelta(hours=2)

#: True for a call (`c`) of an engine we can still reach.
LIVE_CALL_SQL: Final = "NOT (CAST(:retirable AS boolean) AND c.engine_call_id ~ :unnamed)"


def live_call_params() -> dict[str, object]:
    """`LIVE_CALL_SQL`'s binds. Where the test double runs, an unnamed handle is its own."""
    return {
        "retirable": get_settings().engine not in UNNAMED_HANDLES,
        "unnamed": UNNAMED_HANDLE_PATTERN,
    }


async def gone(session: AsyncSession, incident: Incident) -> ClosedReason | None:
    """Why the agent or client an incident is about can have no more calls, or None. Runs in
    the client's own session."""
    closed = (
        await session.execute(
            text(
                "SELECT deleted_at IS NOT NULL OR status = 'churned' FROM organizations "
                "WHERE id = :t"
            ),
            {"t": incident.tenant_id},
        )
    ).scalar_one_or_none()
    if closed is None or closed:
        return "client_closed"
    if incident.scope != "agent":
        return None
    live = (
        await session.execute(
            text(
                "SELECT 1 FROM agents WHERE id = :a AND deleted_at IS NULL AND status <> 'archived'"
            ),
            {"a": incident.agent_id},
        )
    ).first()
    return None if live is not None else "agent_gone"


async def only_retired_calls(session: AsyncSession, incident: Incident) -> bool:
    """Whether every real call behind an agent's line or health problem, and every one since,
    ran on a retired engine. False when there is no call to judge by."""
    row = (
        await session.execute(
            text(
                f"SELECT count(*), count(*) FILTER (WHERE {LIVE_CALL_SQL}) FROM calls c "
                "WHERE c.agent_id = :a AND c.created_at >= :since AND NOT c.trial_call"
            ),
            {
                **live_call_params(),
                "a": incident.agent_id,
                "since": incident.opened_at - EVIDENCE_BEFORE,
            },
        )
    ).one()
    return int(row[0]) > 0 and int(row[1]) == 0


async def mistake_calls(
    session: AsyncSession, *, agent_id: UUID, kind: str, days: int
) -> tuple[int, int]:
    """(calls of this agent that showed `kind` in the last `days`, those of them on an engine
    we can still reach)."""
    row = (
        await session.execute(
            text(
                f"SELECT count(*), count(*) FILTER (WHERE {LIVE_CALL_SQL}) FROM call_mistakes m "
                "JOIN calls c ON c.id = m.call_id WHERE m.agent_id = :a AND m.kind = :k "
                "AND m.call_started_at > now() - make_interval(days => :d)"
            ),
            {**live_call_params(), "a": agent_id, "k": kind, "d": days},
        )
    ).one()
    return int(row[0]), int(row[1])


__all__ = [
    "EVIDENCE_BEFORE",
    "LIVE_CALL_SQL",
    "gone",
    "live_call_params",
    "mistake_calls",
    "only_retired_calls",
]
