"""The auto-healer's two clocks (D-701).

`score_agent_health` (four times an hour) turns real calls into per-agent health windows,
judges them against each agent's own baseline, and opens an incident for an agent that has
been unwell for long enough or whose line is broken — or one platform incident when the
voice platform itself is failing.

`run_healer` (every minute) does everything else, in this order: opens incidents for open
alarm episodes a playbook answers; makes a waiting incident due when what it waits for has
changed; closes each due incident that can no longer happen and advances the others one step
(act, verify, retry, wait, escalate, protect, restore), and emails once about any of them open
too long without progress; pages the founder on WhatsApp for new `page` alarms;
and tells clients about their line.

`healer_sweep` wraps the seven repair sweeps so each runs as its playbook: under the kill
switches and into the same ledger. Their schedules stay in `workers/settings.CRON_JOBS`.

Every step is recorded in `heal_actions`. A failure in one incident never stops the rest
of the tick.
"""

from __future__ import annotations

import asyncio
import functools
import json
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from whyb_shared.config import SELECTABLE_ENGINES
from whyb_shared.engine_scope import engine_of_handle

from apps.api.agents.engine_settings import check_agent_settings
from apps.api.agents.publishing import engine_drift_for
from apps.api.agents.service import CAMPAIGN_HOLDING_STATUSES, INBOUND_SILENCE_HEALER
from apps.api.billing.ai_quota import read_ai_quota
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import job_try
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import acting_engine_name, acting_for, acting_on, engine_for, engine_named
from apps.api.engine.health import SPIKE_THRESHOLD
from apps.api.healer import (
    carrier_forwards,
    health,
    incidents,
    ledger,
    notices,
    proposals,
    protection,
    relevance,
)
from apps.api.healer import voice as voices
from apps.api.healer.incidents import Incident
from apps.api.healer.models import MAX_ACTION_DETAIL
from apps.api.healer.playbooks import (
    AGENT_HEALTH_DEGRADED,
    AGENT_LINE_BROKEN,
    AGENT_REPEAT_HANGUPS,
    AGENT_SILENT_CALL,
    AGENT_VOICE_FAILED,
    CALL_MISTAKE_FIX,
    CALL_MISTAKE_REACHING,
    CALL_MISTAKE_SEEN,
    ENGINE_PLATFORM_OUTAGE,
    OWN_CALL_SERVICE,
    PLAYBOOK_BY_JOB,
    PLAYBOOK_BY_KEY,
    PLAYBOOK_BY_TRIGGER,
    VOICE_DOMAIN_FAILING,
    VOICE_DOMAIN_OUTAGE,
    VOICE_FALLBACK,
    in_shadow,
    may_run,
)
from apps.api.ops.maintenance import read_open_window
from apps.api.reliability.engine_actions import check_agent_actions
from apps.api.reliability.service import read_dead_letter_queue, replay_dead_letters
from apps.workers import healer_watch, mistake_fix, own_loop_heal, voice_fallback
from apps.workers.fleet_walk import WalkBudget, WalkCursor, resumed_walk, rotating_page

log = get_logger(__name__)

#: When the scorer runs: two minutes after each fifteen-minute window closes, on minutes
#: no other fleet-wide walk uses (`tests/job_registration_test.py`).
SCORE_MINUTES: Final = frozenset({1, 16, 32, 47})
#: How many due incidents one `run_healer` tick advances.
INCIDENT_BATCH: Final = 20
#: How many tenants' notices one tick delivers.
NOTICE_BATCH: Final = 25
#: How long a client notice that reached nobody is retried, once a tick, before it is
#: recorded as undelivered.
NOTICE_RETRY_WINDOW: Final = timedelta(minutes=30)
#: How far back a new page alarm is still worth a WhatsApp.
PAGE_FRESHNESS: Final = timedelta(hours=1)
#: The scorer opens an engine's outage incident when this many clients' lines on it break at
#: once.
OUTAGE_TENANTS: Final = 3
#: Or when that engine failed this many requests in `OUTAGE_WINDOW_MIN` minutes.
OUTAGE_ENGINE_FAILURES: Final = 2 * SPIKE_THRESHOLD
OUTAGE_WINDOW_MIN: Final = 10
#: An engine that has answered without errors this long is considered back.
QUIET_MINUTES: Final = 15
#: How long a restored line is watched before its incident closes.
PROBATION: Final = timedelta(hours=2)
#: A held line is not given back sooner than this, however clean the checks look.
MIN_HOLD: Final = timedelta(minutes=30)
#: How often an escalated incident is looked at again.
ESCALATED_RECHECK_S: Final = 6 * 60 * 60
#: How long an incident with no calls since its repair waits before closing as quiet.
QUIET_CLOSE: Final = timedelta(hours=2)

#: The alarm codes the scorer raises itself; their incidents are opened by the scorer
#: with the agent they are about, never from the alarm episode, which names only one.
SELF_OPENED: Final = frozenset(
    {
        AGENT_HEALTH_DEGRADED,
        AGENT_LINE_BROKEN,
        ENGINE_PLATFORM_OUTAGE,
        CALL_MISTAKE_SEEN,
        AGENT_VOICE_FAILED,
        AGENT_SILENT_CALL,
        AGENT_REPEAT_HANGUPS,
        VOICE_DOMAIN_FAILING,
    }
)


def _now() -> datetime:
    return datetime.now(UTC)


async def _record(**kwargs: Any) -> None:
    async with untenanted_session() as session:
        await ledger.record(session, **kwargs)


# --- the absorbed repair sweeps -------------------------------------------------------


def healer_sweep(fn: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
    """Run a repair sweep as its playbook: skipped under a kill switch, ledgered either way.

    `functools.wraps` keeps the arq job name, which is the sweep's own."""
    playbook = PLAYBOOK_BY_JOB[fn.__name__]

    @functools.wraps(fn)
    async def wrapper(ctx: dict[str, Any], *args: Any, **kwargs: Any) -> str:
        if not may_run(playbook.key):
            await _record(
                playbook=playbook.key,
                step="schedule",
                outcome="skipped",
                detail="paused by a kill switch",
            )
            return "skipped:healer_paused"
        try:
            result = await fn(ctx, *args, **kwargs)
        except Exception as exc:
            await _record(
                playbook=playbook.key,
                step="schedule",
                outcome="failed",
                attempt=job_try(ctx),
                detail=ledger.failure(exc),
            )
            raise
        await _record(
            playbook=playbook.key,
            step="schedule",
            outcome="ok",
            attempt=job_try(ctx),
            detail=str(result)[:200],
        )
        return result

    # Read by `tests/healer_registry_test.py`: `functools.wraps` copies it outward through
    # `traced_job`, so the scheduled coroutine itself says which playbook it runs as.
    wrapper.healer_playbook = playbook.key  # type: ignore[attr-defined]
    return wrapper


# --- detection: alarms ------------------------------------------------------------------


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


async def _open_from_alarms(tally: Counter[str]) -> None:
    codes = sorted(set(PLAYBOOK_BY_TRIGGER) - SELF_OPENED)
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT code, ids, last_seen_at FROM platform_alerts WHERE cleared_at IS NULL "
                    "AND code = ANY(CAST(:codes AS text[]))"
                ),
                {"codes": codes},
            )
        ).all()
        for code, ids, last_seen_at in rows:
            playbook = PLAYBOOK_BY_TRIGGER[str(code)]
            tenant = (
                _uuid((ids or {}).get("tenant_id")) if playbook.blast_radius == "tenant" else None
            )
            key = incidents.dedupe_key(playbook.key, code, tenant)
            if await incidents.resolved_since(session, key, last_seen_at):
                # Closed after the alarm's last occurrence: the episode is still waiting out
                # its quiet hour, and reopening would repeat a repair that already worked.
                tally["already_resolved"] += 1
                continue
            _, opened = await incidents.open_incident(
                session,
                key=key,
                playbook=playbook.key,
                trigger_code=str(code),
                scope="tenant" if tenant else "platform",
                tenant_id=tenant,
                seen_at=last_seen_at,
            )
            tally["opened"] += int(opened)


# --- detection: real calls -------------------------------------------------------------


