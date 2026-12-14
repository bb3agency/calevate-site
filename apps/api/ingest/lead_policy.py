"""A client's plan for calling new leads: one per client, not per agent (D-716).

Founder decision 10 (10 Oct 2026): where leads come from, how long to wait, the calling
hours, days and holidays, what to do with a lead that arrives after hours (call when we
open, three hours after opening, the next day, or hold it for the client to release),
retries when nobody answers, the answering-machine switch, and which agent calls.

WHAT THIS IS NOT: a second dial path or a second gate. Every call it times is placed by the
existing machinery — `ingest.service.ingest_lead` dials at once, everything later is a
`scheduled_callbacks` row the dispatch tick dials through `check_dispatch` and
`dispatch_call` like every other call back — so the do-not-call list, the platform calling
window (09:00-21:00 IST) and the compliance gate apply on every path and none of it is
switchable here. The client's hours only ever NARROW the platform window (CHECK on the
table).

No row means the business's own opening days and hours from its profile
(`plan_from_hours`), and with none recorded `DEFAULT_PLAN`, the behaviour before this
existed: call at once, any day, inside the platform window, defer to the next opening, no
retries, no machine check.

TIME: compared on the IST wall clock (`calevate_shared.calling_window.IST`); instants in
and out are UTC.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.calling_window import DEFAULT_WINDOW, IST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.callbacks.service import book as book_callback
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.ingest.models import AFTER_HOURS_CHOICES, WEEKDAYS

log = get_logger(__name__)

AfterHours = Literal["next_open", "open_plus_3h", "next_day", "hold"]

#: `scheduled_callbacks.source_execution_id` prefixes of a NEW LEAD's call booked before
#: D-940: a deferred first call, a lead the client released from hold, and a retry after no
#: answer. Nothing books them now (a new lead's calls carry its Follow-up run's key,
#: `follow_ups.runner.callback_key`); they are read so call-backs already on the books
#: when D-940 shipped still retry as they were promised.
LEAD_INGEST_PREFIX: Final = "lead-ingest:"
LEAD_RELEASE_PREFIX: Final = "lead-release:"
LEAD_RETRY_PREFIX: Final = "lead-retry:"

RETRY_MAX: Final = 3
OPEN_PLUS: Final = timedelta(hours=3)
#: How far ahead an opening is looked for; a plan with every day a holiday has none.
_SEARCH_DAYS: Final = 400
#: A call still on the line holds its lead's retry back for this long at most.
LIVE_CALL_HORIZON: Final = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class LeadCallPlan:
    calling_agent_id: UUID | None = None
    wait_seconds: int = 0
    hours_start: time = DEFAULT_WINDOW[0]
    hours_end: time = DEFAULT_WINDOW[1]
    days: tuple[str, ...] = WEEKDAYS
    holidays: tuple[date, ...] = ()
    after_hours: str = "next_open"
    retry_attempts: int = 0
    retry_interval_minutes: int = 60
    detect_machines: bool = False
    updated_at: datetime | None = None


DEFAULT_PLAN: Final = LeadCallPlan()

_COLUMNS: Final = (
    "calling_agent_id, wait_seconds, hours_start, hours_end, days, holidays, after_hours, "
    "retry_attempts, retry_interval_minutes, detect_machines, updated_at"
)


def _plan(row: Any) -> LeadCallPlan:
    return LeadCallPlan(
        calling_agent_id=UUID(str(row[0])) if row[0] is not None else None,
        wait_seconds=int(row[1]),
        hours_start=row[2],
        hours_end=row[3],
        days=tuple(row[4]),
        holidays=tuple(sorted(row[5])),
        after_hours=str(row[6]),
        retry_attempts=int(row[7]),
        retry_interval_minutes=int(row[8]),
        detect_machines=bool(row[9]),
        updated_at=row[10],
    )


async def load_plan(session: AsyncSession) -> LeadCallPlan:
    """The tenant's plan (the session's RLS decides whose). A business that has saved none
    starts from its own opening hours (`plan_from_hours`), so a shop shut on Sunday is not
    rung on Sunday before anyone opens Leads & hours."""
    row = (
        await session.execute(text(f"SELECT {_COLUMNS} FROM lead_call_policies LIMIT 1"))
    ).first()
    if row is not None:
        return _plan(row)
    hours = (await session.execute(text("SELECT hours FROM business_profiles LIMIT 1"))).scalar()
    return plan_from_hours(hours if isinstance(hours, dict) else None)


def plan_from_hours(hours: dict[str, Any] | None) -> LeadCallPlan:
    """The starting plan for a business with no saved one: the days its profile says it is
    open, at the hours it is open inside the permitted calling window (`DEFAULT_WINDOW`,
    which bounds every plan). A day nobody filled in is not known to be closed, so it stays;
    a profile that says nothing usable, or closes every day, gives `DEFAULT_PLAN`."""
    if not hours:
        return DEFAULT_PLAN
    from apps.api.agents.business_hours import day_window

    days: list[str] = []
    opens: list[time] = []
    closes: list[time] = []
    for day in WEEKDAYS:
        if day in hours and hours[day] is None:
            continue
        days.append(day)
        window = day_window(hours.get(day))
        if window is not None and window[1] > window[0]:
            opens.append(window[0])
            closes.append(window[1])
    if not days:
        return DEFAULT_PLAN
    start = max(DEFAULT_WINDOW[0], min(opens, default=DEFAULT_WINDOW[0]))
    end = min(DEFAULT_WINDOW[1], max(closes, default=DEFAULT_WINDOW[1]))
    if start >= end:
        start, end = DEFAULT_WINDOW
    return replace(DEFAULT_PLAN, days=tuple(days), hours_start=start, hours_end=end)


@dataclass(frozen=True, slots=True)
class CallbackPolicy:
    """The business's call-back settings, kept on the same row as its calling hours.

    `grace_minutes`: how long past its promised time a call-back is still tried
    (`callbacks.service.expire_stale`). `default_days`: how many days later a caller who
    asked to talk again without naming a time is rung (`workers/after_call_callbacks`).
    Separate from `LeadCallPlan` so a save of the hours (the screen's or Pip's) never
    resets them."""

    grace_minutes: int = 120
    default_days: int = 1


DEFAULT_CALLBACK_POLICY: Final = CallbackPolicy()
CALLBACK_GRACE_MIN: Final = 30
#: Six hours: a call-back promised at 20:00 must not survive into the next morning's hours.
CALLBACK_GRACE_MAX: Final = 360
CALLBACK_DEFAULT_DAYS_MAX: Final = 7


async def load_callback_policy(session: AsyncSession) -> CallbackPolicy:
    """The tenant's call-back settings (the session's RLS decides whose), or the defaults."""
    row = (
        await session.execute(
            text(
                "SELECT callback_grace_minutes, callback_default_days "
                "FROM lead_call_policies LIMIT 1"
            )
        )
    ).first()
    if row is None:
        return DEFAULT_CALLBACK_POLICY
    return CallbackPolicy(grace_minutes=int(row[0]), default_days=int(row[1]))


def validated_callback_policy(policy: CallbackPolicy) -> CallbackPolicy:
    """The settings as they will be stored, or a refusal naming the field."""
    if not CALLBACK_GRACE_MIN <= policy.grace_minutes <= CALLBACK_GRACE_MAX:
        raise _refuse(
            "callback_grace_invalid",
            "Keep trying for between 30 minutes and 6 hours.",
            "callback_grace_minutes",
        )
    if not 1 <= policy.default_days <= CALLBACK_DEFAULT_DAYS_MAX:
        raise _refuse(
            "callback_default_days_invalid",
            "Call back between 1 and 7 days later.",
            "callback_default_days",
        )
    return policy


async def save_callback_policy(
    session: AsyncSession, *, tenant_id: UUID, policy: CallbackPolicy, user_id: UUID | None
) -> CallbackPolicy:
    """Store the call-back settings, creating the row with default hours when there is none."""
    clean = validated_callback_policy(policy)
    await session.execute(
        text(
            "INSERT INTO lead_call_policies (id, tenant_id, callback_grace_minutes, "
            "callback_default_days, updated_by) VALUES (:id, :tid, :grace, :days, :by) "
            "ON CONFLICT (tenant_id) DO UPDATE SET "
            "callback_grace_minutes = EXCLUDED.callback_grace_minutes, "
            "callback_default_days = EXCLUDED.callback_default_days, "
            "updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "grace": clean.grace_minutes,
            "days": clean.default_days,
            "by": user_id,
        },
    )
    return clean


async def business_holidays(session: AsyncSession) -> tuple[date, ...]:
    """The business's holidays, sorted: the ONE list (Leads & hours) that new-lead calls and
    campaigns both skip (W6.3), so an owner edits it in one place. Empty with no plan."""
    value = (
        await session.execute(text("SELECT holidays FROM lead_call_policies LIMIT 1"))
    ).scalar()
    return tuple(sorted(value)) if value else ()


async def machine_detection_on(session: AsyncSession) -> bool:
    """The client's answering-machine switch, for an agent's published config."""
    value = (
        await session.execute(text("SELECT detect_machines FROM lead_call_policies LIMIT 1"))
    ).scalar()
    return bool(value)


# --- the clock ------------------------------------------------------------------------


def _ist(moment: datetime) -> datetime:
    return moment.astimezone(IST)


def _utc(day: date, clock: time) -> datetime:
    """`clock` on `day`, IST wall clock, as a UTC instant."""
    return datetime.combine(day, clock, tzinfo=IST).astimezone(UTC)


def open_day(plan: LeadCallPlan, day: date) -> bool:
    """Is `day` (IST) one of the plan's calling days, and not a holiday?"""
    return WEEKDAYS[day.weekday()] in plan.days and day not in plan.holidays


