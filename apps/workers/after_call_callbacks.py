"""The call back a caller asked for, booked after the call when the call itself booked none.

In a call the agent books a call back through its call-back action, which reads the time
back to the caller and books it (`apps/api/worker/in_call_tools.book_callback_for`). A caller
who says "I'll talk to you later" and hangs up never reaches that action, so the request was
read (`calls.callback_requested`), turned into "Needs you", and nothing rang them back
(4 Nov 2026 call review). This books it, once per call, after the reading.

WHEN, in this order:

1. the time the caller named, as the reading resolved it against the call's date and
   `calling_window.resolve_slot` accepts it; a named time outside the calling window moves to
   the next lawful one, as the in-call action offers it;
2. otherwise the business's call-back day (`CallbackPolicy.default_days`, the next day
   unless it set another) at the hour of this call, because they answered at that hour,
   clamped into the business's calling hours (`default_bounds`) so the call-back's grace
   still falls inside them, and moved past the business's days off and holidays.

Dialers configure this rather than share one fixed default: JustCall's "Callback
Requested" disposition sets a reminder call two days out
(https://justcall.io/product/call-disposition/), and Genesys schedules callbacks per
disposition with a configured delay, none by default
(help.genesys.com/cic/.../auto_scheduled_callbacks.htm). Next day at the hour they answered
is our choice, not an industry rule: soon enough that the conversation is remembered, and
at an hour this person has already shown they pick up.

What it does NOT do:

- book when the same reading says only the caller has something to do (`next_step_by`
  is `caller`): the caller said they would call, not that they want to be called;
- book on a trial account (no call back can ring until the account pays, founder
  decision 1), on a call whose caller opted out, or where a call back of this call already
  exists in any state (a cancelled one is the caller's own "don't ring me back");
- write a consent row. The in-call booking writes one because the caller confirmed a time
  read back to them (`record_callback_request_consent`); this is a model's reading of the
  conversation, so the dial gate decides on what is already on file when the time comes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.calling_window import (
    IST,
    MIN_LEAD,
    Slot,
    SlotRefusal,
    resolve_slot,
)
from calevate_shared.extraction import ExtractionOutput
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.callbacks import service as callbacks
from apps.api.campaigns.business_window import effective_hours_sql
from apps.api.campaigns.scheduling import first_dial_not_before
from apps.api.compliance.trial_access import restricting_trial
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.ingest.lead_policy import (
    DEFAULT_CALLBACK_POLICY,
    DEFAULT_PLAN,
    CallbackPolicy,
    LeadCallPlan,
    load_callback_policy,
    load_plan,
    open_day,
)
from apps.api.ingest.service import normalize_phone

log = get_logger(__name__)


#: A default call-back is not placed in the business's first hour after it opens. With the
#: default hours (09:00-21:00) and grace (two hours) the bounds are 10:00 to 19:00.
OPENING_HOUR: Final = timedelta(hours=1)
#: How far ahead an open day is looked for; the CHECKs keep at least one calling day.
_SEARCH_DAYS: Final = 400


def _shift(clock: time, by: timedelta) -> time:
    minutes = clock.hour * 60 + clock.minute + int(by.total_seconds() // 60)
    minutes = max(0, min(minutes, 23 * 60 + 59))
    return time(minutes // 60, minutes % 60)


def default_bounds(plan: LeadCallPlan, policy: CallbackPolicy) -> tuple[time, time]:
    """The earliest and latest IST clock a call-back nobody named a time for is booked at:
    an hour after the business opens, and its grace before it closes. A day too short for
    both keeps the opening as the earliest."""
    earliest = _shift(plan.hours_start, OPENING_HOUR)
    latest = _shift(plan.hours_end, -timedelta(minutes=policy.grace_minutes))
    latest = max(latest, plan.hours_start)
    return min(earliest, latest), latest


#: What the agent is told the call back is about when it rings. No caller words: the reading
#: holds no note of its own, and a note goes into the agent's instructions.
AFTER_CALL_NOTE: Final = "They asked to continue the conversation on another call."

TimeFrom = Literal["caller", "default"]


@dataclass(frozen=True, slots=True)
class Booked:
    callback_id: UUID
    at: datetime
    time_from: TimeFrom


def _first_open_day(plan: LeadCallPlan, day: date) -> date:
    for offset in range(_SEARCH_DAYS):
        candidate = day + timedelta(days=offset)
        if open_day(plan, candidate):
            return candidate
    return day


def default_slot(
    call_at: datetime,
    *,
    now: datetime,
    plan: LeadCallPlan = DEFAULT_PLAN,
    policy: CallbackPolicy = DEFAULT_CALLBACK_POLICY,
) -> datetime:
    """`policy.default_days` after the call, at the hour of the call inside `default_bounds`,
    on the business's first open day from then.

    Never earlier than `now + MIN_LEAD`, for a call re-read long after it ended.
    """
    earliest, latest = default_bounds(plan, policy)
    at_ist = call_at.astimezone(IST)
    clock = min(max(at_ist.time().replace(second=0, microsecond=0), earliest), latest)
    after = timedelta(days=policy.default_days)
    day = _first_open_day(plan, at_ist.date() + after)
    slot = datetime.combine(day, clock, tzinfo=IST)
    floor = now + MIN_LEAD
    if slot < floor:
        day = _first_open_day(plan, floor.astimezone(IST).date() + after)
        slot = datetime.combine(day, clock, tzinfo=IST)
    return slot.astimezone(UTC)


def caller_slot(
    extraction: ExtractionOutput,
    call_at: datetime,
    *,
    now: datetime,
    plan: LeadCallPlan = DEFAULT_PLAN,
    policy: CallbackPolicy = DEFAULT_CALLBACK_POLICY,
) -> datetime | None:
    """The time the caller named, as a bookable instant; None when they named none or it
    cannot be booked (gone by, more than 30 days out, unreadable).

    A time with no day is the next such time after the call; a day with no time is that day
    at the call's own hour, inside the business's default bounds. A day and time the
    caller named are kept as they named them: the business's days off do not move a
    promise the caller asked for.
    """
    day, clock = extraction.requested_callback_date, extraction.requested_callback_time
    if day is None and clock is None:
        return None
    call_ist = call_at.astimezone(IST)
    if clock is None:
        earliest, latest = default_bounds(plan, policy)
        hour = min(max(call_ist.time(), earliest), latest)
        clock = f"{hour.hour:02d}:{hour.minute:02d}"
    if day is None:
        candidate = datetime.combine(call_ist.date(), time.fromisoformat(clock), tzinfo=IST)
        day = (
            (candidate if candidate > call_ist else candidate + timedelta(days=1))
            .date()
            .isoformat()
        )
    answer: Slot | SlotRefusal = resolve_slot(day, clock, now=now)
    if isinstance(answer, Slot):
        return answer.at_utc
    if answer.alternative is not None:
        return answer.alternative.at_utc
    return None


async def _already_has_one(
    session: AsyncSession, call_id: UUID, engine_call_id: str | None
) -> bool:
    return bool(
        (
            await session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM scheduled_callbacks "
                    "WHERE source_call_id = :cid OR (CAST(:ecid AS text) IS NOT NULL "
                    "AND source_execution_id = :ecid))"
                ),
                {"cid": call_id, "ecid": engine_call_id},
            )
        ).scalar()
    )


def callback_number(data: dict[str, Any]) -> str | None:
    """The call-back number a caller gave (the core `other_number` field), as E.164."""
    from apps.api.forwarding.service import normalize_india

    raw = data.get("other_number")
    return normalize_india(raw) if isinstance(raw, str) and raw.strip() else None


async def number_to_ring(
    session: AsyncSession, call_id: UUID, network_number: str | None, data: dict[str, Any]
) -> str | None:
    """Whom the call back rings: the number the network showed, except on our own forwarding
    test and on the owner's own test call (nobody: there is no caller to follow up, the
    same rule `crm.service.plan_callback` applies), and on a forwarded call that showed the
    business's own number (D-746), where it is the call-back number the caller gave, or
    nobody. Ringing the network's number there would dial the business itself and never
    reach the caller who asked."""
    row = (
        await session.execute(
            text(
                "SELECT caller_id_hidden, forwarding_test_id IS NOT NULL "
                "  OR trial_call OR paid_test_call "
                "FROM calls WHERE id = :cid"
            ),
            {"cid": call_id},
        )
    ).first()
    if row is not None and row[1]:
        return None
    if row is not None and row[0]:
        return callback_number(data)
    # A withheld or malformed number rings nobody, so no call back is promised to it.
    return normalize_phone(network_number) if network_number else None


async def _campaign_hours(session: AsyncSession, call_id: UUID) -> dict[str, object] | None:
    hours = (
        await session.execute(
            text(
                f"SELECT {effective_hours_sql('g')} FROM calls c "
                "JOIN campaigns g ON g.id = c.campaign_id WHERE c.id = :cid"
            ),
            {"cid": call_id},
        )
    ).scalar()
    return hours if isinstance(hours, dict) else None


async def book_requested_callback(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    call_id: UUID,
    engine_call_id: str | None,
    phone_e164: str | None,
    call_at: datetime,
    extraction: ExtractionOutput,
    opted_out: bool,
    now: datetime | None = None,
) -> Booked | None:
    """Book the call back this reading says the caller wants; None when none is booked."""
    if not extraction.callback_requested or opted_out:
        return None
    if extraction.next_step_by == "caller":
        # The same reading says only the caller has something left to do: "I'll call you"
        # read as "call me back" (L5-17). An unwanted outbound call costs more than a
        # missed one the owner still sees as "Needs you".
        return None
    phone_e164 = await number_to_ring(session, call_id, phone_e164, extraction.data)
    if phone_e164 is None:
        return None
    if await restricting_trial(session, tenant_id=tenant_id) is not None:
        return None
    if await _already_has_one(session, call_id, engine_call_id):
        return None
    moment = now or datetime.now(UTC)
    plan = await load_plan(session)
    policy = await load_callback_policy(session)
    named = caller_slot(extraction, call_at, now=moment, plan=plan, policy=policy)
    of = callbacks.PromisedTo(call_id=call_id, agent_id=agent_id, phone_e164=phone_e164)
    if await callbacks.promise_on_another_call(session, of, later=True) is not None:
        # An old call read again: they have asked since, and that promise stands.
        return None
    # They gave no new time, so the one they already have is kept, on this call: booking our
    # default beside it would ring them twice.
    kept = (
        None
        if named is not None
        else await callbacks.promise_on_another_call(session, of, later=False)
    )
    if kept is not None:
        at, booked_by = kept
        time_from: TimeFrom = callbacks.time_from(booked_by) or "caller"
    else:
        at = named or default_slot(call_at, now=moment, plan=plan, policy=policy)
        # A campaign's own hours may be narrower than the platform's window.
        at = first_dial_not_before(at, await _campaign_hours(session, call_id))
        time_from = "caller" if named is not None else "default"
    prefix = (
        callbacks.AFTER_CALL_PREFIX
        if time_from == "caller"
        else callbacks.AFTER_CALL_DEFAULT_PREFIX
    )
    booked = await callbacks.book(
        session,
        callback_id=uuid7(),
        tenant_id=tenant_id,
        agent_id=agent_id,
        source_call_id=call_id,
        source_execution_id=f"{prefix}{call_id}",
        lead_id=None,
        phone_e164=phone_e164,
        requested_at=at,
        booked_at=moment,
        note=AFTER_CALL_NOTE,
        language=None,
    )
    if booked is None:
        return None
    await callbacks.replace_earlier_promises(session, of, callback_id=booked[0])
    log.info(
        "after_call_callback_booked",
        extra={
            "tenant_id": str(tenant_id),
            "call_id": str(call_id),
            "callback_id": str(booked[0]),
            "time_from": time_from,
        },
    )
    return Booked(callback_id=booked[0], at=booked[1], time_from=time_from)


__all__ = [
    "AFTER_CALL_NOTE",
    "Booked",
    "book_requested_callback",
    "callback_number",
    "caller_slot",
    "default_bounds",
    "default_slot",
    "number_to_ring",
]