async def score_agent_health(ctx: dict[str, Any]) -> str:
    """Score the two most recent closed windows for every client, then judge each agent.

    The previous window is scored again because a call's row can land minutes after it
    ended; the upsert makes the second pass correct the first."""
    now = _now()
    latest = health.window_start(now) - health.WINDOW
    tally: Counter[str] = Counter()
    async with admin_session() as directory:
        tenants = [
            UUID(str(r[0]))
            for r in (
                await directory.execute(
                    text("SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id")
                )
            ).all()
        ]
    broken_tenants: dict[str, set[UUID]] = {}
    fleet = _FleetFindings()
    # Budgeted and resumed (`fleet_walk`): past `job_timeout` arq cancels the tick and never
    # retries it, so the newest accounts' agents would never be scored. A cut-short pass
    # skips the fleet-wide judgments below, because a partial fleet reads as a quiet one and
    # would close an open voice-domain incident that is still burning elsewhere.
    budget = WalkBudget()
    async for tenant_id in resumed_walk("agent_health", tenants, budget):
        try:
            scored = await _score_tenant(tenant_id, latest=latest, now=now, tally=tally)
        except Exception as exc:
            tally["tenant_failed"] += 1
            log.warning(
                "healer_score_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
            continue
        for verdict in scored.verdicts:
            for engine in scored.broken_engines.get(verdict.agent_id, ()):
                broken_tenants.setdefault(engine, set()).add(tenant_id)
            await _open_for_verdict(tenant_id, verdict, tally)
        await _act_on_calls(tenant_id, scored, tally)
        fleet.take(tenant_id, scored)
    if budget.exhausted:
        tally["walk_truncated"] += 1
        alert(
            "WORKER_STALL",
            "agent_health_truncated",
            detail=(
                "the agent health scorer did not reach every account inside its time budget; "
                "the next pass resumes after the last one reached, and the fleet-wide voice "
                "domain and objective judgments wait for a pass that reaches them all"
            ),
        )
        await _detect_outage(broken_tenants, tally)
    else:
        await _detect_outage(broken_tenants, tally, fleet=fleet)
        _judge_objective(fleet.objective, tally)
    return json.dumps(dict(tally), sort_keys=True)


@dataclass
class _TenantScore:
    verdicts: list[health.Verdict]
    silent: list[tuple[UUID, datetime]]
    ring_backs: dict[UUID, healer_watch.RingBacks]
    failing_in_domain_window: dict[UUID, str]
    failing_in_page_window: dict[UUID, str]
    objective: healer_watch.ObjectiveCounts
    drops: list[healer_watch.PublishDrop]
    #: The engines each broken agent's calls run on: an outage is judged per engine.
    broken_engines: dict[UUID, frozenset[str]] = field(default_factory=dict)


@dataclass
class _FleetFindings:
    """What the scorer read across every client, judged once after the walk."""

    domain: dict[tuple[UUID, UUID], str] = field(default_factory=dict)
    spread: dict[tuple[UUID, UUID], str] = field(default_factory=dict)
    objective: healer_watch.ObjectiveCounts = field(default_factory=healer_watch.ObjectiveCounts)

    def take(self, tenant_id: UUID, scored: _TenantScore) -> None:
        self.domain.update({(tenant_id, a): d for a, d in scored.failing_in_domain_window.items()})
        self.spread.update({(tenant_id, a): d for a, d in scored.failing_in_page_window.items()})
        self.objective.add(scored.objective)


async def _score_tenant(
    tenant_id: UUID, *, latest: datetime, now: datetime, tally: Counter[str]
) -> _TenantScore:
    settings = get_settings()
    async with tenant_session(tenant_id) as session:
        agents: set[UUID] = set()
        for start in (latest - health.WINDOW, latest):
            for counts in await health.count_window(session, start=start):
                await health.record_window(session, tenant_id=tenant_id, start=start, counts=counts)
                agents.add(counts.agent_id)
                tally["windows"] += 1
            tally["voice_history"] += await voices.record_window(
                session, tenant_id=tenant_id, start=start, end=start + health.WINDOW
            )
        tally["windows_pruned"] += await health.prune(session)
        tally["proposals_expired"] += await proposals.expire_stale(session)
        verdicts = [await health.verdict_for(session, agent_id=a, now=now) for a in sorted(agents)]
        silent = await healer_watch.silent_agents(
            session, start=latest - health.WINDOW, end=latest + health.WINDOW
        )
        ring_backs = await healer_watch.repeat_callers(session)
        in_domain = await healer_watch.failing_agents(
            session, minutes=settings.healer_domain_window_minutes
        )
        in_page = await healer_watch.failing_agents(
            session, minutes=settings.healer_page_repeat_minutes
        )
        objective = await healer_watch.objective_counts(session)
        drops = await healer_watch.publish_watch(session, tenant_id=tenant_id, now=now)
        broken_engines = await protection.agent_engines(
            session, [v.agent_id for v in verdicts if v.broken]
        )
    return _TenantScore(
        verdicts=verdicts,
        silent=silent,
        ring_backs=ring_backs,
        failing_in_domain_window=in_domain,
        failing_in_page_window=in_page,
        objective=objective,
        drops=drops,
        broken_engines=broken_engines,
    )


async def _act_on_calls(tenant_id: UUID, scored: _TenantScore, tally: Counter[str]) -> None:
    """The per-call checks of D-987 that act on one agent: a silent call opens the voice
    fallback, callers ringing back open a line check, a drop after a publish is told."""
    settings = get_settings()
    for agent_id, last_at in scored.silent:
        async with untenanted_session() as session:
            if await incidents.resolved_since(
                session, voice_fallback.dedupe_key(agent_id), last_at
            ):
                continue
        if await voice_fallback.on_caller_heard_failure(
            tenant_id, agent_id, trigger=AGENT_SILENT_CALL, at=last_at
        ):
            tally["opened_voice_fallback"] += 1
    for agent_id, found in scored.ring_backs.items():
        ring_backs = found.calls
        if ring_backs < settings.healer_repeat_call_count:
            continue
        line_key = incidents.dedupe_key("line_protection", agent_id)
        if await protection.outage_covers(tenant_id, agent_id):
            continue
        async with untenanted_session() as session:
            if await incidents.resolved_since(session, line_key, found.last_at):
                # A line check closed after the newest of these calls: they stay inside the
                # counting window for an hour, and would open the same check every scoring.
                continue
            _, opened = await incidents.open_incident(
                session,
                key=line_key,
                playbook="line_protection",
                trigger_code=AGENT_REPEAT_HANGUPS,
                scope="agent",
                tenant_id=tenant_id,
                agent_id=agent_id,
            )
        if opened:
            tally["opened_line_check"] += 1
            alert(
                "CORE_LOGIC",
                "agent_repeat_hangups",
                detail=f"{ring_backs} caller(s) rang this agent again within "
                f"{settings.healer_repeat_call_minutes} minutes of a short or silent call; "
                "the healer is checking its line",
                tenant_id=str(tenant_id),
                agent_id=str(agent_id),
                episode=str(agent_id),
            )
    for drop in scored.drops:
        alert(
            "CORE_LOGIC",
            "publish_watch_drop",
            detail=f"the agent's first {drop.calls} calls after its script went live scored "
            f"{drop.score} against its usual {drop.baseline}"
            + (
                "; going back to the previous script is proposed to the owner"
                if drop.proposed
                else "; no earlier script to propose"
            ),
            tenant_id=str(tenant_id),
            agent_id=str(drop.agent_id),
            episode=str(drop.agent_id),
        )
        tally["publish_drops"] += 1


def _judge_objective(counts: healer_watch.ObjectiveCounts, tally: Counter[str]) -> None:
    """Fast burn pages; slow burn is a ticket on the board (Google SRE multi-window)."""
    for burn in healer_watch.burning(counts):
        detail = (
            f"{burn.group} calls are spending the no-failure objective "
            f"{burn.rate:.1f} times too fast over {burn.calls} calls"
        )
        if burn.fast:
            alert("CORE_LOGIC", "call_objective_fast_burn", detail=detail, episode=burn.group)
        else:
            alert("CORE_LOGIC", "call_objective_slow_burn", detail=detail, episode=burn.group)
        tally[f"objective_{'fast' if burn.fast else 'slow'}_{burn.group}"] += 1


async def _open_for_verdict(tenant_id: UUID, verdict: health.Verdict, tally: Counter[str]) -> None:
    if not (verdict.broken or verdict.degraded):
        return
    code = AGENT_LINE_BROKEN if verdict.broken else AGENT_HEALTH_DEGRADED
    playbook = PLAYBOOK_BY_TRIGGER[code]
    if await protection.outage_covers(tenant_id, verdict.agent_id):
        # The outage of its engine already holds the line; one agent's incident would only
        # race it.
        return
    async with untenanted_session() as session:
        incident_id, opened = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(playbook.key, verdict.agent_id),
            playbook=playbook.key,
            trigger_code=code,
            scope="agent",
            tenant_id=tenant_id,
            agent_id=verdict.agent_id,
        )
        if opened and verdict.worst_signal:
            await session.execute(
                text("UPDATE heal_incidents SET last_outcome = :w WHERE id = :id"),
                {"w": f"signal:{verdict.worst_signal}", "id": incident_id},
            )
    if opened:
        tally[f"opened_{playbook.key}"] += 1
        ids = {"tenant_id": str(tenant_id), "agent_id": str(verdict.agent_id)}
        if verdict.broken:
            alert(
                "CORE_LOGIC",
                "agent_line_broken",
                detail="most of this agent's recent real calls failed or ended within ten seconds",
                **ids,
            )
        else:
            alert(
                "CORE_LOGIC",
                "agent_health_degraded",
                detail=(
                    "this agent's call health has been below its own baseline for "
                    f"{health.SUSTAINED_WINDOWS} windows in a row (worst: {verdict.worst_signal})"
                ),
                **ids,
            )


async def _engine_failures(minutes: int, engine: str) -> int:
    """The requests `engine` failed in the last `minutes` (`engine/health.py` counts them under
    the adapter that made each request, whichever engine is selected)."""
    async with untenanted_session() as session:
        value = (
            await session.execute(
                text(
                    "SELECT coalesce(sum(server_errors + unreachable), 0) FROM "
                    "platform_engine_health WHERE engine = :engine AND bucket_start >= "
                    "date_trunc('minute', now()) - make_interval(mins => :minutes)"
                ),
                {"engine": engine, "minutes": minutes},
            )
        ).scalar_one()
    return int(value)


async def _watched_engines(also: Iterable[str]) -> list[str]:
    """The engines an outage is judged on: the selected one, every engine an agent, line or
    campaign of ours has not been moved off (D-1097), any that failed a request inside the
    outage window, and any a broken line was found on. Selected first."""
    selected = get_settings().engine
    async with untenanted_session() as session:
        found = (
            await session.execute(
                text(
                    "SELECT engine FROM engine_agent_routes WHERE active AND left_at IS NULL "
                    "UNION SELECT engine FROM platform_engine_health WHERE bucket_start >= "
                    "date_trunc('minute', now()) - make_interval(mins => :minutes)"
                ),
                {"minutes": OUTAGE_WINDOW_MIN},
            )
        ).scalars()
        named = {str(e) for e in found}
    others = (named | set(also)) & SELECTABLE_ENGINES
    return [selected, *sorted(others - {selected})]


async def _detect_voice_domains(fleet: _FleetFindings, tally: Counter[str]) -> None:
    """One incident and one page per failure domain (our voice key, or one catalogue voice)
    with `healer_domain_agents` agents failing inside `healer_domain_window_minutes`; and
    one for failures spread over `healer_page_spread_agents` agents of any voice inside
    `healer_page_repeat_minutes` (domain `spread`). An open one whose domain went quiet
    closes here: the scorer is what can see it."""
    settings = get_settings()
    failing = healer_watch.failing_domains(fleet.domain, at_least=settings.healer_domain_agents)
    if len(fleet.spread) >= settings.healer_page_spread_agents and not failing:
        failing = {"spread": len(fleet.spread)}
    async with untenanted_session() as session:
        open_rows = (
            await session.execute(
                text(
                    "SELECT id, dedupe_key FROM heal_incidents WHERE playbook = :p "
                    "AND resolved_at IS NULL"
                ),
                {"p": VOICE_DOMAIN_OUTAGE},
            )
        ).all()
        for incident_id, key in open_rows:
            if str(key).removeprefix(f"{VOICE_DOMAIN_OUTAGE}:") not in failing:
                await session.execute(
                    text(
                        "UPDATE heal_incidents SET state = 'resolved', resolved_at = now(), "
                        "last_outcome = 'verified', updated_at = now() WHERE id = :id "
                        "AND resolved_at IS NULL"
                    ),
                    {"id": incident_id},
                )
                tally["voice_domains_cleared"] += 1
        for domain, agents in sorted(failing.items()):
            _, opened = await incidents.open_incident(
                session,
                key=incidents.dedupe_key(VOICE_DOMAIN_OUTAGE, domain),
                playbook=VOICE_DOMAIN_OUTAGE,
                trigger_code=VOICE_DOMAIN_FAILING,
                scope="platform",
            )
            if not opened:
                continue
            tally["opened_voice_domain"] += 1
            where = {
                voices.OWN_VOICE_DOMAIN: "every Studio voice (our own voice key)",
                voices.OWN_CLEAR_DOMAIN: "every Sarvam voice (our own key for them)",
                voices.OWN_GNANI_DOMAIN: "every Gnani voice (our own key for them)",
                "spread": "agents on different voices",
            }.get(domain, f"the Clear voice {domain}")
            alert(
                "CORE_LOGIC",
                "voice_domain_failing",
                detail=f"callers heard failures on {agents} agents of {where}; one incident "
                "for all of them. Each agent is moved to a backup voice under the switch "
                "breaker.",
                episode=domain,
            )