def is_open(plan: LeadCallPlan, moment: datetime) -> bool:
    """Is `moment` inside the plan's hours, on an open day? Half-open, like the platform."""
    wall = _ist(moment)
    return open_day(plan, wall.date()) and plan.hours_start <= wall.time() < plan.hours_end


def next_opening(plan: LeadCallPlan, moment: datetime) -> datetime | None:
    """The first instant at or after `moment` the plan allows, or None if it never opens."""
    if is_open(plan, moment):
        return moment
    wall = _ist(moment)
    day = wall.date()
    if wall.time() < plan.hours_start and open_day(plan, day):
        return _utc(day, plan.hours_start)
    for offset in range(1, _SEARCH_DAYS):
        candidate = day + timedelta(days=offset)
        if open_day(plan, candidate):
            return _utc(candidate, plan.hours_start)
    return None


def next_day_opening(plan: LeadCallPlan, moment: datetime) -> datetime | None:
    """The opening of the first open day AFTER `moment`'s own date (IST)."""
    day = _ist(moment).date()
    for offset in range(1, _SEARCH_DAYS):
        candidate = day + timedelta(days=offset)
        if open_day(plan, candidate):
            return _utc(candidate, plan.hours_start)
    return None


@dataclass(frozen=True, slots=True)
class Timing:
    """When a new lead's first call is placed: now, at `at`, or held for the client."""

    kind: Literal["now", "later", "hold"]
    at: datetime | None = None
    #: Why not now, for the lead's timeline: `wait`, `after_hours` or `closed`.
    reason: str | None = None


