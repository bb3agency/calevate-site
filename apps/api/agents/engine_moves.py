"""What an agent, a line or a campaign leaves behind on the engine it moved from (D-1097).

A publish onto another engine makes the holder's engine agent there, reads it back, and swaps
the handle and the route in one transaction; a failure leaves the old one in force. What
happens to the old one after that is here:

* a call still running on it ends there, with its tools, its recording and its bill, because
  nothing is deleted while one is live (`workers/engine_workspaces.retire_moved_engine_agent`);
* a phone number its engine holds does not move with it. While the holder has one, the old
  engine agent stays, active, and goes on answering it (`engine_agent_routes.left_at`). It is
  kept on the holder's current script (`owe_left_refresh`) and every silence reaches it
  (`service.answering_refs`);
* with neither, it is deleted. Moving back before then puts the holder on the same engine agent
  (`kept_ref`), with its numbers still pointing at it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final, cast
from uuid import UUID

from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER
from calevate_shared.config import EngineName
from calevate_shared.engine import VoiceEngine
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.engine import acting_engine_name, on_engine

#: `service.RETIRE_MOVED_AGENT_JOB`, which imports this module.
_RETIRE_JOB: Final = "retire_moved_engine_agent"
REFRESH_LEFT_JOB: Final = "refresh_left_engine_agent"

#: How long a left engine agent is kept whatever else is true. A dial reads its handle a moment
#: before it writes its call row, so for these seconds a call about to start on the old one is
#: visible nowhere.
LEAVE_GRACE: Final = timedelta(minutes=2)

_KEPT_SQL: Final = text(
    "SELECT r.engine_agent_ref FROM engine_agent_routes r JOIN engine_agent_routes held "
    "ON held.engine_agent_ref = :like AND held.agent_id = r.agent_id "
    "AND held.inbound_line_id IS NOT DISTINCT FROM r.inbound_line_id "
    "WHERE r.engine = :engine AND r.active AND r.left_at IS NOT NULL AND r.campaign_id IS NULL "
    "ORDER BY r.left_at DESC LIMIT 1"
)

#: The numbers a left engine agent still answers: its line's, or, for the agent's own, those on
#: no live line. Binds `:provider` to the number holder of the route's engine.
NUMBERS_OF_LEFT_WHERE: Final = (
    "n.released_at IS NULL AND n.provider = :provider AND CASE WHEN CAST(:line AS uuid) IS NULL "
    "THEN n.agent_id = :agent AND NOT EXISTS (SELECT 1 FROM inbound_lines l "
    "WHERE l.id = n.inbound_line_id AND l.archived_at IS NULL AND l.published_at IS NOT NULL) "
    "ELSE n.inbound_line_id = CAST(:line AS uuid) END"
)
_HAS_NUMBER_SQL: Final = text(
    f"SELECT EXISTS (SELECT 1 FROM phone_numbers n WHERE {NUMBERS_OF_LEFT_WHERE})"
)


async def kept_ref(session: AsyncSession, *, engine: str, like: str) -> str | None:
    """The engine agent this holder left on `engine` and has not been deleted there, where
    `like` is any handle the same agent or line holds. Read under the tenant's session."""
    found = (await session.execute(_KEPT_SQL, {"engine": engine, "like": like})).scalar()
    return None if found is None else str(found)


async def kept_refs(session: AsyncSession, *, agent_id: UUID) -> list[str]:
    """Every engine agent this agent and its lines left on another engine and still keep."""
    rows = await session.execute(
        text(
            "SELECT engine_agent_ref FROM engine_agent_routes WHERE agent_id = :aid "
            "AND active AND left_at IS NOT NULL ORDER BY left_at, engine_agent_ref"
        ),
        {"aid": agent_id},
    )
    return [str(ref) for ref in rows.scalars()]


