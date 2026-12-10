"""The caller lookup: an engine asks our API who is ringing before its agent answers (D-716).

Callers and their history live in OUR database, so the address is always ours: caller data
never goes to a third-party URL (founder decision, 10 Oct 2026). Bolna's address and token
are part of the agent's own document, written by every publish
(`engine/bolna.BolnaEngine._agent_body`), and the token is derived from the intake key rather
than stored, so there is nothing to register or rotate here. Our own loop asks in-process
(`worker/engine_lookups.lookup_answer`).

Without the lookup a call still goes ahead, only without the caller's name.
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from calevate_shared.config import SELECTABLE_ENGINES
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

BOLNA: Final = "bolna"
#: Engines whose agents are told who is calling before they answer.
LOOKUP_ENGINES: Final = frozenset(SELECTABLE_ENGINES) - {"fake"}

#: Under `/v1/worker/` for `engine_actions.ACTIONS_PATH`'s reason: a caller is waiting.
LOOKUPS_PATH: Final = "/v1/worker/engine-lookups"
AGENT_QUERY_PARAM: Final = "agent"


async def lookup_route(
    session: AsyncSession, *, engine: str, engine_agent_ref: str
) -> tuple[UUID, UUID] | None:
    """`(tenant, agent)` of an engine agent. A retired route still answers: the call is already
    ringing on it."""
    row = (
        await session.execute(
            text(
                "SELECT tenant_id, agent_id FROM engine_agent_routes "
                "WHERE engine = :engine AND engine_agent_ref = :ref"
            ),
            {"engine": engine, "ref": engine_agent_ref},
        )
    ).first()
    return (UUID(str(row[0])), UUID(str(row[1]))) if row is not None else None


__all__ = [
    "AGENT_QUERY_PARAM",
    "BOLNA",
    "LOOKUPS_PATH",
    "LOOKUP_ENGINES",
    "lookup_route",
]