def when_to_call(plan: LeadCallPlan, now: datetime) -> Timing:
    """The plan's answer for a lead arriving at `now`."""
    candidate = now + timedelta(seconds=plan.wait_seconds)
    if is_open(plan, candidate):
        if plan.wait_seconds == 0:
            return Timing("now")
        return Timing("later", candidate, "wait")
    if plan.after_hours == "hold":
        return Timing("hold", None, "after_hours")
    if plan.after_hours == "next_day":
        at = next_day_opening(plan, candidate)
    elif plan.after_hours == "open_plus_3h":
        opening = next_opening(plan, candidate)
        at = None if opening is None else next_opening(plan, opening + OPEN_PLUS)
    else:
        at = next_opening(plan, candidate)
    if at is None:
        return Timing("hold", None, "closed")
    return Timing("later", at, "after_hours")


def align(plan: LeadCallPlan, moment: datetime) -> datetime | None:
    """`moment`, or the plan's next opening after it: where a retry or a release lands."""
    return next_opening(plan, moment)


# --- saving ---------------------------------------------------------------------------


def _refuse(code: str, detail: str, field: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code=code,
        title="This calling plan cannot be saved",
        detail=detail,
        fields=[{"field": field, "rule": code, "message": detail}],
    )


def validated(plan: LeadCallPlan) -> LeadCallPlan:
    """The plan as it will be stored, or a refusal naming the field. The table's CHECKs say
    the same; this is the sentence a person can act on."""
    start, end = DEFAULT_WINDOW
    if not (start <= plan.hours_start < plan.hours_end <= end):
        raise _refuse(
            "lead_hours_outside_window",
            "Calling hours must start before they end, inside 9 AM to 9 PM.",
            "hours_start",
        )
    days = tuple(day for day in WEEKDAYS if day in set(plan.days))
    if not days or len(days) != len(set(plan.days)):
        raise _refuse("lead_days_invalid", "Choose at least one calling day.", "days")
    if len(plan.holidays) > 60:
        raise _refuse("lead_holidays_too_many", "Add at most 60 holidays.", "holidays")
    if plan.after_hours not in AFTER_HOURS_CHOICES:
        raise _refuse("lead_after_hours_invalid", "Choose what happens after hours.", "after_hours")
    if not 0 <= plan.wait_seconds <= 3600:
        raise _refuse("lead_wait_invalid", "Wait between 0 seconds and one hour.", "wait_seconds")
    if not 0 <= plan.retry_attempts <= RETRY_MAX:
        raise _refuse("lead_retries_invalid", "Retry at most 3 times.", "retry_attempts")
    if not 10 <= plan.retry_interval_minutes <= 1440:
        raise _refuse(
            "lead_retry_interval_invalid",
            "Wait between 10 minutes and 24 hours before a retry.",
            "retry_interval_minutes",
        )
    return replace(plan, days=days, holidays=tuple(sorted(set(plan.holidays))))


