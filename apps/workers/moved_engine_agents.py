"""Deleting the vendor agent an agent, line, campaign or test copy no longer uses.

Owed through the outbox by every path that gives an engine agent back: a publish that recreated
an agent, a campaign or draft line's test holder returned, an idle test copy, and an engine
switch's agents left on the engine being left (`engine_switch.settle_left_engine_agents`,
`left`). The job runs only after the owing transaction committed, so a live agent is never
stranded, and it waits while the old agent still has a call connected and, where deleting an
agent deletes its calls, until every one of them is charged and its recording is ours.

One left on another engine is also kept while it answers a number that engine holds, and its
failures raise no alarm: `engine_switch.settle_left_engine_agents` asks again every hour and the
switch screen counts what is still there, which matters because the usual reason to leave an
engine is that it has stopped answering.

An agent of a retired engine (`engine_scope.is_retired_handle`) is closed in our records only:
nothing can be asked to delete it.

Ids and counts in every log line and alarm (hard rule 6).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import jittered_delay_s, ladder_delay_s
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_moves import LEAVE_GRACE, answers_a_number
from apps.api.agents.service import retire_in_call_actions
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.db.result import rowcount_of
from apps.api.db.session import tenant_session
from apps.api.engine import engine_for
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON
from apps.api.kb.service import release_test_copy_claims
from apps.api.reliability.agent_calls import call_not_kept
from apps.api.reliability.engine_actions import call_connected_on

log = get_logger(__name__)

#: `agents/service.RETIRE_MOVED_AGENT_JOB`, the name every producer enqueues.
RETIRE_JOB: Final = "retire_moved_engine_agent"

_RETRY_AFTER_S: Final = (60.0, 600.0)
_LIVE_CALL_RETRY_S: Final = 300.0
#: How long a deletion waits for our copies of the agent's calls before an operator is told:
#: the time `recording_watch.COPY_GRACE` gives a recording to arrive.
_CALLS_KEPT_WITHIN: Final = timedelta(hours=2)
#: The first wait outlasts an ordinary settlement; the two together, `_CALLS_KEPT_WITHIN`.
_CALLS_KEPT_RETRY_S: Final = (900.0, 6600.0)

#: Something still naming the vendor agent this job was told to delete: a publish after the
#: give-back made a holder again and the engine found this same agent by its name tag (D-1003,
#: D-1018). A line or campaign not archived, an agent, or a test copy. Every path giving back a
#: copy removes the copy row before owing this job, and a publish that recreates an agent moves
#: its handle first, so a row naming the ref is a holder made again.
_HELD_AGAIN_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM inbound_lines WHERE engine_agent_ref = :ref "
    "AND archived_at IS NULL) "
    "OR EXISTS (SELECT 1 FROM campaigns WHERE engine_agent_ref = :ref AND archived_at IS NULL) "
    "OR EXISTS (SELECT 1 FROM agents WHERE engine_agent_ref = :ref AND deleted_at IS NULL) "
    "OR EXISTS (SELECT 1 FROM agent_test_copies WHERE engine_agent_ref = :ref)"
)

_LEFT_SQL: Final = text(
    "SELECT r.agent_id, r.inbound_line_id, r.left_at IS NULL OR NOT r.active, "
    "r.left_at > now() - make_interval(secs => :grace), "
    "EXISTS (SELECT 1 FROM calls c WHERE c.engine_agent_ref = r.engine_agent_ref "
    "AND c.status IN ('queued', 'ringing', 'in_progress') "
    "AND c.created_at > now() - make_interval(secs => :horizon)) "
    "FROM engine_agent_routes r WHERE r.engine = :engine AND r.engine_agent_ref = :ref"
)


def _retry_or_give_up(exc: Exception, attempt: int) -> None:
    permanent = isinstance(exc, ProblemError) and exc.kind in ("validation", "business_rule")
    if not permanent and attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc


async def _left_stays(session: AsyncSession, engine: str, ref: str) -> str | None:
    """Why an engine agent left on `engine` is not to be deleted now, or None when it is:
    back in use, left a moment ago, answering a number held there, or with a call on it."""
    row = (
        await session.execute(
            _LEFT_SQL,
            {
                "engine": engine,
                "ref": ref,
                "grace": LEAVE_GRACE.total_seconds(),
                "horizon": ENGINE_LINE_HORIZON.total_seconds(),
            },
        )
    ).first()
    if row is None or row[2]:
        return "not_left"
    if row[3]:
        return "too_soon"
    if await answers_a_number(
        session,
        engine=engine,
        agent_id=UUID(str(row[0])),
        line_id=None if row[1] is None else UUID(str(row[1])),
    ):
        return "answers_a_number"
    return "left_live" if row[4] else None


async def _close_in_our_records(
    tenant_id: UUID, agent_id: UUID, *, engine: str | None, old_ref: str, left: bool
) -> None:
    """The route stops answering, a left agent's knowledge copies go with it, and a test copy's
    row and claims are released; the next test call makes another."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET active = false, updated_at = now() "
                "WHERE engine_agent_ref = :ref AND (CAST(:engine AS text) IS NULL "
                "OR engine = :engine)"
            ),
            {"engine": engine, "ref": old_ref},
        )
        if left and engine is not None:
            await session.execute(
                text(
                    "DELETE FROM engine_kb_routes k USING engine_agent_routes r "
                    "WHERE r.engine_agent_ref = :ref AND k.tenant_id = r.tenant_id "
                    "AND k.agent_id = r.agent_id AND k.engine = :engine "
                    "AND k.variant_id IS NULL AND NOT k.test_copy AND k.campaign_id IS NULL "
                    "AND k.inbound_line_id IS NOT DISTINCT FROM r.inbound_line_id"
                ),
                {"engine": engine, "ref": old_ref},
            )
        retired_copy = await session.execute(
            text("DELETE FROM agent_test_copies WHERE engine_agent_ref = :ref"), {"ref": old_ref}
        )
        if rowcount_of(retired_copy):
            await release_test_copy_claims(session, tenant_id=tenant_id, agent_id=agent_id)


