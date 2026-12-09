"""Moving every agent to the engine just selected, one at a time (D-1097).

* `move_agents_to_engine` claims the run under a lease, moves up to `BATCH_SIZE` agents after
  its cursor and queues itself again while agents remain. Each agent is one
  `live_apply.converge_agent(onto=...)`: the ordinary verified publish, which makes the agent,
  its live lines and its running campaigns on the new engine and swaps each handle in the
  transaction that checked it. Killed at any point it resumes where it stopped, and an agent
  already moved is converged again and changes nothing.
* `move_agent_to_engine` is one agent that could not be moved, asked for again.
* `resume_engine_switch` puts a run that stopped moving back on the queue.
* `settle_left_engine_agents` clears up what moved holders left on other engines once nothing
  answers there any more.
* `refresh_left_engine_agent` keeps one that still answers a number on its holder's current
  script.

WHEN THE NEW ENGINE FAILS the walk stops itself: `STOP_AFTER_UNAVAILABLE` agents in a row that
it did not answer for pause the run and page an operator, with every agent not moved still
working on the engine it was on. Going on would time out once per agent and end with the same
list of failures.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any, Final, cast
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from calevate_shared.config import EngineName
from sqlalchemy import text

from apps.api.agents.live_apply import (
    MAINTENANCE_CODE,
    failure_code,
    failure_detail,
    is_permanent,
)
from apps.api.agents.service import refresh_left_agent
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, enqueue, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import acting_on, engines_holding_credentials, in_reach, known_engine
from apps.api.ops.engine_switch import AGENT_ON_ENGINE_SQL, move_one, queue_walk
from apps.workers.engine_outage import engine_unavailable
from apps.workers.fleet_walk import WalkCursor
from apps.workers.live_apply import read_what_was_saved

log = get_logger(__name__)

#: Agents moved per job. Each is a whole publish with its lines and campaigns on an engine that
#: has none of them yet, so fewer than a live apply's ten keep one job inside the timeout.
BATCH_SIZE: Final = 5
#: Longer than one batch can take under `WORKER_JOB_TIMEOUT_S`.
LEASE_S: Final = 300
#: Agents in a row the new engine did not answer for before the walk pauses itself.
STOP_AFTER_UNAVAILABLE: Final = 3
STALE_AFTER_S: Final = 120
RESUME_INTERVAL_S: Final = 300
MAINTENANCE_DEFER_S: Final = 600
#: A walk that met the old selection asks again this soon, while its run is younger than
#: `SELECTION_WAIT_WINDOW_S`: the switch commits the selection with the run, so only a worker
#: that has not read it yet sees the old one. Past the window the resume cron asks.
SELECTION_WAIT_S: Final = 15
SELECTION_WAIT_WINDOW_S: Final = 600
#: Left engine agents asked about per hourly pass.
LEFT_SWEEP_BUDGET: Final = 100
LEFT_SWEEP_WALK: Final = "settle-left-engine-agents"
_RETRY_AFTER_S: Final = (60.0, 600.0)

#: ONE WALKER PER RUN. The lease's own instant is the walker's token: every later write of the
#: walk names it, so a second walker (queued by Resume while a batch was still moving an agent)
#: finds the run held and does nothing, and a walker that lost its lease advances and counts
#: nothing. Pause therefore leaves the lease where it is; a walker that stops at it gives the
#: lease back (`_LET_GO`), so Resume starts at once.
_CLAIM: Final = text(
    "UPDATE engine_switch_runs SET lease_until = now() + make_interval(secs => :lease), "
    "updated_at = now() WHERE id = :id AND status = 'running' "
    "AND (lease_until IS NULL OR lease_until < now()) "
    "RETURNING to_engine, cursor_tenant_id, cursor_agent_id, lease_until, "
    "created_at > now() - make_interval(secs => :young)"
)
_LET_GO: Final = text(
    "UPDATE engine_switch_runs SET lease_until = NULL, updated_at = now() "
    "WHERE id = :id AND lease_until = :held"
)
_NEXT: Final = text(
    "SELECT DISTINCT tenant_id, agent_id FROM engine_agent_routes "
    f"WHERE {AGENT_ON_ENGINE_SQL} AND engine <> :to "
    "AND (CAST(:ct AS uuid) IS NULL OR (tenant_id, agent_id) > "
    "(CAST(:ct AS uuid), CAST(:ca AS uuid))) ORDER BY tenant_id, agent_id LIMIT :n"
)
#: Each step is conditional on the run still being open and still this walker's: one that was
#: paused, or called off by a switch the other way, stops at the next agent.
_ADVANCE: Final = text(
    "UPDATE engine_switch_runs SET cursor_tenant_id = :ct, cursor_agent_id = :ca, "
    "moved = moved + :moved, total = greatest(total - :gone, 0), "
    "lease_until = now() + make_interval(secs => :lease), updated_at = now() "
    "WHERE id = :id AND status = 'running' AND lease_until = :held RETURNING lease_until"
)
#: One entry per agent, the newest; a move that worked takes the agent's entry away. `moved`
#: counts only with an entry to take: two Try agains for one agent may both finish.
_FORGET_FAILURE: Final = text(
    "UPDATE engine_switch_runs SET failures = COALESCE((SELECT jsonb_agg(f) FROM "
    "jsonb_array_elements(failures) f WHERE f->>'agent_id' <> :agent), '[]'::jsonb), "
    "moved = moved + :moved, updated_at = now() WHERE id = :id "
    "AND failures @> jsonb_build_array(jsonb_build_object('agent_id', CAST(:agent AS text)))"
)
_ADD_FAILURE: Final = text(
    "UPDATE engine_switch_runs SET failures = failures || CAST(:failure AS jsonb), "
    "updated_at = now() WHERE id = :id"
)


async def _record_failure(
    run_id: UUID, *, tenant_id: UUID, agent_id: UUID, exc: BaseException
) -> None:
    async with tenant_session(tenant_id) as session:
        named = (
            await session.execute(
                text(
                    "SELECT a.name, o.name FROM agents a JOIN organizations o "
                    "ON o.id = a.tenant_id WHERE a.id = :a"
                ),
                {"a": agent_id},
            )
        ).first()
    code = failure_code(exc)
    words = exc.detail if isinstance(exc, ProblemError) else failure_detail(exc).get("detail")
    failure = {
        "tenant_id": str(tenant_id),
        "agent_id": str(agent_id),
        "agent_name": str(named[0])[:120] if named else None,
        "client_name": str(named[1])[:200] if named else None,
        "code": code,
        "detail": str(words)[:300] if words else None,
        "at": datetime.now(UTC).isoformat(),
    }
    async with untenanted_session() as session:
        await session.execute(_FORGET_FAILURE, {"id": run_id, "agent": str(agent_id), "moved": 0})
        await session.execute(
            _ADD_FAILURE,
            {"id": run_id, "failure": json.dumps([failure])},
        )
    log.warning(
        "engine_switch_agent_not_moved",
        extra={"run_id": str(run_id), "agent_id": str(agent_id), "reason": code},
    )


async def move_agents_to_engine(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Walk one batch of a switch. Idempotent: an agent already moved changes nothing."""
    del ctx
    run_id = UUID(str(payload["run_id"]))
    await read_what_was_saved()
    async with untenanted_session() as session:
        run = (
            await session.execute(
                _CLAIM, {"id": run_id, "lease": LEASE_S, "young": SELECTION_WAIT_WINDOW_S}
            )
        ).first()
    if run is None:
        return "not_claimed"
    to, held = str(run[0]), run[3]
    if to != get_settings().engine or known_engine(to) is None:
        # Nothing is moved to an engine that is not selected. The lease goes back at once, or
        # the run would wait out the whole lease before anything asked again.
        async with untenanted_session() as session:
            await session.execute(_LET_GO, {"id": run_id, "held": held})
        log.info("engine_switch_waits_for_selection", extra={"run_id": str(run_id)})
        if run[4]:
            tick = int(time.time()) // SELECTION_WAIT_S
            # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
            await enqueue(
                "move_agents_to_engine",
                {"run_id": str(run_id)},
                job_id=f"move-agents:{run_id}:selection:{tick}",
                _defer_by=SELECTION_WAIT_S,
            )
        return "not_selected"
    async with untenanted_session() as session:
        batch = (
            await session.execute(_NEXT, {"to": to, "ct": run[1], "ca": run[2], "n": BATCH_SIZE})
        ).all()

    moved = 0
    unavailable = 0
    for raw_tenant, raw_agent in batch:
        tenant_id, agent_id = UUID(str(raw_tenant)), UUID(str(raw_agent))
        step = {
            "id": run_id,
            "ct": tenant_id,
            "ca": agent_id,
            "lease": LEASE_S,
            "moved": 0,
            "gone": 0,
            "held": held,
        }
        try:
            done = await move_one(tenant_id=tenant_id, agent_id=agent_id, to=get_settings().engine)
        except Exception as exc:
            if failure_code(exc) == MAINTENANCE_CODE:
                # Every publish waits for the window to close; the cursor stays here.
                async with untenanted_session() as session:
                    await session.execute(
                        text(
                            "UPDATE engine_switch_runs SET lease_until = now() + "
                            "make_interval(secs => :defer), updated_at = now() "
                            "WHERE id = :id AND status = 'running' AND lease_until = :held"
                        ),
                        {"id": run_id, "defer": MAINTENANCE_DEFER_S, "held": held},
                    )
                return f"maintenance moved={moved}"
            await _record_failure(run_id, tenant_id=tenant_id, agent_id=agent_id, exc=exc)
            unavailable = unavailable + 1 if engine_unavailable(exc) else 0
            if unavailable >= STOP_AFTER_UNAVAILABLE:
                await _pause_itself(run_id, to, held=held)
                return f"paused_engine_down moved={moved}"
        else:
            unavailable = 0
            moved += done
            step |= {"moved": int(done), "gone": int(not done)}
        async with untenanted_session() as session:
            going = (await session.execute(_ADVANCE, step)).first()
            if going is None:
                # Paused, called off, or no longer this walker's: what it moved is not counted
                # here, and a lease still its own goes back so Resume starts at once.
                await session.execute(_LET_GO, {"id": run_id, "held": held})
                return f"stopped moved={moved}"
            held = going[0]
            if step["moved"] or step["gone"]:
                await session.execute(
                    _FORGET_FAILURE, {"id": run_id, "agent": str(agent_id), "moved": 0}
                )

    async with untenanted_session() as session:
        if len(batch) < BATCH_SIZE:
            await session.execute(
                text(
                    "UPDATE engine_switch_runs SET status = 'done', finished_at = now(), "
                    "lease_until = NULL, updated_at = now() WHERE id = :id "
                    "AND status = 'running' AND lease_until = :held"
                ),
                {"id": run_id, "held": held},
            )
            log.warning("engine_switch_walked", extra={"run_id": str(run_id), "to": to})
            return f"done moved={moved}"
        let_go = await session.execute(
            text(
                "UPDATE engine_switch_runs SET lease_until = NULL, updated_at = now() "
                "WHERE id = :id AND status = 'running' AND lease_until = :held RETURNING id"
            ),
            {"id": run_id, "held": held},
        )
        if let_go.first() is None:
            return f"stopped moved={moved}"
        await queue_walk(session, run_id)
    return f"continued moved={moved}"