async def save_plan(
    session: AsyncSession, *, tenant_id: UUID, plan: LeadCallPlan, user_id: UUID | None
) -> tuple[LeadCallPlan, bool]:
    """Store the account's calling hours. Returns them as stored and whether the machine
    switch changed.

    The agent, wait and retries are not written (D-940): they belong to the "Call new
    leads" Follow-up's call step, and their columns are dropped in a later release."""
    clean = validated(plan)
    before = await machine_detection_on(session)
    row = (
        await session.execute(
            text(
                "INSERT INTO lead_call_policies (id, tenant_id, hours_start, hours_end, days, "
                "holidays, after_hours, detect_machines, updated_by) VALUES (:id, :tid, :start, "
                ":end, :days, :holidays, :after, :machines, :by) ON CONFLICT (tenant_id) DO "
                "UPDATE SET hours_start = EXCLUDED.hours_start, "
                "hours_end = EXCLUDED.hours_end, days = EXCLUDED.days, "
                "holidays = EXCLUDED.holidays, after_hours = EXCLUDED.after_hours, "
                "detect_machines = EXCLUDED.detect_machines, updated_by = EXCLUDED.updated_by, "
                f"updated_at = now() RETURNING {_COLUMNS}"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "start": clean.hours_start,
                "end": clean.hours_end,
                "days": list(clean.days),
                "holidays": list(clean.holidays),
                "after": clean.after_hours,
                "machines": clean.detect_machines,
                "by": user_id,
            },
        )
    ).one()
    stored = _plan(row)
    return stored, stored.detect_machines != before


