"""Who takes a handed-over call, pushed to the platform when a shift begins or ends.

Our own loop asks who is on duty on every call (`worker/voice_service._taker`). Bolna holds one
number in the agent it saved, so a shift that ends at six goes on ringing the person who left
until somebody saves the agent again. Every few minutes the agents whose person on duty changed
by the clock are saved with the new one, or with nobody. The half-hourly drift sweep does the
same for a change missed here (`agents/engine_settings.SHIFT_SETTLES_WITHIN`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text

from apps.api.agents.engine_settings import ReconcilesAgentSettings
from apps.api.agents.handoff import roster, shift_changed
from apps.api.agents.reconciliation import DriftCandidate
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine, sweeps_every_engine
from apps.workers.engine_reconciliation import reconcile_settings
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

PUSH_EVERY_MINUTES: Final = 5
PUSH_MINUTES: Final = frozenset(range(0, 60, PUSH_EVERY_MINUTES))
#: How far back a change is still looked for: three runs, so one that failed is tried again.
_LOOK_BACK: Final = timedelta(minutes=3 * PUSH_EVERY_MINUTES)
#: Inside the five minutes to the next run.
_BUDGET: Final = timedelta(minutes=3)

_ACCOUNTS: Final = text(
    "SELECT DISTINCT tenant_id FROM engine_agent_routes WHERE active AND engine = :engine"
)
_AGENTS: Final = text(
    "SELECT a.id, bp.hours FROM agents a "
    "LEFT JOIN business_profiles bp ON bp.tenant_id = a.tenant_id "
    "WHERE a.handoff_enabled AND a.deleted_at IS NULL"
)
_HELD: Final = text(
    "SELECT tenant_id, agent_id, engine_agent_ref, drift_checked_at FROM engine_agent_routes "
    "WHERE active AND engine = :engine AND agent_id = :aid ORDER BY engine_agent_ref"
)


async def _changed_now(tenant_id: UUID, *, engine: str, at: datetime) -> list[DriftCandidate]:
    """Every engine agent of this account whose person on duty has just changed."""
    async with tenant_session(tenant_id) as session:
        found: list[DriftCandidate] = []
        for agent_id, hours in (await session.execute(_AGENTS)).all():
            if shift_changed(
                await roster(session, agent_id=agent_id),
                enabled=True,
                agent_hours=hours,
                at=at,
                within=_LOOK_BACK,
            ):
                rows = await session.execute(_HELD, {"engine": engine, "aid": agent_id})
                found += [DriftCandidate(*row) for row in rows.all()]
        return found


@sweeps_every_engine
async def push_handover_shifts(ctx: dict[str, Any]) -> str:
    """Save every agent whose shift has just changed. Safe to repeat: an agent that already holds
    the person on duty is read and left."""
    engine = get_engine()
    if not isinstance(engine, ReconcilesAgentSettings):
        return "skipped: this platform asks who is on duty on each call"
    at = datetime.now(UTC)
    async with untenanted_session() as session:
        accounts = list((await session.scalars(_ACCOUNTS, {"engine": engine.name})).all())
    pushed = failed = 0
    budget = WalkBudget(_BUDGET)
    async for tenant_id in resumed_walk("handover_shifts", accounts, budget):
        try:
            for held in await _changed_now(tenant_id, engine=engine.name, at=at):
                pushed += await reconcile_settings(engine.name, held)
        except Exception as exc:
            # One account's fault must not leave the others on yesterday's shift. The next run
            # asks again, and the drift sweep after it.
            failed += 1
            log.warning(
                "handover_shift_not_pushed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
    return f"pushed={pushed} failed={failed}"


__all__ = ["PUSH_EVERY_MINUTES", "PUSH_MINUTES", "push_handover_shifts"]