async def _pause_itself(run_id: UUID, to: str, *, held: datetime) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE engine_switch_runs SET status = 'paused', lease_until = NULL, "
                # The agents it did not answer for are walked again when it is resumed.
                "cursor_tenant_id = NULL, cursor_agent_id = NULL, updated_at = now() "
                "WHERE id = :id AND status = 'running' AND lease_until = :held"
            ),
            {"id": run_id, "held": held},
        )
    alert(
        "WORKER_STALL",
        "engine_switch_paused",
        detail=(
            f"moving agents to {to} stopped itself: it did not answer for "
            f"{STOP_AFTER_UNAVAILABLE} agents in a row. Every agent not moved still works on the "
            "engine it was on. On the Switch engine screen, resume once it answers, or go back"
        ),
        engine=to,
    )


async def move_agent_to_engine(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """One agent that could not be moved, asked for again by an operator."""
    run_id = UUID(str(payload["run_id"]))
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    await read_what_was_saved()
    async with untenanted_session() as session:
        to = (
            await session.execute(
                text("SELECT to_engine FROM engine_switch_runs WHERE id = :id"), {"id": run_id}
            )
        ).scalar()
    selected = get_settings().engine
    if to != selected:
        return "not_selected"
    attempt = job_try(ctx)
    try:
        done = await move_one(tenant_id=tenant_id, agent_id=agent_id, to=selected)
    except Exception as exc:
        # Said before trying again later, so the person who pressed is not left waiting.
        await _record_failure(run_id, tenant_id=tenant_id, agent_id=agent_id, exc=exc)
        if not is_permanent(exc) and attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        return "not_moved"
    async with untenanted_session() as session:
        await session.execute(
            _FORGET_FAILURE, {"id": run_id, "agent": str(agent_id), "moved": int(done)}
        )
    return "moved" if done else "nothing_to_move"


async def resume_engine_switch(ctx: dict[str, Any]) -> str:
    """Re-queue the open run when it stopped moving: a restarted worker, a lost continuation, or
    a maintenance window."""
    del ctx
    async with untenanted_session() as session:
        stalled = (
            await session.execute(
                text(
                    "SELECT id FROM engine_switch_runs WHERE status = 'running' "
                    "AND (lease_until IS NULL OR lease_until < now()) "
                    "AND updated_at < now() - make_interval(secs => :stale)"
                ),
                {"stale": STALE_AFTER_S},
            )
        ).scalar()
    if stalled is None:
        return "resumed=0"
    tick = int(time.time()) // RESUME_INTERVAL_S
    # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
    await enqueue(
        "move_agents_to_engine",
        {"run_id": str(stalled)},
        job_id=f"move-agents:{stalled}:{tick}",
    )
    return "resumed=1"


async def settle_left_engine_agents(ctx: dict[str, Any]) -> str:
    """Ask again, every hour, whether what moved holders left on another engine can go: its
    call has ended, its number was given up, or the engine answers again.

    Each pass takes the next `LEFT_SWEEP_BUDGET` of them, after the last one it asked about,
    and wraps round. The oldest are often the ones that cannot go, because a number is kept for
    months, and asked first every time they would keep the rest from ever being asked. Agents
    on an engine we can no longer reach are not read at all, so they never use the allowance."""
    del ctx
    reachable = [engine.name for engine in engines_holding_credentials()]
    cursor = WalkCursor(LEFT_SWEEP_WALK)
    after = await cursor.last()
    async with untenanted_session() as session:
        left = (
            await session.execute(
                text(
                    "SELECT tenant_id, agent_id, engine_agent_ref FROM engine_agent_routes "
                    "WHERE active AND left_at < now() - interval '1 hour' "
                    "AND engine = ANY(:reachable) "
                    "ORDER BY COALESCE(engine_agent_ref <= CAST(:after AS text), false), "
                    "engine_agent_ref LIMIT :n"
                ),
                {"reachable": reachable, "n": LEFT_SWEEP_BUDGET, "after": after},
            )
        ).all()
    if left:
        await cursor.reached_key(str(left[-1][2]))
    hour = int(time.time()) // 3600
    queued = 0
    for tenant_id, agent_id, ref in left:
        # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
        await enqueue(
            "retire_moved_engine_agent",
            {
                "tenant_id": str(tenant_id),
                "agent_id": str(agent_id),
                "old_ref": str(ref),
                "left": True,
            },
            job_id=f"retire-left:{ref}:{hour}",
        )
        queued += 1
    return f"left={len(left)} queued={queued}"


async def refresh_left_engine_agent(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Write a moved holder's current script onto what it left answering a number on another
    engine (`engine_moves.owe_left_refresh`)."""
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    ref = str(payload["engine_agent_ref"])
    raw_line = payload.get("line_id")
    adapter = known_engine(str(payload["engine"]))
    if adapter is None or not in_reach(cast("EngineName", adapter.name)):
        return "engine_out_of_reach"
    try:
        with acting_on(str(payload["engine"])):
            async with tenant_session(tenant_id) as session:
                kept = (
                    await session.execute(
                        text(
                            "SELECT 1 FROM engine_agent_routes WHERE engine_agent_ref = :ref "
                            "AND active AND left_at IS NOT NULL"
                        ),
                        {"ref": ref},
                    )
                ).first()
                if kept is None:
                    return "not_left"
                await refresh_left_agent(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    line_id=UUID(str(raw_line)) if raw_line else None,
                    ref=ref,
                )
    except Exception as exc:
        if not is_permanent(exc) and job_try(ctx) < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, job_try(ctx))) from exc
        alert(
            "WORKER_TERMINAL",
            "left_engine_agent_not_refreshed",
            detail=(
                "an agent that moved to another voice engine still has a number on its old one, "
                "and its change did not reach that number's callers "
                f"({failure_code(exc)}). Move the number, or save the agent again."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
        )
        return "not_refreshed"
    return "refreshed"


__all__ = [
    "RESUME_INTERVAL_S",
    "move_agent_to_engine",
    "move_agents_to_engine",
    "refresh_left_engine_agent",
    "resume_engine_switch",
    "settle_left_engine_agents",
]