async def save_and_apply(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    plan: LeadCallPlan,
    user_id: UUID | None,
    reason: str = "lead_calling.detect_machines",
) -> tuple[LeadCallPlan, int]:
    """Store the plan and, when the answering-machine switch moved, bring this client's
    live agents onto it through the live-apply seam queued in the same transaction (D-720).
    Returns the plan as stored and how many live agents are being updated.

    `PUT /v1/lead-calling` and Pip's `lead_calling_rules_set` both call this."""
    from apps.api.agents.dial_through import holder_resolves_sql
    from apps.api.agents.live_apply import queue_live_apply

    stored, machine_changed = await save_plan(
        session, tenant_id=tenant_id, plan=plan, user_id=user_id
    )
    if not machine_changed:
        return stored, 0
    updating = int(
        (
            await session.execute(
                # A live agent holding an engine agent of its own, or one live line (D-1019).
                text(
                    "SELECT count(*) FROM agents WHERE status = 'live' AND deleted_at IS NULL "
                    f"AND {holder_resolves_sql('agents')}"
                )
            )
        ).scalar()
        or 0
    )
    await queue_live_apply(
        session, scope="tenant", tenant_id=tenant_id, reason=reason, requested_by=user_id
    )
    return stored, updating


# --- holding --------------------------------------------------------------------------


async def hold_lead(
    session: AsyncSession, *, tenant_id: UUID, lead_id: UUID, agent_id: UUID, source: str
) -> UUID | None:
    """Put a lead in the client's release queue. None when it is already there."""
    row = (
        await session.execute(
            text(
                "INSERT INTO lead_call_holds (id, tenant_id, lead_id, agent_id, source) "
                "VALUES (:id, :tid, :lid, :aid, :src) "
                "ON CONFLICT (tenant_id, lead_id) WHERE status = 'held' DO NOTHING RETURNING id"
            ),
            {"id": uuid7(), "tid": tenant_id, "lid": lead_id, "aid": agent_id, "src": source},
        )
    ).first()
    return UUID(str(row[0])) if row is not None else None


@dataclass(frozen=True, slots=True)
class HeldLead:
    id: UUID
    lead_id: UUID
    lead_name: str | None
    agent_id: UUID
    agent_name: str | None
    source: str
    held_at: datetime


#: Held leads accumulate until the client acts on them, so the queue is read a page at a time.
MAX_HELD_PAGE: Final = 200


async def list_held(session: AsyncSession, *, limit: int = MAX_HELD_PAGE) -> list[HeldLead]:
    rows = (
        await session.execute(
            text(
                "SELECT h.id, h.lead_id, l.name, h.agent_id, a.name, h.source, h.held_at "
                "FROM lead_call_holds h JOIN leads l ON l.id = h.lead_id "
                "LEFT JOIN agents a ON a.id = h.agent_id "
                "WHERE h.status = 'held' AND l.deleted_at IS NULL "
                "ORDER BY h.held_at LIMIT :n"
            ),
            {"n": min(limit, MAX_HELD_PAGE)},
        )
    ).all()
    return [
        HeldLead(
            id=UUID(str(r[0])),
            lead_id=UUID(str(r[1])),
            lead_name=r[2],
            agent_id=UUID(str(r[3])),
            agent_name=r[4],
            source=str(r[5]),
            held_at=r[6],
        )
        for r in rows
    ]


async def count_held(session: AsyncSession) -> int:
    value = (
        await session.execute(
            # The people `list_held` names: a hold of an erased person cannot be released.
            text(
                "SELECT count(*) FROM lead_call_holds h JOIN leads l ON l.id = h.lead_id "
                "WHERE h.status = 'held' AND l.deleted_at IS NULL"
            )
        )
    ).scalar()
    return int(value or 0)


_SETTLED_VERB = {"released": "released, and its call is booked", "dropped": "taken off the list"}


async def _hold_not_found(
    session: AsyncSession, *, hold_id: UUID, user_id: UUID | None
) -> ProblemError:
    """Two people on one team (or two tabs) acting on the same held lead: say which
    happened and whether it was this person, so nobody releases it twice to be sure."""
    row = (
        await session.execute(
            text("SELECT status, settled_by FROM lead_call_holds WHERE id = :hid"),
            {"hid": hold_id},
        )
    ).first()
    if row is None:
        # Never this account's (RLS) or never existed: the same answer, deliberately.
        return ProblemError.not_found("Held lead")
    detail = "It was already released or dropped."
    if str(row[0]) in _SETTLED_VERB:
        who = (
            "You"
            if user_id is not None and row[1] is not None and UUID(str(row[1])) == user_id
            else "Someone on your team"
        )
        detail = f"{who} already had it {_SETTLED_VERB[str(row[0])]}."
    return ProblemError(
        kind="not_found",
        code="lead_hold_not_found",
        title="This lead is no longer waiting",
        detail=detail,
        remediation="Refresh the list.",
    )


