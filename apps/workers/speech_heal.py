"""The healer playbook `speech_habit_fix` (D-1089): an agent's speech habits on real calls,
fixed in its own call rules.

Two jobs:

`heal_speech_habits` (hourly cron, run as the playbook's sweep so the kill switches and the
ledger reach it) lists, in one directory session, the agents with a block being watched and
the agents with a habit kind (`speech_heal.HABIT_KINDS`) on `speech_heal_min_calls` calls in
the window, and queues one `heal_agent_speech` per agent through the outbox, keyed per agent
and IST hour, so two workers on one tick queue it once and a failed one lands in the
outbox's dead letters (replayed by the `outbox_replay` playbook).

`heal_agent_speech` takes one step for one agent:

WATCH    A block is being watched: once `speech_heal_watch_calls` checked calls have started
         since it went in, `speech_heal.verdict` keeps it (`fixed`) or puts the block
         before it back (`rolled_back`, republished at once) and tells our team.
ACT      Otherwise, each habit kind seen on `speech_heal_min_calls` calls since the block in
         force went in, and not put back within the window, is read off the agent's newest
         calls (`speech_habits.habits_in`); the words found join the block in force, cut to
         `speech_heal_block_max_chars`, and go in as a new block, with the calls before it
         as its baseline (`speech_heal.apply_block`, republished through live apply).

Both steps are idempotent: the watch settles with a CAS on the row still watching and the
act inserts behind a partial unique index, so a redelivery finds nothing to do. Ids, kinds
and counts are logged and ledgered, never a phrase (hard rule 6). A step that changed nothing
is ledgered when its outcome is not the agent's last one, so the ledger says why an agent the
sweep queued was left alone without a row an hour (D-1135).

The block reaches calls only where they run on our call rules
(`engine/hosted_platform.runs_our_call_rules`); anywhere else the sweep does nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from arq import Retry
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from whyb_shared.backoff import jittered_delay_s
from whyb_shared.calling_window import IST

from apps.api.agents import speech_habits, speech_heal
from apps.api.agents.call_mistakes import WINDOW_DAYS
from apps.api.agents.speech_heal import HABIT_KINDS, PLAYBOOK, Heal
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine.hosted_platform import runs_our_call_rules
from apps.api.healer import ledger, relevance
from apps.api.healer.playbooks import in_shadow, may_run
from apps.api.reliability.service import enqueue_outbox_once

log = get_logger(__name__)

AGENT_JOB: Final = "heal_agent_speech"
#: Agents queued per sweep: each step is a few reads and at most one republish, and the
#: next hour picks up the rest.
AGENTS_PER_TICK: Final = 200
#: How long before the next try after a database error.
RETRY_AFTER_S: Final = 60
ROLLED_BACK: Final = "speech_habit_fix_rolled_back"
ABANDONED: Final = "speech_habit_sweep_abandoned"


def _since(now: datetime) -> datetime:
    return now - timedelta(days=WINDOW_DAYS)


# --- the sweep -----------------------------------------------------------------------------

_DUE: Final = (
    "SELECT tenant_id, agent_id FROM ("
    "SELECT s.scanned_tenant_id AS tenant_id, s.agent_id FROM call_mistake_scan(:since) s "
    "WHERE s.kind = ANY(:kinds) GROUP BY s.scanned_tenant_id, s.agent_id, s.kind "
    "HAVING count(DISTINCT s.call_id) >= :n "
    "UNION SELECT h.scanned_tenant_id, h.agent_id FROM agent_speech_heal_scan(:since) h "
    "WHERE h.state = 'watching') due GROUP BY tenant_id, agent_id "
    "ORDER BY tenant_id, agent_id LIMIT :limit"
)


async def _sweep(now: datetime) -> str:
    if not runs_our_call_rules(get_settings().engine):
        return "skipped:call_rules_off"
    settings = get_settings()
    async with admin_session() as directory:
        due = (
            await directory.execute(
                text(_DUE),
                {
                    "since": _since(now),
                    "kinds": sorted(HABIT_KINDS),
                    "n": settings.speech_heal_min_calls,
                    "limit": AGENTS_PER_TICK,
                },
            )
        ).all()
    hour = now.astimezone(IST).strftime("%Y%m%d%H")
    queued = 0
    for tenant_id, agent_id in due:
        async with tenant_session(tenant_id) as session:
            message = await enqueue_outbox_once(
                session,
                job=AGENT_JOB,
                payload={"tenant_id": str(tenant_id), "agent_id": str(agent_id)},
                dedupe_key=f"speech-heal:{agent_id}:{hour}",
            )
        queued += message is not None
    log.info("speech_heal_sweep", extra={"due": len(due), "queued": queued})
    return f"due={len(due)} queued={queued}"


async def heal_speech_habits(ctx: dict[str, Any]) -> str:
    """THE CRON. Keyed by the cron's own arq id per tick; the queued steps by agent and hour.

    arq retries only `Retry`, so a sweep that could not run at all asks for it, three times
    climbing, and the last try raises `speech_habit_sweep_abandoned` instead: an exhausted
    arq job is dropped where nothing reads it, so the alert is the dead letter here."""
    try:
        return await _sweep(datetime.now(UTC))
    except Exception as exc:
        attempt = job_try(ctx)
        log.warning(
            "speech_heal_sweep_failed", extra={"error": type(exc).__name__, "attempt": attempt}
        )
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=jittered_delay_s(30 * attempt)) from exc
        alert(
            "WORKER_TERMINAL",
            ABANDONED,
            detail=f"{type(exc).__name__} after {attempt} attempt(s); habits wait an hour",
        )
        raise


# --- one agent -----------------------------------------------------------------------------


async def _record(tenant_id: UUID, agent_id: UUID, *, step: str, outcome: str, detail: str) -> None:
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook=PLAYBOOK,
            step=step,  # type: ignore[arg-type]
            outcome=outcome,  # type: ignore[arg-type]
            tenant_id=tenant_id,
            agent_id=agent_id,
            detail=detail,
        )


async def _watch(tenant_id: UUID, agent_id: UUID, heal: Heal) -> str:
    settings = get_settings()
    async with tenant_session(tenant_id) as session:
        calls = await speech_habits.call_kinds(
            session,
            agent_id,
            after=heal.applied_at,
            limit=settings.speech_heal_watch_calls,
            newest_first=False,
        )
        if len(calls) < settings.speech_heal_watch_calls:
            return "watching"
        after = speech_heal.tally(calls, heal.kinds)
        found = speech_heal.verdict(
            heal.kinds,
            heal.baseline,
            after,
            fixed_max_calls=settings.speech_heal_fixed_max_calls,
            worse_per_100_calls=settings.speech_heal_worse_per_100_calls,
        )
        if in_shadow(PLAYBOOK):
            settled = False
        else:
            settled = await speech_heal.settle(
                session, tenant_id=tenant_id, heal=heal, found=found, after=after
            )
    detail = f"{found.state} {found.ended_because or ''} kinds={','.join(sorted(heal.kinds))}"
    if in_shadow(PLAYBOOK):
        await _record(tenant_id, agent_id, step="verify", outcome="shadow", detail=detail)
        return "shadow"
    if not settled:
        return "settled_elsewhere"
    await _record(
        tenant_id,
        agent_id,
        step="verify" if found.state == "fixed" else "undo",
        outcome="ok",
        detail=detail,
    )
    if found.state == "rolled_back":
        missed = [k for k, held in found.held.items() if not held]
        alert(
            "WORKER_STALL",
            ROLLED_BACK,
            detail=(
                f"A speech-habit block did not hold ({found.ended_because}); the block before "
                f"it is back. Kinds: {', '.join(missed) or 'all'}."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            reason=found.ended_because or "",
            episode=f"{agent_id}:speech_habits",
        )
    return found.state


async def _agent_language(tenant_id: UUID, agent_id: UUID) -> str | None:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT language_primary FROM agents WHERE id = :a AND deleted_at IS NULL "
                    "AND status <> 'archived'"
                ),
                {"a": agent_id},
            )
        ).first()
    return None if row is None else str(row[0] or "")


async def _act(tenant_id: UUID, agent_id: UUID, heals: list[Heal], now: datetime) -> str:
    settings = get_settings()
    current = speech_heal.in_force(heals)
    since = current.applied_at if current is not None else _since(now)
    language = await _agent_language(tenant_id, agent_id)
    if language is None:
        return "agent_gone"
    async with tenant_session(tenant_id) as session:
        seen = await speech_habits.kind_calls_since(
            session, agent_id, since=since, kinds=HABIT_KINDS
        )
        held_back = speech_heal.with_team(heals)
        due = {k for k, n in seen.items() if n >= settings.speech_heal_min_calls} - held_back
        if not due:
            return "nothing_due"
        if not any(
            [
                (
                    await relevance.mistake_calls(
                        session, agent_id=agent_id, kind=kind, days=WINDOW_DAYS
                    )
                )[1]
                for kind in sorted(due)
            ]
        ):
            return "retired_calls_only"
        calls = await speech_habits.recent_calls(
            session, agent_id, since=_since(now), limit=settings.speech_heal_calls_read
        )
        found = speech_habits.habits_in(calls, language=language, kinds=due)
        older = current.habits if current is not None else speech_heal.Habits()
        block, kept = speech_heal.compose_block(
            found.merged(older), settings.speech_heal_block_max_chars
        )
        covered = kept.kinds() & (due | (current.kinds if current is not None else frozenset()))
        if not block or not covered & due:
            return "nothing_found"
        baseline = speech_heal.tally(
            await speech_habits.call_kinds(
                session,
                agent_id,
                after=_since(now),
                before=now,
                limit=settings.speech_heal_watch_calls,
                newest_first=True,
            ),
            covered,
        )
        if in_shadow(PLAYBOOK):
            heal_id = None
        else:
            heal_id = await speech_heal.apply_block(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                kinds=covered,
                habits=kept,
                block=block,
                baseline=baseline,
                previous_id=current.id if current is not None else None,
            )
    detail = f"kinds={','.join(sorted(covered))} chars={len(block)}"
    if in_shadow(PLAYBOOK):
        await _record(tenant_id, agent_id, step="act", outcome="shadow", detail=detail)
        return "shadow"
    if heal_id is None:
        return "watching_elsewhere"
    await _record(tenant_id, agent_id, step="act", outcome="ok", detail=detail)
    return "applied"


async def heal_agent(tenant_id: UUID, agent_id: UUID, *, now: datetime | None = None) -> str:
    """One step of the loop for one agent (the module docstring's WATCH or ACT)."""
    now = now or datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        heals = await speech_heal.heals_of(session, agent_id, since=_since(now))
    watching = next((h for h in heals if h.state == "watching"), None)
    if watching is not None:
        return await _watch(tenant_id, agent_id, watching)
    return await _act(tenant_id, agent_id, heals, now)


#: The outcomes of a step that changed nothing, in words. The others write their own row.
_LEFT_ALONE: Final[dict[str, str]] = {
    "nothing_due": "no habit on enough new calls",
    "nothing_found": "a habit on its calls, but no words of it said on two calls",
    "retired_calls_only": "its habits are only on calls of a voice engine no longer in use",
    "watching": "a block is in its call rules; waiting for enough new calls to judge it",
    "agent_gone": "the agent was archived or deleted",
}


async def _record_left_alone(tenant_id: UUID, agent_id: UUID, outcome: str) -> None:
    words = _LEFT_ALONE.get(outcome)
    if words is None:
        return
    detail = f"{outcome}: {words}"
    async with untenanted_session() as session:
        if await ledger.last_detail(session, playbook=PLAYBOOK, agent_id=agent_id) == (
            "verify",
            "skipped",
            detail,
        ):
            return
        await ledger.record(
            session,
            playbook=PLAYBOOK,
            step="verify",
            outcome="skipped",
            tenant_id=tenant_id,
            agent_id=agent_id,
            detail=detail,
        )


async def heal_agent_speech(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """THE OUTBOX JOB for one agent. A database error retries, climbing; the last try raises
    and the outbox keeps the message as a dead letter for `outbox_replay`."""
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    if not may_run(PLAYBOOK) or not runs_our_call_rules(get_settings().engine):
        return "skipped:healer_paused"
    try:
        outcome = await heal_agent(tenant_id, agent_id)
    except (DBAPIError, OSError) as exc:
        log.warning(
            "speech_heal_agent_retry",
            extra={
                "tenant_id": str(tenant_id),
                "agent_id": str(agent_id),
                "error": type(exc).__name__,
            },
        )
        if job_try(ctx) < WORKER_MAX_TRIES:
            raise Retry(defer=jittered_delay_s(RETRY_AFTER_S * job_try(ctx))) from exc
        raise
    await _record_left_alone(tenant_id, agent_id, outcome)
    log.info(
        "speech_heal_agent",
        extra={"tenant_id": str(tenant_id), "agent_id": str(agent_id), "outcome": outcome},
    )
    return outcome


__all__ = [
    "AGENT_JOB",
    "heal_agent",
    "heal_agent_speech",
    "heal_speech_habits",
]