async def _detect_outage(
    broken_tenants: dict[str, set[UUID]],
    tally: Counter[str],
    *,
    fleet: _FleetFindings | None = None,
) -> None:
    """Judge each watched engine apart: one engine failing holds only the lines on it, and an
    engine still carrying agents after a switch is watched as closely as the selected one."""
    if fleet is not None:
        await _detect_voice_domains(fleet, tally)
    for engine in await _watched_engines(broken_tenants):
        await _detect_engine_outage(engine, broken_tenants.get(engine, set()), tally)


async def _detect_engine_outage(engine: str, broken: set[UUID], tally: Counter[str]) -> None:
    failures = await _engine_failures(OUTAGE_WINDOW_MIN, engine)
    if len(broken) < OUTAGE_TENANTS and failures < OUTAGE_ENGINE_FAILURES:
        return
    async with untenanted_session() as session:
        if engine in await incidents.open_outages(session):
            # Already open, possibly under the key an incident opened before outages were
            # kept per engine.
            return
        _, opened = await incidents.open_incident(
            session,
            key=incidents.outage_key(engine),
            playbook=incidents.OUTAGE_PLAYBOOK,
            trigger_code=ENGINE_PLATFORM_OUTAGE,
            scope="platform",
            component="calls",
            public_title="Calls are not connecting for some customers",
        )
    if opened:
        tally["opened_engine_outage"] += 1
        alert(
            "CORE_LOGIC",
            "engine_platform_outage",
            detail=(
                f"{len(broken)} client(s) with broken lines on this engine and {failures} failed "
                f"requests to it in {OUTAGE_WINDOW_MIN} minutes. "
                "Calls are never moved to another engine by "
                "themselves: if it will be hours, Switch engine shows whether another is ready. "
                "Every line on this engine is being protected and the status page is posted."
            ),
            engine=engine,
            episode=engine,
        )


# --- the per-minute tick ----------------------------------------------------------------


#: Consecutive failed ticks of one step before it alarms. One failed minute is a blip the
#: next tick absorbs; three in a row is a step that is not running.
STEP_FAILURES_BEFORE_ALARM: Final = 3
#: Redis counter of a step's consecutive failures; expires so a count from a long-past
#: run of failures cannot carry into a new one.
_STEP_FAILURES_KEY: Final = "whyb:healer:step-failures:{step}"
_STEP_FAILURES_TTL_S: Final = 3600


async def _count_step_failure(step: str) -> int:
    """This step's consecutive failures, including this one. When Redis cannot count, the
    answer is the threshold: a healer that cannot reach Redis either is not one to trust
    with staying quiet."""
    key = _STEP_FAILURES_KEY.format(step=step)
    try:
        redis = get_redis()
        count = int(await redis.incr(key))
        await redis.expire(key, _STEP_FAILURES_TTL_S)
    except Exception:
        log.warning("healer_step_failure_uncounted", extra={"step": step})
        return STEP_FAILURES_BEFORE_ALARM
    return count


async def _clear_step_failures(step: str) -> None:
    try:
        await get_redis().delete(_STEP_FAILURES_KEY.format(step=step))
    except Exception:
        log.warning("healer_step_failure_unreset", extra={"step": step})


async def run_healer(ctx: dict[str, Any]) -> str:
    tally: Counter[str] = Counter()
    for step in (
        _open_from_alarms,
        _wake_changed,
        _advance_due,
        _page_founder,
        _deliver_client_notices,
        _summarize_resolved,
    ):
        try:
            await step(tally)
        except Exception as exc:
            tally[f"{step.__name__}_failed"] += 1
            log.warning(
                "healer_step_failed", extra={"step": step.__name__, "error": type(exc).__name__}
            )
            # The step's exception is swallowed so the other three still run, which also
            # keeps it from arq's terminal alerter: without this a step failing every
            # minute — `_page_founder` included — was a warning line and nothing else.
            if await _count_step_failure(step.__name__) >= STEP_FAILURES_BEFORE_ALARM:
                alert(
                    "CORE_LOGIC",
                    "healer_step_failing",
                    detail=(
                        f"the healer's {step.__name__.lstrip('_')} step has failed "
                        f"{STEP_FAILURES_BEFORE_ALARM} or more ticks in a row "
                        f"({type(exc).__name__})"
                    ),
                    episode=step.__name__.lstrip("_"),
                )
        else:
            await _clear_step_failures(step.__name__)
    return json.dumps(dict(tally), sort_keys=True)


async def _advance_due(tally: Counter[str]) -> None:
    async with untenanted_session() as session:
        due = await incidents.claim_due(session, limit=INCIDENT_BATCH)
        acted = await healer_watch.actions_recent(session) if due else 0
        window = await read_open_window(session) if due else None
    # A draining or active window has every answering agent speaking the maintenance message
    # and refuses every publish (`agents/service`): a repair would either hold the line over
    # that message or fail its publish and page a person for a refusal that is by design.
    in_maintenance = window is not None and window.state in ("draining", "active")
    tripped = acted > get_settings().healer_action_breaker_count
    if tripped:
        alert(
            "CORE_LOGIC",
            "healer_action_breaker",
            detail=f"{acted} automatic actions in {get_settings().healer_action_breaker_minutes} "
            "minutes across every playbook: every automatic repair is stopped until fewer run",
        )
    for incident in due:
        playbook = PLAYBOOK_BY_KEY.get(incident.playbook)
        if playbook is None:
            continue
        if playbook.automatic and not may_run(playbook.key):
            await _paused(incident)
            tally["paused"] += 1
            continue
        if tripped and playbook.automatic and playbook.pausable:
            await _paused(incident, why="stopped by the action breaker")
            tally["breaker"] += 1
            continue
        if in_maintenance and playbook.automatic and playbook.pausable:
            await _paused(incident, why="held for the maintenance window")
            tally["maintenance"] += 1
            continue
        if (
            playbook.key not in (VOICE_FALLBACK, CALL_MISTAKE_FIX)
            and in_shadow(playbook.key)
            and incident.state == "open"
        ):
            # These two write their own dry run: the voice it would move to, the lines it
            # would have rewritten, each settling the row the owner's screen reads.
            await _record(
                playbook=playbook.key,
                step="act",
                outcome="shadow",
                incident_id=incident.id,
                tenant_id=incident.tenant_id,
                agent_id=incident.agent_id,
                alarm_code=incident.trigger_code,
                detail=f"dry run: would {playbook.action}"[:400],
            )
            await _advance(incident, state="resolved", next_in_s=None, outcome="shadow")
            tally["shadow"] += 1
            continue
        step = _STEPS.get(playbook.key, _escalate_only)
        try:
            if await _close_what_cannot_happen(incident):
                tally["closed"] += 1
                continue
            await step(incident)
            tally[f"advanced_{playbook.key}"] += 1
        except Exception as exc:
            tally["step_failed"] += 1
            await _record_change(incident, step="act", outcome="failed", detail=ledger.failure(exc))
    await _tell_overdue([incident.id for incident in due], tally)


# --- closing, waiting and telling (D-1135) ---------------------------------------------------


_GONE_WORDS: Final[dict[incidents.ClosedReason, str]] = {
    "agent_gone": "the agent was archived or deleted",
    "client_closed": "the client's account is closed",
}
_RETIRED_WORDS: Final = "every call behind it ran on a voice engine no longer in use"


async def _close_what_cannot_happen(incident: Incident) -> bool:
    """Close an incident whose agent or client is gone, or a line or health one known only from
    calls of a retired engine, giving back whatever it holds. False when it can still happen;
    True also when the line cannot be given back until the engine's keys are saved. A platform
    incident is closed by what opened it."""
    if incident.scope == "platform":
        return False
    reason: incidents.ClosedReason | None
    if incident.tenant_id is None:
        # The client's row was deleted, and with it every row this incident could hold.
        reason = "client_closed"
    else:
        async with tenant_session(incident.tenant_id) as session:
            reason = await relevance.gone(session, incident)
            if (
                reason is None
                and incident.playbook in ("line_protection", "agent_repair")
                and await relevance.only_retired_calls(session, incident)
            ):
                reason = "retired_engine"
    if reason is None:
        return False
    why = _GONE_WORDS.get(reason, _RETIRED_WORDS)
    if incident.tenant_id is not None:
        if incident.playbook == CALL_MISTAKE_FIX:
            await mistake_fix.close_gone(incident, reason, why=why)
            return True
        if incident.agent_id is not None and incident.playbook == "line_protection":
            # A gone agent or a closed client is never published again; an agent that has moved
            # to the engine in use gets its line back with a publish there.
            publish = reason == "retired_engine"
            if publish and await _waits_for_keys(incident):
                return True
            await _give_back(incident.tenant_id, incident.id, incident.agent_id, publish=publish)
        async with tenant_session(incident.tenant_id) as session:
            await protection.resolve_client_rows(session, incident_id=incident.id)
            if incident.playbook == VOICE_FALLBACK:
                # Left `switched`, the row would count as a switch in progress for ever.
                await session.execute(
                    text(
                        "UPDATE agent_voice_switches SET state = 'stood_down', settled_at = now(), "
                        "updated_at = now() WHERE incident_id = :i AND state = 'switched'"
                    ),
                    {"i": incident.id},
                )
    async with untenanted_session() as session:
        await incidents.close(session, incident.id, reason=reason, why=why)
    return True