async def release_held(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    hold_id: UUID,
    user_id: UUID | None,
    now: datetime | None = None,
) -> tuple[UUID, datetime]:
    """Release one held lead: its call is booked for now (or the plan's next opening), and
    the dispatch tick places it through the compliance gate. Returns the call back."""
    moment = now or datetime.now(UTC)
    row = (
        await session.execute(
            text(
                "SELECT h.lead_id, h.agent_id, h.source, l.phone_e164 FROM lead_call_holds h "
                "JOIN leads l ON l.id = h.lead_id "
                "WHERE h.id = :hid AND h.status = 'held' AND l.deleted_at IS NULL FOR UPDATE OF h"
            ),
            {"hid": hold_id},
        )
    ).first()
    if row is None:
        raise await _hold_not_found(session, hold_id=hold_id, user_id=user_id)
    from apps.api.follow_ups import runner

    plan = await load_plan(session)
    # The client asked for it now: the plan's own hours still apply, and the platform
    # window is the gate's when the tick dials.
    due = align(plan, moment) or moment
    # The lead's "Call new leads" run waits at its first call for this release (D-940); a
    # hold made before Follow-ups existed keeps its own key.
    run = await runner.held_run(session, lead_id=UUID(str(row[0])))
    booked = await book_callback(
        session,
        callback_id=uuid7(),
        tenant_id=tenant_id,
        agent_id=UUID(str(row[1])),
        source_call_id=None,
        source_execution_id=(
            runner.callback_key(run.id, run.step_id, 0)
            if run is not None
            else f"{LEAD_RELEASE_PREFIX}{hold_id}"
        ),
        lead_id=UUID(str(row[0])),
        phone_e164=str(row[3]),
        requested_at=due,
        booked_at=moment,
        note=f"New enquiry via {row[2]}, released by the business",
        language=None,
    )
    if booked is None:
        raise await _hold_not_found(session, hold_id=hold_id, user_id=user_id)
    await session.execute(
        text(
            "UPDATE lead_call_holds SET status = 'released', settled_at = now(), "
            "settled_by = :by, callback_id = :cb, updated_at = now() WHERE id = :hid"
        ),
        {"by": user_id, "cb": booked[0], "hid": hold_id},
    )
    return booked


async def drop_held(session: AsyncSession, *, hold_id: UUID, user_id: UUID | None) -> None:
    """The client will not call this lead: it leaves the queue (and its Follow-up run
    ends); the lead itself stays."""
    from apps.api.follow_ups import runner

    dropped = (
        await session.execute(
            text(
                "UPDATE lead_call_holds SET status = 'dropped', settled_at = now(), "
                "settled_by = :by, updated_at = now() WHERE id = :hid AND status = 'held' "
                "RETURNING lead_id"
            ),
            {"by": user_id, "hid": hold_id},
        )
    ).first()
    if dropped is None:
        raise await _hold_not_found(session, hold_id=hold_id, user_id=user_id)
    run = await runner.held_run(session, lead_id=UUID(str(dropped[0])))
    if run is not None:
        await runner.end_run(session, run.id, reason="stopped_by_client")


# --- retries --------------------------------------------------------------------------


def retry_key(attempt: int, root: str) -> str:
    return f"{LEAD_RETRY_PREFIX}{attempt}:{root}"


def new_lead_attempt(execution_id: str | None) -> tuple[int, str] | None:
    """`(attempt number, root)` of a new lead's call back, or None for any other call back.
    The first call is attempt 0; `lead-retry:<n>:<root>` is attempt n."""
    if not execution_id:
        return None
    for prefix in (LEAD_INGEST_PREFIX, LEAD_RELEASE_PREFIX):
        if execution_id.startswith(prefix):
            return 0, execution_id.removeprefix(prefix)
    if execution_id.startswith(LEAD_RETRY_PREFIX):
        number, _, root = execution_id.removeprefix(LEAD_RETRY_PREFIX).partition(":")
        if number.isdigit() and root:
            return int(number), root
    return None