async def retire_moved_engine_agent(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Delete the vendor agent `old_ref` once nothing of ours uses it and no call needs it."""
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    old_ref = str(payload["old_ref"])
    left = bool(payload.get("left"))
    engine = engine_for(old_ref)
    attempt = job_try(ctx)
    async with tenant_session(tenant_id) as session:
        held = (await session.execute(text(_HELD_AGAIN_SQL), {"ref": old_ref})).scalar()
        if engine is None:
            stays = None
        else:
            stays = await _left_stays(session, engine.name, old_ref) if left and not held else None
    if held:
        log.info("engine_agent_retire_skipped_held_again", extra={"agent_id": str(agent_id)})
        return "held_again"
    if engine is None:
        await _close_in_our_records(tenant_id, agent_id, engine=None, old_ref=old_ref, left=left)
        log.info("engine_agent_closed_on_retired_engine", extra={"agent_id": str(agent_id)})
        return "engine_retired"
    if stays == "too_soon":
        raise Retry(defer=LEAVE_GRACE.total_seconds())
    if stays is not None:
        return stays
    try:
        if await call_connected_on(engine=engine.name, engine_agent_ref=old_ref):
            if attempt < WORKER_MAX_TRIES:
                raise Retry(defer=jittered_delay_s(_LIVE_CALL_RETRY_S, floor_s=_LIVE_CALL_RETRY_S))
            if left:
                return "left_live"
            alert(
                "WORKER_TERMINAL",
                "engine_agent_retire_failed",
                detail=(
                    "a voice platform agent no longer in use still had a call on it after every "
                    "retry, so it was left standing. It answers nothing new; delete it in the "
                    "voice platform's console once the call ends."
                ),
                agent_id=str(agent_id),
            )
            return "left_live"
        if engine.capabilities.agent_delete_removes_calls:
            owed = await call_not_kept(
                engine, tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=old_ref
            )
            if owed is not None:
                if datetime.now(UTC) - owed.since < _CALLS_KEPT_WITHIN:
                    if left:
                        return "calls_not_kept"
                    if attempt < WORKER_MAX_TRIES:
                        raise Retry(defer=ladder_delay_s(_CALLS_KEPT_RETRY_S, attempt))
                alert(
                    "WORKER_TERMINAL",
                    "engine_agent_calls_not_kept",
                    detail=(
                        f"an agent on {engine.name} is not in use any more and was not deleted: "
                        "deleting it there deletes its calls, and this call is not yet charged "
                        "or its recording is not yet copied."
                    ),
                    agent_id=str(agent_id),
                    call_id=str(owed.call_id),
                )
                return "calls_not_kept"
        await retire_in_call_actions(agent_id=agent_id, ref=old_ref)
        await engine.delete_agent(old_ref)
    except Retry:
        raise
    except Exception as exc:
        if left:
            log.warning(
                "left_engine_agent_not_retired",
                extra={
                    "agent_id": str(agent_id),
                    "engine": engine.name,
                    "reason": exc.code if isinstance(exc, ProblemError) else type(exc).__name__,
                },
            )
            return "left_refused"
        _retry_or_give_up(exc, attempt)
        alert(
            "WORKER_TERMINAL",
            "engine_agent_retire_failed",
            detail=(
                "a voice platform agent no longer in use could not be deleted "
                f"({type(exc).__name__}). It answers nothing new; delete it in the voice "
                "platform's console."
            ),
            agent_id=str(agent_id),
        )
        raise
    await _close_in_our_records(tenant_id, agent_id, engine=engine.name, old_ref=old_ref, left=left)
    log.info("engine_agent_retired_after_move", extra={"agent_id": str(agent_id)})
    return "retired"


__all__ = ["RETIRE_JOB", "retire_moved_engine_agent"]