async def _live_engines(tenant_id: UUID, agent_id: UUID) -> frozenset[str]:
    """The engines we can still reach that hold a copy of this agent, its lines' or its
    campaigns'. Empty for an agent not live on any."""
    selected = get_settings().engine
    found = (
        engine_of_handle(ref, selected=selected) for ref in await _agent_refs(tenant_id, agent_id)
    )
    return frozenset(engine for engine in found if engine is not None)


async def _waits_for_keys(incident: Incident) -> bool:
    """Park the incident when an engine holding the agent has no keys saved: nothing can be
    read back from it or published to it until they are."""
    assert incident.tenant_id is not None and incident.agent_id is not None
    for engine in await _live_engines(incident.tenant_id, incident.agent_id):
        with acting_on(engine):
            ready = engine_named(acting_engine_name()).holds_credentials()
        if not ready:
            await _wait_for(incident, "engine_keys")
            return True
    return False


async def _wait_for(incident: Incident, waiting_for: incidents.WaitingFor) -> None:
    async with untenanted_session() as session:
        await incidents.wait_for(
            session,
            incident.id,
            waiting_for=waiting_for,
            state="mitigated" if incident.state == "escalated" else None,
        )


async def _give_back(
    tenant_id: UUID, incident_id: UUID, agent_id: UUID, *, publish: bool = True
) -> protection.Restored:
    """Give one agent's line back. With a copy on an engine we can reach that is a verified
    publish (`protection.restore_agent`). With none there is nothing to publish to and no call
    reaches the agent, so all a hold still does is silence its first publish on the engine in
    use: the hold is lifted from our own records, and that publish goes live and is read back
    as any other. Campaigns it paused then stay paused for the owner to start: nothing could
    ring for them now, and they must not begin calling on the day the agent goes live."""
    publish = publish and bool(await _live_engines(tenant_id, agent_id))
    async with tenant_session(tenant_id) as session:
        if publish:
            return await protection.restore_agent(
                session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
            )
        await carrier_forwards.restore_own_numbers(session, tenant_id=tenant_id, agent_id=agent_id)
        lifted = await session.execute(
            text(
                "UPDATE agents SET inbound_silenced_at = NULL, inbound_silence_reason = NULL, "
                "updated_at = now() WHERE id = :a AND inbound_silence_reason = :healer"
            ),
            {"a": agent_id, "healer": INBOUND_SILENCE_HEALER},
        )
        await session.execute(
            text(
                "UPDATE campaigns SET paused_by_heal_id = NULL, updated_at = now() "
                "WHERE paused_by_heal_id = :i AND agent_id = :a"
            ),
            {"i": incident_id, "a": agent_id},
        )
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET state = 'resolved', resolved_at = now(), "
                "updated_at = now() WHERE incident_id = :i AND agent_id = :a AND state = 'open'"
            ),
            {"i": incident_id, "a": agent_id},
        )
    return protection.Restored(
        lifted=bool(getattr(lifted, "rowcount", 0)),
        campaigns_resumed=0,
        requeued=0,
        missed_calls=0,
    )


#: How many clients' waiting incidents one tick asks about.
WAKE_BATCH: Final = 25
#: The least time between two looks a change brings forward: a running campaign's row changes
#: with every call it makes.
WAKE_SPACING: Final = timedelta(minutes=5)
WAKE_WALK: Final = "healer-waiting"
#: A waiting incident, or a mistake handed to a person, that no tick holds a lease on.
_PARKED_SQL: Final = (
    "i.resolved_at IS NULL AND i.next_attempt_at > now() + make_interval(secs => :lease) "
    "AND i.updated_at < now() - make_interval(secs => :spacing) "
    "AND (i.waiting_for IS NOT NULL OR (i.state = 'escalated' AND i.playbook = :mistakes))"
)
_WAKE_TENANTS = text(
    f"SELECT DISTINCT i.tenant_id FROM heal_incidents i WHERE {_PARKED_SQL} "
    "AND i.tenant_id IS NOT NULL AND (CAST(:after AS uuid) IS NULL "
    "OR i.tenant_id > CAST(:after AS uuid)) ORDER BY i.tenant_id LIMIT :n"
)
#: Due now when the agent, one of its lines or one of its campaigns changed since the last look.
_WAKE_CHANGED = text(
    f"UPDATE heal_incidents i SET next_attempt_at = now() WHERE i.tenant_id = :t AND {_PARKED_SQL} "
    "AND (NOT EXISTS (SELECT 1 FROM agents a WHERE a.id = i.agent_id AND a.deleted_at IS NULL "
    "AND a.updated_at <= i.updated_at) "
    "OR EXISTS (SELECT 1 FROM inbound_lines l WHERE l.agent_id = i.agent_id "
    "AND GREATEST(l.updated_at, l.engine_agent_at, l.published_at) > i.updated_at) "
    "OR EXISTS (SELECT 1 FROM campaigns g WHERE g.agent_id = i.agent_id "
    "AND GREATEST(g.updated_at, g.engine_agent_at) > i.updated_at))"
)
#: Due now when a console setting or a key was saved since the last look.
_WAKE_SETTINGS = text(
    f"UPDATE heal_incidents i SET next_attempt_at = now() WHERE {_PARKED_SQL} "
    "AND i.waiting_for IN ('engine_keys', 'carrier_keys', 'agent_not_live') "
    "AND i.updated_at < GREATEST((SELECT max(updated_at) FROM platform_settings), "
    "(SELECT max(created_at) FROM platform_secrets))"
)
_WAITS_ON_ALLOWANCE = text(
    f"SELECT 1 FROM heal_incidents i WHERE i.tenant_id = :t AND {_PARKED_SQL} "
    "AND i.waiting_for = 'client_allowance' LIMIT 1"
)
_WAKE_ALLOWANCE = text(
    f"UPDATE heal_incidents i SET next_attempt_at = now() WHERE i.tenant_id = :t AND {_PARKED_SQL} "
    "AND i.waiting_for = 'client_allowance'"
)


def _parked_params() -> dict[str, object]:
    return {
        "lease": incidents.CLAIM_LEASE_S,
        "spacing": int(WAKE_SPACING.total_seconds()),
        "mistakes": CALL_MISTAKE_FIX,
    }


async def _wake_tenants(after: str | None, limit: int) -> list[UUID]:
    async with untenanted_session() as session:
        rows = await session.execute(
            _WAKE_TENANTS, {**_parked_params(), "after": after, "n": limit}
        )
        return [UUID(str(r[0])) for r in rows.all()]


async def _wake_changed(tally: Counter[str]) -> None:
    """Bring forward the look at each parked incident whose agent, script, AI allowance or
    setting has changed since the last one. Our own rows only: no vendor is asked."""
    woken = 0
    async with untenanted_session() as session:
        result = await session.execute(_WAKE_SETTINGS, _parked_params())
        woken += int(getattr(result, "rowcount", 0) or 0)
    cursor = WalkCursor(WAKE_WALK)
    for tenant_id in await rotating_page(WAKE_WALK, _wake_tenants, limit=WAKE_BATCH):
        async with tenant_session(tenant_id) as session:
            params = {**_parked_params(), "t": tenant_id}
            result = await session.execute(_WAKE_CHANGED, params)
            woken += int(getattr(result, "rowcount", 0) or 0)
            if (await session.execute(_WAITS_ON_ALLOWANCE, params)).first() is not None:
                quota = await read_ai_quota(session, tenant_id=tenant_id)
                if not (quota.at_ceiling or quota.platform_paused):
                    result = await session.execute(_WAKE_ALLOWANCE, params)
                    woken += int(getattr(result, "rowcount", 0) or 0)
        await cursor.reached(tenant_id)
    if woken:
        tally["woken"] += woken


#: The ledger steps that move an incident on. A look that only found it waiting is not one.
_PROGRESS_STEPS: Final = ("act", "verify", "undo", "protect", "restore", "propose", "decide")
#: Incidents this tick looked at, still open, with no progress for `healer_overdue_hours` and
#: never told of. One handed to a person was emailed then, except a call mistake, whose own
#: alarm only reaches the board.
_OVERDUE = text(
    "SELECT i.id, i.playbook, i.waiting_for, i.state, i.tenant_id, i.agent_id "
    "FROM heal_incidents i WHERE i.id = ANY(CAST(:ids AS uuid[])) AND i.resolved_at IS NULL "
    "AND (i.state <> 'escalated' OR i.playbook = :mistakes) "
    "AND COALESCE((SELECT max(h.at) FROM heal_actions h WHERE h.incident_id = i.id "
    "AND h.outcome = 'ok' AND h.step = ANY(CAST(:steps AS text[]))), i.opened_at) "
    "< now() - make_interval(hours => :hours) "
    "AND NOT EXISTS (SELECT 1 FROM heal_actions n WHERE n.incident_id = i.id "
    "AND n.step = 'notify') ORDER BY i.opened_at, i.id"
)


def _overdue_words(playbook: str, waiting_for: str | None, state: str) -> str:
    title = PLAYBOOK_BY_KEY[playbook].title
    if waiting_for is not None:
        return f"{title}: waiting for {incidents.WAITING_WORDS[waiting_for]}"
    if state == "escalated":
        return f"{title}: waiting for you"
    return f"{title}: still being checked, with no change"


async def _tell_overdue(looked_at: list[UUID], tally: Counter[str]) -> None:
    """One email for the problems open past `healer_overdue_hours` without progress, saying
    what each waits for; each is told of once. Only those this tick has just looked at, so one
    that could be closed or moved on already was."""
    hours = get_settings().healer_overdue_hours
    async with untenanted_session() as session:
        rows = [
            row
            for row in (
                await session.execute(
                    _OVERDUE,
                    {
                        "ids": [str(i) for i in looked_at],
                        "mistakes": CALL_MISTAKE_FIX,
                        "steps": list(_PROGRESS_STEPS),
                        "hours": hours,
                    },
                )
            ).all()
            if (playbook := PLAYBOOK_BY_KEY.get(str(row[1]))) is not None and playbook.automatic
        ]
        if not rows:
            return
        words = Counter(_overdue_words(str(r[1]), r[2], str(r[3])) for r in rows)
        for incident_id, key, waiting_for, state, tenant_id, agent_id in rows:
            await ledger.record(
                session,
                playbook=str(key),
                step="notify",
                outcome="ok",
                incident_id=incident_id,
                tenant_id=tenant_id,
                agent_id=agent_id,
                detail=f"open over {hours} h; {_overdue_words(str(key), waiting_for, state)}",
            )
    # After the rows are committed: a tick that failed to write them would email again.
    alert(
        "CORE_LOGIC",
        "healer_overdue",
        detail=f"{len(rows)} problem(s) open over {hours} hours without progress. "
        + "; ".join(f"{n} x {line}" for line, n in sorted(words.items()))
        + ". They are on Ops, Auto-healer.",
        # The oldest names the episode, so a later problem is a new email and not a repeat.
        episode=incidents.short_ref(rows[0][0]),
    )
    tally["overdue"] += len(rows)