async def book_retry(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    plan: LeadCallPlan,
    lead_id: UUID | None,
    agent_id: UUID,
    phone_e164: str,
    attempt: int,
    root: str,
    now: datetime | None = None,
    key: Callable[[int], str] | None = None,
) -> datetime | None:
    """After a new lead's call `attempt` was placed, book the next try in case nobody
    answers. Booked in advance and checked when it falls due (`retry_still_wanted`): the
    call's outcome is not known yet, and booking now means a retry cannot be forgotten.
    Returns when, or None when the plan wants no more tries.

    `key` names the call-back of attempt n; a Follow-up's call step passes its own
    (`follow_ups.runner.callback_key`), and a call-back booked before D-940 keeps
    `retry_key`. `lead_id` may be None: a Follow-up run started from a call that filed no
    lead still rings its number, and `retry_still_wanted` matches that number."""
    if attempt >= plan.retry_attempts:
        return None
    moment = now or datetime.now(UTC)
    due = align(plan, moment + timedelta(minutes=plan.retry_interval_minutes))
    if due is None:
        return None
    booked = await book_callback(
        session,
        callback_id=uuid7(),
        tenant_id=tenant_id,
        agent_id=agent_id,
        source_call_id=None,
        source_execution_id=(key or (lambda n: retry_key(n, root)))(attempt + 1),
        lead_id=lead_id,
        phone_e164=phone_e164,
        requested_at=due,
        booked_at=moment,
        note="A new enquiry who did not answer the last try",
        language=None,
    )
    return booked[1] if booked else None


RetryVerdict = Literal["dial", "answered", "on_a_call"]


async def retry_still_wanted(
    session: AsyncSession, *, lead_id: UUID | None, phone_e164: str, booked_at: datetime | None
) -> RetryVerdict:
    """Is a booked retry still needed? Not once the lead answered (or called in) since the
    try before it; not yet while a call with them is still on the line."""
    since = (booked_at or datetime.now(UTC)) - timedelta(minutes=1)
    match = "(lead_id = :lid OR from_e164 = :p OR to_e164 = :p)"
    params = {"lid": lead_id, "p": phone_e164, "since": since}
    answered = (
        await session.execute(
            text(
                f"SELECT EXISTS (SELECT 1 FROM calls WHERE {match} "
                "AND status = 'completed' AND created_at >= :since)"
            ),
            params,
        )
    ).scalar()
    if answered:
        return "answered"
    live = (
        await session.execute(
            text(
                f"SELECT EXISTS (SELECT 1 FROM calls WHERE {match} "
                "AND status IN ('queued', 'ringing', 'in_progress') AND updated_at > :horizon)"
            ),
            {**params, "horizon": datetime.now(UTC) - LIVE_CALL_HORIZON},
        )
    ).scalar()
    return "on_a_call" if live else "dial"


__all__ = [
    "CALLBACK_DEFAULT_DAYS_MAX",
    "CALLBACK_GRACE_MAX",
    "CALLBACK_GRACE_MIN",
    "DEFAULT_CALLBACK_POLICY",
    "DEFAULT_PLAN",
    "LEAD_INGEST_PREFIX",
    "LEAD_RELEASE_PREFIX",
    "LEAD_RETRY_PREFIX",
    "MAX_HELD_PAGE",
    "AfterHours",
    "CallbackPolicy",
    "HeldLead",
    "LeadCallPlan",
    "Timing",
    "align",
    "book_retry",
    "business_holidays",
    "count_held",
    "drop_held",
    "hold_lead",
    "is_open",
    "list_held",
    "load_callback_policy",
    "load_plan",
    "machine_detection_on",
    "new_lead_attempt",
    "next_day_opening",
    "next_opening",
    "open_day",
    "release_held",
    "retry_key",
    "retry_still_wanted",
    "save_callback_policy",
    "save_plan",
    "validated",
    "validated_callback_policy",
    "when_to_call",
]
