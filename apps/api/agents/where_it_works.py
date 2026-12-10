"""Which engine an agent, a line or a campaign works on now (D-1097).

An operator selects one engine, and while agents are being moved, or one is being tried, some
work on another. Whatever is written for an agent, refused of it or shown about it is asked of
the engine it works on: that one's limits, the settings it follows, what it can do.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Final
from uuid import UUID

from calevate_shared.config import EngineName
from calevate_shared.engine_scope import engine_of_handle
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.settings import get_settings
from apps.api.engine import in_reach, on_engine

#: The engine agent an agent (alias `a`) works through: its own, else a live line's, else a
#: campaign's, one under way first.
AGENT_REF_COLUMN: Final = (
    "COALESCE(a.engine_agent_ref, (SELECT l.engine_agent_ref FROM inbound_lines l "
    "WHERE l.agent_id = a.id AND l.archived_at IS NULL AND l.published_at IS NOT NULL "
    "AND l.engine_agent_ref IS NOT NULL ORDER BY l.created_at, l.id LIMIT 1), "
    "(SELECT c.engine_agent_ref FROM campaigns c WHERE c.agent_id = a.id "
    "AND c.archived_at IS NULL AND c.engine_agent_ref IS NOT NULL "
    "ORDER BY c.status IN ('running', 'paused') DESC, c.created_at DESC, c.id LIMIT 1))"
)
_AGENT_REF_SQL: Final = text(f"SELECT {AGENT_REF_COLUMN} FROM agents a WHERE a.id = :aid")

_LINE_ENGINE_SQL: Final = text(
    "SELECT agent_id, CASE WHEN published_at IS NOT NULL THEN engine_agent_ref END "
    "FROM inbound_lines WHERE id = :id"
)
_CAMPAIGN_ENGINE_SQL: Final = text(
    "SELECT agent_id, CASE WHEN status IN ('running', 'paused') THEN engine_agent_ref END "
    "FROM campaigns WHERE id = :id"
)
#: Everything of the session's account that answers or calls.
_ACCOUNT_REFS_SQL: Final = text(
    "SELECT engine_agent_ref FROM agents WHERE engine_agent_ref IS NOT NULL "
    "AND deleted_at IS NULL AND status IN ('live', 'paused') "
    "UNION SELECT engine_agent_ref FROM inbound_lines WHERE engine_agent_ref IS NOT NULL "
    "AND archived_at IS NULL AND published_at IS NOT NULL "
    "UNION SELECT engine_agent_ref FROM campaigns WHERE engine_agent_ref IS NOT NULL "
    "AND archived_at IS NULL AND status IN ('running', 'paused')"
)


def engine_in_reach(ref: object) -> EngineName | None:
    """The engine that issued `ref`, or None for no handle, a retired one
    (`engine_scope.is_retired_handle`) and one of an engine we can ask nothing of any more."""
    if not ref:
        return None
    issuer = engine_of_handle(str(ref), selected=get_settings().engine)
    return issuer if issuer is not None and in_reach(issuer) else None


def engine_of_ref(ref: object) -> EngineName:
    """The engine an agent holding `ref` works on: the selected one where it holds none, or one
    of an engine we can no longer reach."""
    return engine_in_reach(ref) or get_settings().engine


async def engine_of_agent(session: AsyncSession, *, agent_id: UUID) -> EngineName:
    """The engine this agent is on now: the issuer of the engine agent it, or else one of its
    lines or campaigns, holds. The selected engine for one that holds none yet, or whose engine
    we can no longer reach.

    An agent stays where it is whoever publishes it, so one being tried on another engine, or
    not moved yet, is moved only by the switch or the trial (`acting.moving_to`, D-1097)."""
    ref = (await session.execute(_AGENT_REF_SQL, {"aid": agent_id})).scalar_one_or_none()
    return engine_of_ref(ref)


async def engine_of_holder(
    session: AsyncSession,
    *,
    agent_id: UUID | None = None,
    line_id: UUID | None = None,
    campaign_id: UUID | None = None,
) -> EngineName:
    """Where this agent, line or campaign works: a live line and a going campaign have an engine
    of their own, which after a half-finished move may not be their agent's."""
    if line_id is not None or campaign_id is not None:
        found: Any = (
            await session.execute(
                _LINE_ENGINE_SQL if line_id is not None else _CAMPAIGN_ENGINE_SQL,
                {"id": line_id or campaign_id},
            )
        ).first()
        if found is not None:
            if (own := engine_in_reach(found[1])) is not None:
                return own
            agent_id = UUID(str(found[0]))
    if agent_id is None:
        return get_settings().engine
    return await engine_of_agent(session, agent_id=agent_id)


async def acting_where_it_works(
    session: AsyncSession,
    *,
    agent_id: UUID | None = None,
    line_id: UUID | None = None,
    campaign_id: UUID | None = None,
) -> AbstractContextManager[None]:
    """A block that asks the engine this agent, line or campaign works on."""
    return on_engine(
        await engine_of_holder(session, agent_id=agent_id, line_id=line_id, campaign_id=campaign_id)
    )


async def engines_of_account(session: AsyncSession) -> tuple[EngineName, ...]:
    """The engines the session's account answers and calls from: two while some of its agents
    have moved. The selected one for an account with nothing at work."""
    refs = (await session.execute(_ACCOUNT_REFS_SQL)).scalars()
    return tuple(sorted({engine_of_ref(ref) for ref in refs})) or (get_settings().engine,)


__all__ = [
    "AGENT_REF_COLUMN",
    "acting_where_it_works",
    "engine_in_reach",
    "engine_of_agent",
    "engine_of_holder",
    "engine_of_ref",
    "engines_of_account",
]