async def _advance(
    incident: Incident,
    *,
    state: incidents.State,
    next_in_s: int | None,
    outcome: str | None = None,
    attempted: bool = False,
) -> bool:
    async with untenanted_session() as session:
        return await incidents.advance(
            session,
            incident,
            state=state,
            next_in_s=next_in_s,
            outcome=outcome,
            attempted=attempted,
        )


async def _newest_row_is(incident_id: UUID, step: str, outcome: str, detail: str) -> bool:
    """Whether this incident's newest ledger row already says this."""
    async with untenanted_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT step, outcome, detail FROM heal_actions WHERE incident_id = :iid "
                    "ORDER BY at DESC, id DESC LIMIT 1"
                ),
                {"iid": incident_id},
            )
        ).first()
    return row is not None and tuple(row) == (step, outcome, detail)


async def _record_change(
    incident: Incident, *, step: ledger.Step, outcome: ledger.Outcome, detail: str
) -> None:
    """A ledger row for a look that may repeat: written once, until something else is."""
    if await _newest_row_is(incident.id, step, outcome, detail[:MAX_ACTION_DETAIL]):
        return
    await _record(
        playbook=incident.playbook,
        step=step,
        outcome=outcome,
        incident_id=incident.id,
        attempt=incident.attempts,
        tenant_id=incident.tenant_id,
        agent_id=incident.agent_id,
        alarm_code=incident.trigger_code,
        detail=detail,
    )


async def _paused(incident: Incident, *, why: str = "paused by a kill switch") -> None:
    """Hold the incident where it is until the switch or breaker lets it run. Its last
    outcome is left as the playbook wrote it, because the playbook resumes from it: line
    protection branches on `held:…` and `probation`, the outage on `restoring`, and a pause
    written over one left a held line with no step that gives it back."""
    await _record_change(incident, step="act", outcome="skipped", detail=why)
    async with untenanted_session() as session:
        await incidents.advance(
            session,
            incident,
            state=incident.state,  # type: ignore[arg-type]
            next_in_s=300,
            waiting_for=incident.waiting_for,
        )


async def _escalate(incident: Incident, *, why: str, recheck_s: int = ESCALATED_RECHECK_S) -> None:
    alert(
        "WORKER_TERMINAL",
        "healer_needs_person",
        detail=f"playbook={incident.playbook}: {why}",
        incident_id=str(incident.id),
        tenant_id=str(incident.tenant_id) if incident.tenant_id else "",
        agent_id=str(incident.agent_id) if incident.agent_id else "",
    )
    await _record(
        playbook=incident.playbook,
        step="escalate",
        outcome="ok",
        incident_id=incident.id,
        attempt=incident.attempts,
        tenant_id=incident.tenant_id,
        agent_id=incident.agent_id,
        alarm_code=incident.trigger_code,
        detail=why,
    )
    await _advance(incident, state="escalated", next_in_s=recheck_s, outcome="escalated")


async def _escalate_only(incident: Incident) -> None:
    """A playbook the healer must not act on and has no evidence for: page once, wait for a
    person."""
    if incident.state == "open":
        await _escalate(incident, why="the healer does not act on this; a person must")
    else:
        await _advance(incident, state="escalated", next_in_s=ESCALATED_RECHECK_S)


async def _wait_for_person(incident: Incident) -> None:
    """Closed by a person or by the watch that opened it: nothing to do and nobody to page."""
    await _advance(incident, state=incident.state, next_in_s=ESCALATED_RECHECK_S)  # type: ignore[arg-type]


# --- generic act / verify playbooks ---------------------------------------------------------

Act = Callable[[Incident], Awaitable[str]]
Verify = Callable[[Incident], Awaitable[bool]]


def _generic(act: Act, verify: Verify) -> Callable[[Incident], Awaitable[None]]:
    async def step(incident: Incident) -> None:
        playbook = PLAYBOOK_BY_KEY[incident.playbook]
        if incident.state == "open":
            await _act(incident, act)
            return
        ok = await verify(incident)
        if ok or incident.state != "escalated":
            # An escalated incident is re-checked every cooldown; only the check that
            # clears it is worth a ledger row.
            await _record(
                playbook=playbook.key,
                step="verify",
                outcome="ok" if ok else "failed",
                incident_id=incident.id,
                attempt=incident.attempts,
                tenant_id=incident.tenant_id,
                alarm_code=incident.trigger_code,
            )
        if ok:
            await _advance(incident, state="resolved", next_in_s=None, outcome="verified")
        elif incident.state == "mitigated" and incident.attempts < playbook.max_attempts:
            await _act(incident, act)
        elif incident.state == "mitigated":
            await _escalate(
                incident,
                why=f"{incident.attempts} repair(s) did not clear it",
                recheck_s=playbook.cooldown_s,
            )
        else:
            await _advance(incident, state="escalated", next_in_s=playbook.cooldown_s)

    return step


async def _act(incident: Incident, act: Act) -> None:
    playbook = PLAYBOOK_BY_KEY[incident.playbook]
    try:
        detail = await act(incident)
        outcome = "ok"
    except Exception as exc:
        detail, outcome = ledger.failure(exc), "failed"
    await _record(
        playbook=playbook.key,
        step="act",
        outcome=outcome,
        incident_id=incident.id,
        attempt=incident.attempts + 1,
        tenant_id=incident.tenant_id,
        alarm_code=incident.trigger_code,
        detail=detail,
    )
    await _advance(
        incident,
        state="mitigated",
        next_in_s=playbook.cooldown_s,
        outcome="acted" if outcome == "ok" else "act_failed",
        attempted=True,
    )


async def _act_replay(incident: Incident) -> str:
    replayed = 0
    async with untenanted_session() as session:
        queue = await read_dead_letter_queue(session)
        for job in queue.by_job:
            replayed += await replay_dead_letters(session, job=job.job)
    return f"replayed={replayed}"


async def _verify_dlq_empty(incident: Incident) -> bool:
    async with untenanted_session() as session:
        return (await read_dead_letter_queue(session)).depth == 0


# --- agent playbooks ------------------------------------------------------------------------


#: Every engine agent a caller of this agent reaches or is called by: its own while it holds
#: one, its live inbound lines' (D-997) and its running or paused campaigns' (D-1003). An
#: agent that holds none of its own (D-1019) is repaired through these alone.
_AGENT_HOLDER_REFS_SQL = (
    "SELECT a.engine_agent_ref FROM agents a WHERE a.id = :aid AND a.deleted_at IS NULL "
    "AND a.engine_agent_ref IS NOT NULL UNION ALL "
    "SELECT l.engine_agent_ref FROM inbound_lines l JOIN agents a ON a.id = l.agent_id "
    "WHERE l.agent_id = :aid AND a.deleted_at IS NULL AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL AND l.engine_agent_ref IS NOT NULL UNION ALL "
    "SELECT g.engine_agent_ref FROM campaigns g JOIN agents a ON a.id = g.agent_id "
    "WHERE g.agent_id = :aid AND a.deleted_at IS NULL AND g.archived_at IS NULL "
    "AND g.engine_agent_ref IS NOT NULL AND g.status = ANY(:holding)"
)