async def leave_engine_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    ref: str,
    now_on: VoiceEngine,
    line_id: UUID | None = None,
) -> None:
    """The holder now answers from `now_on`. In the publish's transaction: its old route stays
    active, so a late result still lands, and its deletion is owed through the outbox.

    Its knowledge copies on the old engine keep their claims while the new engine has no
    knowledge base to claim for (they go when it is deleted). Between two engines that both
    have one, a source may have only one claim per holder, so they go now and the publish's own
    catch-up makes the new ones."""
    from apps.api.reliability.service import enqueue_outbox

    await session.execute(
        text(
            "UPDATE engine_agent_routes SET left_at = now(), updated_at = now() "
            "WHERE engine_agent_ref = :ref AND tenant_id = :tid"
        ),
        {"ref": ref, "tid": tenant_id},
    )
    if now_on.capabilities.has("knowledge_base"):
        await session.execute(
            text(
                "DELETE FROM engine_kb_routes WHERE tenant_id = :tid AND agent_id = :aid "
                "AND variant_id IS NULL AND NOT test_copy AND campaign_id IS NULL "
                "AND inbound_line_id IS NOT DISTINCT FROM CAST(:line AS uuid)"
            ),
            {"tid": tenant_id, "aid": agent_id, "line": line_id},
        )
    await enqueue_outbox(
        session,
        job=_RETIRE_JOB,
        payload={
            "tenant_id": str(tenant_id),
            "agent_id": str(agent_id),
            "old_ref": ref,
            "left": True,
        },
    )


async def leave_if_deleted(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, now_on: VoiceEngine
) -> bool:
    """A deleted agent keeps its engine agent in case it is restored, and is not published when
    the engine changes. What it holds on another engine is let go here, so a restored one is
    published where everybody else is and not on an engine that was left."""
    # Both read this module.
    from apps.api.agents.service import _on_another_engine
    from apps.api.kb.service import lock_tenant_knowledge

    await lock_tenant_knowledge(session, tenant_id=tenant_id)
    with on_engine(cast("EngineName", now_on.name)):
        ref = await session.scalar(
            text(
                "SELECT engine_agent_ref FROM agents WHERE id = :aid AND status = 'archived' "
                "FOR UPDATE"
            ),
            {"aid": agent_id},
        )
        if not _on_another_engine(ref):
            return False
        await leave_engine_agent(
            session, tenant_id=tenant_id, agent_id=agent_id, ref=str(ref), now_on=now_on
        )
    await session.execute(
        text("UPDATE agents SET engine_agent_ref = NULL, updated_at = now() WHERE id = :aid"),
        {"aid": agent_id},
    )
    return True


async def answers_a_number(
    session: AsyncSession, *, engine: str, agent_id: UUID, line_id: UUID | None
) -> bool:
    """Does what this holder left on `engine` still answer a number held there?"""
    provider = ENGINE_NUMBER_PROVIDER.get(engine)
    if provider is None:
        return False
    found = await session.execute(
        _HAS_NUMBER_SQL, {"provider": provider, "agent": agent_id, "line": line_id}
    )
    return bool(found.scalar())


async def owe_left_refresh(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, line_id: UUID | None = None
) -> None:
    """Bring what this holder left on other engines up to what was just published, after the
    publish commits: callers of a number still held there must hear the current script and the
    notices switched on. Nothing is queued when nothing was left, which is nearly always."""
    from apps.api.reliability.service import enqueue_outbox

    left = await session.execute(
        text(
            "SELECT engine, engine_agent_ref FROM engine_agent_routes WHERE agent_id = :aid "
            "AND tenant_id = :tid AND active AND left_at IS NOT NULL AND engine <> :here "
            "AND campaign_id IS NULL "
            "AND inbound_line_id IS NOT DISTINCT FROM CAST(:line AS uuid)"
        ),
        {"aid": agent_id, "tid": tenant_id, "here": acting_engine_name(), "line": line_id},
    )
    for engine, ref in left.all():
        if not await answers_a_number(
            session, engine=str(engine), agent_id=agent_id, line_id=line_id
        ):
            continue
        await enqueue_outbox(
            session,
            job=REFRESH_LEFT_JOB,
            payload={
                "tenant_id": str(tenant_id),
                "agent_id": str(agent_id),
                "line_id": None if line_id is None else str(line_id),
                "engine": str(engine),
                "engine_agent_ref": str(ref),
            },
        )


__all__ = [
    "LEAVE_GRACE",
    "NUMBERS_OF_LEFT_WHERE",
    "REFRESH_LEFT_JOB",
    "answers_a_number",
    "kept_ref",
    "kept_refs",
    "leave_engine_agent",
    "leave_if_deleted",
    "owe_left_refresh",
]