async def _agent_refs(tenant_id: UUID, agent_id: UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(_AGENT_HOLDER_REFS_SQL),
            {"aid": agent_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
        )
        return list(dict.fromkeys(str(ref) for ref in rows.scalars()))


async def repair_agent_plumbing(tenant_id: UUID, agent_id: UUID) -> str:
    """Re-check and repair the parts of one agent that our own records decide, on each
    engine agent that holds it: its call settings and its in-call actions. Never its script.
    An engine agent of a retired engine (C2) is left alone."""
    refs = await _agent_refs(tenant_id, agent_id)
    if not refs:
        return "not_published"
    outcomes: list[str] = []
    for ref in refs:
        if engine_for(ref) is None:
            continue
        with acting_for(ref):
            engine = acting_engine_name()
            checked = await check_agent_settings(
                tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=ref
            )
            actions = await check_agent_actions(
                tenant_id=tenant_id, engine=engine, engine_agent_ref=ref
            )
        settings_outcome = (
            "unchecked" if checked is None else ("repaired" if checked.repaired else "clean")
        )
        outcomes.append(f"settings={settings_outcome} actions={actions}")
    return "; ".join(outcomes) or "not_published"


async def _read_back_fault(tenant_id: UUID, agent_id: UUID) -> str | None:
    """Why the agent's live copies cannot be vouched for, or None when each one reads back:
    its own and those of its lines and campaigns, which answer for an agent that holds none
    (D-1019). A copy that cannot be read counts as a fault, which keeps the line held."""
    for ref in await _agent_refs(tenant_id, agent_id):
        if engine_for(ref) is None:
            continue
        try:
            with acting_for(ref):
                drift = await engine_drift_for(
                    tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=ref
                )
        except Exception as exc:
            log.warning(
                "healer_verify_read_failed",
                extra={"agent_id": str(agent_id), "error": type(exc).__name__},
            )
            return f"a copy could not be read ({ledger.failure(exc)})"
        if drift.state in ("unreachable", "unreadable"):
            return f"a copy is {drift.state}"
        if drift.truthful_answer_applied is False:
            return "a copy lost its truthful-answer rule"
    return None


async def _agent_repair(incident: Incident) -> None:
    assert incident.tenant_id is not None and incident.agent_id is not None
    tenant_id, agent_id = incident.tenant_id, incident.agent_id
    playbook = PLAYBOOK_BY_KEY[incident.playbook]
    if not await _live_engines(tenant_id, agent_id):
        await _wait_for(incident, "agent_not_live")
        return
    if await _waits_for_keys(incident):
        return
    if incident.state == "open":
        detail = await repair_agent_plumbing(tenant_id, agent_id)
        signal = (incident.last_outcome or "").removeprefix("signal:") or None
        async with tenant_session(tenant_id) as session:
            await protection.client_incident(
                session,
                tenant_id=tenant_id,
                incident_id=incident.id,
                agent_id=agent_id,
                kind="agent_unwell",
            )
            made = await proposals.propose_for(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                incident_id=incident.id,
                worst_signal=signal,
                since=incident.opened_at,
            )
            if made:
                await session.execute(
                    text(
                        "UPDATE heal_client_incidents SET must_act = true, updated_at = now() "
                        "WHERE incident_id = :iid AND agent_id = :aid"
                    ),
                    {"iid": incident.id, "aid": agent_id},
                )
                await ledger.record(
                    session,
                    playbook=playbook.key,
                    step="propose",
                    outcome="ok",
                    incident_id=incident.id,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    detail=",".join(made),
                )
            await ledger.record(
                session,
                playbook=playbook.key,
                step="act",
                outcome="ok",
                incident_id=incident.id,
                attempt=1,
                tenant_id=tenant_id,
                agent_id=agent_id,
                alarm_code=incident.trigger_code,
                detail=detail,
            )
        await _advance(
            incident,
            state="mitigated",
            next_in_s=playbook.cooldown_s,
            outcome="repaired",
            attempted=True,
        )
        return
    async with tenant_session(tenant_id) as session:
        verdict = await health.verdict_for(session, agent_id=agent_id, now=_now())
    if not verdict.degraded:
        async with tenant_session(tenant_id) as session:
            await protection.resolve_client_rows(session, incident_id=incident.id)
        await _record(
            playbook=playbook.key,
            step="verify",
            outcome="ok",
            incident_id=incident.id,
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
        await _advance(incident, state="resolved", next_in_s=None, outcome="verified")
        return
    if incident.state == "mitigated" and incident.attempts < playbook.max_attempts:
        detail = await repair_agent_plumbing(tenant_id, agent_id)
        await _record(
            playbook=playbook.key,
            step="act",
            outcome="ok",
            incident_id=incident.id,
            attempt=incident.attempts + 1,
            tenant_id=tenant_id,
            agent_id=agent_id,
            detail=detail,
        )
        await _advance(incident, state="mitigated", next_in_s=playbook.cooldown_s, attempted=True)
    elif incident.state == "mitigated":
        await _escalate(
            incident,
            why="the agent is still below its baseline after repairs",
            recheck_s=playbook.cooldown_s,
        )
    else:
        await _advance(incident, state="escalated", next_in_s=playbook.cooldown_s)


async def _last_step_at(incident_id: UUID, step: str) -> datetime | None:
    async with untenanted_session() as session:
        value = (
            await session.execute(
                text(
                    "SELECT max(at) FROM heal_actions WHERE incident_id = :iid AND step = :step "
                    "AND outcome = 'ok'"
                ),
                {"iid": incident_id, "step": step},
            )
        ).scalar_one()
    return value if isinstance(value, datetime) else None


async def _hold(incident: Incident, *, forward: bool = True) -> str:
    assert incident.tenant_id is not None and incident.agent_id is not None
    async with tenant_session(incident.tenant_id) as session:
        held = await protection.protect_agent(
            session,
            tenant_id=incident.tenant_id,
            incident_id=incident.id,
            agent_id=incident.agent_id,
            forward=forward,
        )
        await ledger.record(
            session,
            playbook=incident.playbook,
            step="protect",
            outcome="ok" if held.hold in ("paused", "forwarded", "held") else "refused",
            incident_id=incident.id,
            tenant_id=incident.tenant_id,
            agent_id=incident.agent_id,
            detail=f"line={held.hold} campaigns_paused={held.campaigns_paused}",
        )
    return held.hold


async def _restore(
    incident: Incident, *, actor_type: str = "healer", actor_id: UUID | None = None
) -> None:
    assert incident.tenant_id is not None and incident.agent_id is not None
    restored = await _give_back(incident.tenant_id, incident.id, incident.agent_id)
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook=incident.playbook,
            step="restore",
            outcome="ok",
            incident_id=incident.id,
            tenant_id=incident.tenant_id,
            agent_id=incident.agent_id,
            detail=(
                f"lifted={restored.lifted} resumed={restored.campaigns_resumed} "
                f"requeued={restored.requeued} missed={restored.missed_calls}"
            ),
            actor_type=actor_type,  # type: ignore[arg-type]
            actor_id=actor_id,
        )


async def _line_protection(incident: Incident) -> None:
    assert incident.tenant_id is not None and incident.agent_id is not None
    tenant_id, agent_id = incident.tenant_id, incident.agent_id
    now = _now()
    outcome = incident.last_outcome or ""
    if incident.state in ("open", "mitigated"):
        # No copy to read back, hold or publish to: what it waits for is its next publish on
        # the engine in use, which comes up held if the line was, and is then verified here.
        if not await _live_engines(tenant_id, agent_id):
            await _wait_for(incident, "agent_not_live")
            return
        if await _waits_for_keys(incident):
            return
    if incident.state == "open":
        detail = await repair_agent_plumbing(tenant_id, agent_id)
        await _record(
            playbook=incident.playbook,
            step="act",
            outcome="ok",
            incident_id=incident.id,
            attempt=1,
            tenant_id=tenant_id,
            agent_id=agent_id,
            alarm_code=incident.trigger_code,
            detail=detail,
        )
        await _advance(
            incident, state="mitigated", next_in_s=15 * 60, outcome="repaired", attempted=True
        )
        return
    if outcome == "repaired":
        since = incident.mitigated_at or incident.opened_at
        async with tenant_session(tenant_id) as session:
            calls, broken = await health.calls_since(session, agent_id=agent_id, since=since)
        if health.looks_broken(calls, broken):
            hold = await _hold(incident)
            await _advance(incident, state="mitigated", next_in_s=15 * 60, outcome=f"held:{hold}")
        elif calls >= health.MIN_WINDOW_CALLS or now - since > QUIET_CLOSE:
            await _close_quietly(incident)
        else:
            await _advance(incident, state="mitigated", next_in_s=15 * 60)
        return
    if outcome.startswith("held:"):
        await _held_step(incident, now=now)
        return
    if outcome == "probation":
        await _probation_step(incident, now=now)
        return
    # `held_for_person` and anything unexpected: a person restores it from the console.
    await _advance(incident, state=incident.state, next_in_s=ESCALATED_RECHECK_S)  # type: ignore[arg-type]


async def _close_quietly(incident: Incident) -> None:
    assert incident.tenant_id is not None
    async with tenant_session(incident.tenant_id) as session:
        await protection.resolve_client_rows(session, incident_id=incident.id)
    await _advance(incident, state="resolved", next_in_s=None, outcome="verified")


async def _held_step(incident: Incident, *, now: datetime) -> None:
    assert incident.tenant_id is not None and incident.agent_id is not None
    held_at = await _last_step_at(incident.id, "protect") or now
    if incident.last_outcome == "held:forwarded":
        # The hand-over relies on the agent itself (gate T-26); if callers still drop,
        # fall back to the plain unavailable message.
        async with tenant_session(incident.tenant_id) as session:
            calls, broken = await health.calls_since(
                session, agent_id=incident.agent_id, since=held_at
            )
        if health.looks_broken(calls, broken):
            hold = await _hold(incident, forward=False)
            await _advance(incident, state="mitigated", next_in_s=15 * 60, outcome=f"held:{hold}")
            return
    if now - held_at < MIN_HOLD:
        await _advance(incident, state="mitigated", next_in_s=15 * 60)
        return
    fault = await _read_back_fault(incident.tenant_id, incident.agent_id)
    async with tenant_session(incident.tenant_id) as session:
        engines = await protection.agent_engines(session, [incident.agent_id])
    quiet = all(
        [
            await _engine_failures(QUIET_MINUTES, engine) == 0
            for engine in engines[incident.agent_id]
        ]
    )
    found = fault or "every copy reads back"
    await _record_change(
        incident,
        step="verify",
        outcome="ok" if fault is None and quiet else "failed",
        detail=f"{found}; the engine answered {'without' if quiet else 'with'} errors",
    )
    if fault is not None or not quiet:
        await _advance(incident, state="mitigated", next_in_s=15 * 60)
        return
    await _restore(incident)
    await _advance(
        incident, state="mitigated", next_in_s=int(PROBATION.total_seconds()), outcome="probation"
    )


async def _probation_step(incident: Incident, *, now: datetime) -> None:
    assert incident.tenant_id is not None and incident.agent_id is not None
    restored_at = await _last_step_at(incident.id, "restore") or now
    async with tenant_session(incident.tenant_id) as session:
        calls, broken = await health.calls_since(
            session, agent_id=incident.agent_id, since=restored_at
        )
    if health.looks_broken(calls, broken):
        await _hold(incident, forward=True)
        alert(
            "CORE_LOGIC",
            "healer_line_relapsed",
            detail="a line the healer gave back broke again within its watch; it is held "
            "until a person restores it",
            tenant_id=str(incident.tenant_id),
            agent_id=str(incident.agent_id),
        )
        async with tenant_session(incident.tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE heal_client_incidents SET must_act = true, updated_at = now() "
                    "WHERE incident_id = :iid AND agent_id = :aid"
                ),
                {"iid": incident.id, "aid": incident.agent_id},
            )
        await _advance(
            incident, state="escalated", next_in_s=ESCALATED_RECHECK_S, outcome="held_for_person"
        )
        return
    if now - restored_at >= PROBATION:
        await _advance(incident, state="resolved", next_in_s=None, outcome="verified")
    else:
        await _advance(incident, state="mitigated", next_in_s=15 * 60)


async def restore_by_person(incident: Incident, *, actor_type: str, actor_id: UUID | None) -> None:
    """A person gave the line back (console or the client's own button)."""
    if incident.scope == "platform":
        failed = await _restore_platform(incident, actor_type=actor_type, actor_id=actor_id)
        if failed:
            # Not resolved: the incident is what lets the lines still held be given back.
            raise ProblemError.conflict(
                "outage_restore_incomplete",
                f"{failed} line(s) could not be given back yet; the others were.",
                remediation="Try again in a few minutes.",
            )
    elif incident.agent_id is not None and incident.tenant_id is not None:
        await _restore(incident, actor_type=actor_type, actor_id=actor_id)
    async with untenanted_session() as session:
        await incidents.close_by_person(session, incident.id)


# --- an engine's outage -----------------------------------------------------------------------


async def _platform_tenants() -> list[UUID]:
    async with admin_session() as directory:
        rows = (
            await directory.execute(
                text("SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id")
            )
        ).all()
    return [UUID(str(r[0])) for r in rows]


async def _engine_outage(incident: Incident) -> None:
    """Hold the lines on the incident's own engine, watch that engine, and give back what it
    held once that engine is quiet. Lines on any other engine are never touched."""
    async with untenanted_session() as session:
        engine = await incidents.outage_engine(session, incident)
    if engine not in SELECTABLE_ENGINES:
        # Opened while a since retired engine was in use: none of its lines can fail again.
        await _restore_platform(incident, actor_type="healer", actor_id=None)
        async with untenanted_session() as session:
            await incidents.close(
                session,
                incident.id,
                reason="retired_engine",
                why="the voice engine it was about is no longer in use",
            )
        return
    if incident.state in ("open", "mitigated") and incident.last_outcome != "restoring":
        held = failed = 0
        for tenant_id in await _platform_tenants():
            async with tenant_session(tenant_id) as session:
                agents = await protection.live_answering_agents(session, engine=engine)
            for agent_id in agents:
                try:
                    async with tenant_session(tenant_id) as session:
                        if await protection.healer_holds_line(session, agent_id=agent_id):
                            continue
                        with acting_on(engine):
                            await protection.protect_agent(
                                session,
                                tenant_id=tenant_id,
                                incident_id=incident.id,
                                agent_id=agent_id,
                                kind="platform_outage",
                            )
                    held += 1
                except Exception as exc:
                    failed += 1
                    log.warning(
                        "healer_outage_hold_failed",
                        extra={"agent_id": str(agent_id), "error": type(exc).__name__},
                    )
        if held or failed:
            await _record(
                playbook=incident.playbook,
                step="protect",
                outcome="ok" if not failed else "failed",
                incident_id=incident.id,
                detail=f"engine={engine} held={held} failed={failed}",
            )
    if incident.state == "open":
        await _advance(
            incident, state="mitigated", next_in_s=5 * 60, outcome="held", attempted=True
        )
        return
    back = await _engine_failures(QUIET_MINUTES, engine) == 0
    await _record(
        playbook=incident.playbook,
        step="verify",
        outcome="ok" if back else "failed",
        incident_id=incident.id,
        detail=f"engine={engine} platform_quiet={back}",
    )
    if not back:
        # "held" re-arms the hold above, which a partial restore's "restoring" turned off.
        await _advance(incident, state="mitigated", next_in_s=5 * 60, outcome="held")
        return
    if await _restore_platform(incident, actor_type="healer", actor_id=None):
        # Lines still held: resolving would leave them held with nothing coming back.
        await _advance(incident, state="mitigated", next_in_s=5 * 60, outcome="restoring")
        return
    await _advance(incident, state="resolved", next_in_s=None, outcome="verified")


async def _restore_platform(incident: Incident, *, actor_type: str, actor_id: UUID | None) -> int:
    """Give back every line this outage held, and only those: its own client rows. Returns
    how many could not be given back.

    Each agent in its own transaction: `restore_agent` publishes, and a publish one agent's
    configuration refuses must neither roll back the agents restored before it nor leave
    every account after it held. A failed agent keeps its open row, so the next attempt
    picks up exactly the lines still held."""
    restored = failed = 0
    for tenant_id in await _platform_tenants():
        async with tenant_session(tenant_id) as session:
            agents = [
                UUID(str(r[0]))
                for r in (
                    await session.execute(
                        text(
                            "SELECT agent_id FROM heal_client_incidents WHERE incident_id = :iid "
                            "AND state = 'open' AND agent_id IS NOT NULL"
                        ),
                        {"iid": incident.id},
                    )
                ).all()
            ]
        for agent_id in agents:
            try:
                await _give_back(tenant_id, incident.id, agent_id)
                restored += 1
            except Exception as exc:
                failed += 1
                log.warning(
                    "healer_outage_restore_failed",
                    extra={"agent_id": str(agent_id), "error": type(exc).__name__},
                )
    await _record(
        playbook=incident.playbook,
        step="restore",
        outcome="ok" if not failed else "failed",
        incident_id=incident.id,
        detail=f"restored={restored} failed={failed}",
        actor_type=actor_type,
        actor_id=actor_id,
    )
    return failed


_STEPS: Final[dict[str, Callable[[Incident], Awaitable[None]]]] = {
    # Opened and closed by the call-mistakes board's own hourly watch, one per kind.
    CALL_MISTAKE_REACHING: _wait_for_person,
    "outbox_replay": _generic(_act_replay, _verify_dlq_empty),
    "agent_repair": _agent_repair,
    CALL_MISTAKE_FIX: mistake_fix.call_mistake_fix,
    VOICE_FALLBACK: voice_fallback.voice_fallback,
    VOICE_DOMAIN_OUTAGE: _wait_for_person,
    "line_protection": _line_protection,
    "engine_outage": _engine_outage,
    "status_post": _wait_for_person,
    OWN_CALL_SERVICE: own_loop_heal.look_again,
}


#: How many resolved incidents one tick writes summaries for.
SUMMARY_BATCH: Final = 10


async def _summarize_resolved(tally: Counter[str]) -> None:
    """A draft post-incident summary for each incident resolved inside
    `healer_summary_hours`, from its own ledger rows (D-987). Deterministic: no model."""
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id, trigger_code, playbook, attempts, last_outcome, escalated_at, "
                    "opened_at, resolved_at FROM heal_incidents WHERE resolved_at IS NOT NULL "
                    "AND summary IS NULL AND resolved_at > now() - make_interval(hours => :h) "
                    # Newest first: the one the founder is about to read; a backlog drains
                    # at `SUMMARY_BATCH` a minute inside the window.
                    "ORDER BY resolved_at DESC LIMIT :n"
                ),
                {"h": get_settings().healer_summary_hours, "n": SUMMARY_BATCH},
            )
        ).all()
        if not rows:
            return
        steps = await ledger.recent_steps(
            session, [r[0] for r in rows], per_incident=healer_watch.SUMMARY_STEPS
        )
        for iid, code, key, attempts, outcome, escalated_at, opened_at, resolved_at in rows:
            playbook = PLAYBOOK_BY_KEY.get(str(key))
            summary = healer_watch.summary_of(
                trigger_code=str(code),
                playbook=str(key),
                automatic=playbook.automatic if playbook else False,
                attempts=int(attempts),
                last_outcome=outcome,
                escalated=escalated_at is not None,
                opened_at=opened_at,
                resolved_at=resolved_at,
                steps=steps.get(iid, []),
            )
            await session.execute(
                text(
                    "UPDATE heal_incidents SET summary = :s, "
                    "updated_at = now() WHERE id = :id AND summary IS NULL"
                ),
                {"s": summary, "id": iid},
            )
            tally["summaries"] += 1


# --- telling people ---------------------------------------------------------------------------


async def _founder_destination() -> Any:
    """The founder's WhatsApp, with the console write that set it as the opt-in evidence.

    A number that came from the environment rather than the console has no such record,
    so it is not messaged; the healer page says to set it in the console."""
    from apps.workers.whatsapp import Destination

    number = (get_settings().healer_founder_whatsapp or "").strip()
    if not number:
        return None
    async with untenanted_session() as session:
        set_at = (
            await session.execute(
                text("SELECT updated_at FROM platform_settings WHERE key = :k"),
                {"k": "healer_founder_whatsapp"},
            )
        ).scalar_one_or_none()
    return Destination(to_e164=number, opt_in_at=set_at)


#: Taken before the founder's WhatsApp is sent. The `notify` row is what stops a resend, and it
#: can only be written after the send; if that write fails, this claim is what keeps the next
#: tick from paging the founder again every minute. It outlives the alarm's page window.
_PAGE_CLAIM_KEY: Final = "whyb:healer:founder-paged:{alert_id}"
_PAGE_CLAIM_TTL_S: Final = int(PAGE_FRESHNESS.total_seconds()) + 3600


async def _claim_page(alert_id: object) -> bool:
    """Whether this tick may page the founder about `alert_id`. Fails towards paging: a Redis
    that cannot answer costs a possible second page, never a missed one."""
    try:
        key = _PAGE_CLAIM_KEY.format(alert_id=alert_id)
        return bool(await get_redis().set(key, "1", nx=True, ex=_PAGE_CLAIM_TTL_S))
    except Exception as exc:
        log.warning("healer_page_claim_unavailable", extra={"error": type(exc).__name__})
        return True


async def _release_page(alert_id: object) -> None:
    try:
        await get_redis().delete(_PAGE_CLAIM_KEY.format(alert_id=alert_id))
    except Exception as exc:
        log.warning("healer_page_claim_unreleased", extra={"error": type(exc).__name__})


async def _page_founder(tally: Counter[str]) -> None:
    """One WhatsApp per new `page` episode, beside the email `core/alerting` already sent."""
    from apps.workers.whatsapp import WhatsAppMessage, get_whatsapp_transport

    settings = get_settings()
    if not settings.whatsapp_enabled:
        return
    destination = await _founder_destination()
    if destination is None or destination.opt_in_at is None:
        return
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT a.id, a.code FROM platform_alerts a WHERE a.cleared_at IS NULL "
                    "AND a.severity = 'page' AND a.first_seen_at > now() - make_interval(secs "
                    "=> :fresh) AND NOT EXISTS (SELECT 1 FROM heal_actions h WHERE h.alert_id = "
                    "a.id AND h.step = 'notify') ORDER BY a.first_seen_at LIMIT 10"
                ),
                {"fresh": int(PAGE_FRESHNESS.total_seconds())},
            )
        ).all()
    if not rows:
        return
    transport = get_whatsapp_transport()
    for alert_id, code in rows:
        if not await _claim_page(alert_id):
            continue
        try:
            result = await transport.send(
                WhatsAppMessage(
                    to_e164=destination.to_e164,
                    template=settings.whatsapp_template_healer_page,
                    locale=settings.whatsapp_template_locale,
                    variables=(str(code), settings.app_env),
                )
            )
        except BaseException:
            await _release_page(alert_id)
            raise
        if not result.delivered:
            # Nothing reached the founder: if the row below cannot be written either, the next
            # tick may try again.
            await _release_page(alert_id)
        async with untenanted_session() as session:
            await ledger.record(
                session,
                playbook="founder_page",
                step="notify",
                outcome="ok" if result.delivered else "failed",
                alarm_code=str(code),
                alert_id=alert_id,
                detail=result.reason or "whatsapp",
            )
        tally["founder_paged"] += int(result.delivered)


class NoticeDeliveryError(RuntimeError):
    """One tick left client notices unsent: counts by kind, ids are on the log lines."""


#: The notice walk's `fleet_walk` cursor. An account whose notice is still being retried, or
#: whose row keeps failing, stays on the worklist; each tick starts after the last account
#: reached so those accounts cannot hold every slot of `NOTICE_BATCH`.
NOTICE_WALK: Final = "healer-notices"
_NOTICE_TENANTS = text(
    "SELECT DISTINCT tenant_id FROM heal_client_incidents WHERE (notified_at IS NULL OR "
    "(state = 'resolved' AND restored_notified_at IS NULL AND notified_by IS DISTINCT FROM "
    "'dashboard')) AND (CAST(:after AS uuid) IS NULL OR tenant_id > CAST(:after AS uuid)) "
    "ORDER BY tenant_id LIMIT :n"
)


async def _notice_tenants(after: str | None, limit: int) -> list[UUID]:
    async with untenanted_session() as session:
        rows = await session.execute(_NOTICE_TENANTS, {"after": after, "n": limit})
        return [UUID(str(r[0])) for r in rows.all()]


async def _deliver_client_notices(tally: Counter[str]) -> None:
    tenants = await rotating_page(NOTICE_WALK, _notice_tenants, limit=NOTICE_BATCH)
    cursor = WalkCursor(NOTICE_WALK)
    failures: Counter[str] = Counter()
    for tenant_id in tenants:
        try:
            tally["notices"] += await _notify_tenant(tenant_id, failures)
        except Exception as exc:
            failures["notice_failed"] += 1
            log.warning(
                "healer_notice_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
        await cursor.reached(tenant_id)
    tally.update(failures)
    if failures:
        # Caught per account so one cannot stop the rest, which also kept every failure
        # here from `run_healer`'s step alarm: an owner re-sent the same notice every
        # minute read as a warning line. Raised after the loop, so the alarm counts it.
        raise NoticeDeliveryError(dict(failures))


async def _owner_emails(session: Any, tenant_id: UUID) -> list[str]:
    rows = (
        await session.execute(
            text(
                "SELECT o.billing_email FROM organizations o WHERE o.id = :tid UNION "
                "SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.tenant_id = :tid AND m.role = 'owner' AND u.deactivated_at IS NULL"
            ),
            {"tid": tenant_id},
        )
    ).all()
    seen: dict[str, str] = {}
    for row in rows:
        address = str(row[0] or "").strip()
        if address:
            seen.setdefault(address.lower(), address)
    return [seen[key] for key in sorted(seen)]


async def _notify_tenant(tenant_id: UUID, failures: Counter[str] | None = None) -> int:
    from apps.api.core.transport import EmailPurpose, get_transport
    from apps.workers.email_render import account_reason, product_email
    from apps.workers.whatsapp import WhatsAppMessage, get_whatsapp_transport, resolve_destination

    sent = 0
    settings = get_settings()
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT ci.id, ci.kind, ci.protection, ci.state, ci.campaigns_paused, "
                    "ci.missed_calls, ci.requeued, ci.must_act, ci.notified_at, ci.notified_by, "
                    "a.name, o.slug, o.name, i.last_outcome, "
                    "COALESCE(ci.protected_at, ci.opened_at), ci.resolved_at "
                    "FROM heal_client_incidents ci "
                    "JOIN organizations o ON o.id = ci.tenant_id "
                    "JOIN heal_incidents i ON i.id = ci.incident_id "
                    "LEFT JOIN agents a ON a.id = ci.agent_id WHERE ci.notified_at IS NULL "
                    "OR (ci.state = 'resolved' AND ci.restored_notified_at IS NULL "
                    "AND ci.notified_by IS DISTINCT FROM 'dashboard') ORDER BY ci.opened_at "
                    # A tick that overruns the minute meets the next one here: without the
                    # claim both read the same unstamped rows and mail the owner twice.
                    "FOR UPDATE OF ci SKIP LOCKED"
                )
            )
        ).all()
        if not rows:
            return 0
        fallback = await protection.fallback_phone(session)
        recipients = await _owner_emails(session, tenant_id)
        destination = await resolve_destination(session, tenant_id)
        has_proposal = bool(await proposals.pending_for_tenant(session, limit=1))
        transport = get_transport(EmailPurpose.NOTIFICATIONS)
        outage_told: set[str] = set()
        for row in rows:
            # A SAVEPOINT PER INCIDENT. Every row is stamped in this one transaction, so a
            # row that raises (a send that throws, a stamp or ledger write) used to roll back
            # the stamps of the rows already delivered, and the owner was sent those notices
            # again on every tick. Now only the failing row is left for the next tick, and
            # the failure reaches the step alarm through `failures`.
            try:
                async with session.begin_nested():
                    (
                        row_id,
                        kind,
                        prot,
                        state,
                        paused,
                        missed,
                        requeued,
                        must_act,
                        notified_at,
                        _notified_by,
                        agent_name,
                        slug,
                        business,
                        last_outcome,
                        opened_at,
                        resolved_at,
                    ) = row
                    restored = notified_at is not None
                    line_changed = prot != "none" or kind == "platform_outage"
                    # D-987: a voice moved is told by email too, never on the line template.
                    voice_moved = kind == "voice_switched"
                    # One message per platform outage, not one per agent of the same client.
                    repeat = kind == "platform_outage" and f"{kind}:{restored}" in outage_told
                    # Closed because it can no longer happen (D-1135): nothing was fixed or
                    # given back, so there is nothing to write to them about.
                    closed = (last_outcome or "").startswith(incidents.CLOSED_PREFIX)
                    loud = (
                        not repeat
                        and not closed
                        and (
                            line_changed or voice_moved
                            if restored
                            else (must_act or line_changed or voice_moved)
                        )
                    )
                    if not loud:
                        # Nothing was taken off the line, nothing is asked of them, or they were
                        # just told: the dashboard notice is enough.
                        await session.execute(
                            text(
                                "UPDATE heal_client_incidents SET "
                                "notified_at = COALESCE(notified_at, now()), "
                                "notified_by = COALESCE(notified_by, 'dashboard'), "
                                "restored_notified_at = CASE WHEN state = 'resolved' THEN now() "
                                "ELSE restored_notified_at END WHERE id = :id"
                            ),
                            {"id": row_id},
                        )
                        continue
                    notice = notices.line_notice(
                        kind=str(kind),
                        protection=str(prot),
                        agent_name=agent_name,
                        campaigns_paused=int(paused),
                        fallback_phone=fallback,
                        state=str(state),
                        missed_calls=int(missed),
                        requeued=int(requeued),
                        worst_signal=(last_outcome or "").removeprefix("signal:") or None,
                        has_proposal=has_proposal,
                    )
                    email = product_email(
                        subject=notice.headline,
                        preheader=notice.what_we_did,
                        heading=notice.headline,
                        lines=notice.lines(),
                        cta="See what happened",
                        url=notices.incident_link(str(slug)),
                        reason=account_reason(str(business)),
                    )
                    delivered = [
                        address
                        for address in recipients
                        if await asyncio.to_thread(
                            transport.send,
                            to=address,
                            subject=email.subject,
                            body=email.text,
                            html=email.html,
                        )
                    ]
                    channels = ["dashboard"] + (["email"] if delivered else [])
                    whatsapp_ok = (
                        settings.whatsapp_enabled and destination is not None and line_changed
                    )
                    if destination is None or destination.opt_in_at is None:
                        # An opt-in we cannot evidence is not an opt-in (SEC-COMP §4).
                        whatsapp_ok = False
                    if whatsapp_ok and destination is not None:
                        template = (
                            settings.whatsapp_template_line_restored
                            if restored
                            else settings.whatsapp_template_line_notice
                        )
                        result = await get_whatsapp_transport().send(
                            WhatsAppMessage(
                                to_e164=destination.to_e164,
                                template=template,
                                locale=settings.whatsapp_template_locale,
                                variables=(str(agent_name or "your agent"),),
                            )
                        )
                        if result.delivered:
                            channels.append("whatsapp")
                    if len(channels) == 1:
                        # Nothing reached them. Left unstamped, the next tick (every minute)
                        # sends it again, inside `NOTICE_RETRY_WINDOW`. Past it the row is
                        # stamped with `undelivered` rather than plain `dashboard`, which is the
                        # quiet-row marker and would make the selection above skip this
                        # incident's restored notice.
                        since = resolved_at if restored else opened_at
                        if since is not None and _now() - since < NOTICE_RETRY_WINDOW:
                            log.warning(
                                "healer_notice_retrying",
                                extra={"tenant_id": str(tenant_id), "incident_id": str(row_id)},
                            )
                            continue
                        channels.append("undelivered")
                    if kind == "platform_outage":
                        outage_told.add(f"{kind}:{restored}")
                    column = "restored_notified_at" if restored else "notified_at"
                    await session.execute(
                        text(
                            f"UPDATE heal_client_incidents SET {column} = now(), "
                            "notified_by = :by, updated_at = now() WHERE id = :id"
                        ),
                        {"id": row_id, "by": ",".join(channels)},
                    )
                    await ledger.record(
                        session,
                        playbook="client_notice",
                        step="notify",
                        outcome="ok" if delivered else "failed",
                        tenant_id=tenant_id,
                        detail=f"{'restored' if restored else 'opened'} via {','.join(channels)} "
                        f"to {len(delivered)} address(es)",
                    )
                    sent += 1
            except Exception as exc:
                if failures is not None:
                    failures["notice_row_failed"] += 1
                log.warning(
                    "healer_notice_row_failed",
                    extra={
                        "tenant_id": str(tenant_id),
                        "incident_id": str(row[0]),
                        "error": type(exc).__name__,
                    },
                )
    return sent


__all__ = [
    "INCIDENT_BATCH",
    "SCORE_MINUTES",
    "healer_sweep",
    "repair_agent_plumbing",
    "restore_by_person",
    "run_healer",
    "score_agent_health",
]
