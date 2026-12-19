"""What Plivo says each call cost, kept beside our own attested cost and compared once a day.

Our cost of a call comes only from prices an operator attested (`billing/engine_minutes`), and
that stays the one figure that reaches `unit_cost_paid` (hard rule 7). Plivo's own charge is a
vendor fact: it is kept with the call's sealed facts (`voice_records.ChargedFacts`), and in a
day's ledger in Redis that `check_carrier_charges` reads the next morning. The ledger is what
makes a day comparable without a migration or a fleet-wide unsealing walk; a ledger lost with
Redis leaves that day unchecked, never wrongly checked.

Where the charge comes from:

* the hangup notice's `TotalCost`, where Plivo sends it (`voice/xml/overview`, "Completed Call
  Parameters"), kept until the record is read; the Make Call page's list of hangup parameters
  does not name it, so it is not relied on (both read 11 Dec 2026);
* the call record (`GET /Call/{uuid}/`, `total_amount`) plus the `billed_amount` of each of the
  call's audio streams, which Plivo bills apart from the call (`GET /Call/{uuid}/Stream/`), read
  by `read_carrier_charge` a few minutes after every answered call, never on voice-runtime's
  request path. The two together are Plivo's whole charge and replace the notice's.

THE CHECK. Yesterday's (IST) calls whose charge is known are priced at our attested line minute
(`carrier` rate key: the phone line alone) on our 30-second pulse, and the two totals compared in
rupees. A call with no attested line price at its instant is left out and counted. A gap above
`carrier_charge_tolerance_pct` alarms.

THE UNIT COMES FIRST. Plivo names no currency for a call's charge and documents a stream's in
dollars (`engine/plivo_units`), so nothing is judged until an operator has confirmed the first.
While they have not, and whenever the figure sits where the other currency would put it, the
check raises `carrier_unit_not_confirmed` and asks, rather than reporting a billing fault that is
only a unit. The ledger keeps figures as stated and names them when they are compared, so
confirming or correcting the unit applies to every day still held.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final, cast
from uuid import UUID

from arq import Retry
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.backoff import ladder_delay_s

from apps.api.billing.engine_minutes import (
    CARRIER_RATE_KEY,
    PULSE_SECONDS,
    EngineMinutePrice,
    attested_minute_prices,
    billed_minutes,
)
from apps.api.billing.plans import IST
from apps.api.billing.rates import ROUNDING
from apps.api.campaigns.carrier_accounts import subaccount_of
from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, enqueue, job_id_for, job_try
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import VendorAmount
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import CarrierCharge, CarrierEvent, read_plivo_charge
from apps.api.engine.plivo_units import (
    CURRENCY_WORDS,
    DOCUMENTED,
    confirmed_currency,
    likely_currency,
    plivo_inr_per_usd,
)
from apps.api.engine.voice_records import CallRow, ChargedFacts

log = get_logger(__name__)

JOB: Final = "read_carrier_charge"
#: Plivo writes the call record after the call; a read this long after it finds it.
FIRST_READ_AFTER: Final = timedelta(minutes=2)
_RETRY_AFTER_S: Final = (300.0, 1800.0)
#: A day's ledger outlives the morning it is checked, for a check that runs late.
LEDGER_KEPT_S: Final = 8 * 24 * 3600
CHECK_HOUR: Final = 6
CHECK_MINUTE: Final = 22
_ENGINE: Final = "pipecat"
_PRICE_Q: Final = Decimal("0.01")


def ledger_key(day: date) -> str:
    return f"whyb:carrier:plivo:charges:{day.isoformat()}"


def _day_of(at: datetime) -> date:
    return at.astimezone(IST).date()


async def _ledger(call_id: UUID, charge: CarrierCharge, *, seconds: int, at: datetime) -> None:
    """The whole charge (record and streams) replaces any earlier figure; nothing replaces it."""
    key = ledger_key(_day_of(at))
    entry = json.dumps(
        {
            "call": str(charge.amount.figure),
            "streams": None if charge.streams is None else str(charge.streams.figure),
            "seconds": seconds,
            "at": at.isoformat(),
            "source": charge.source,
        }
    )
    try:
        redis = get_redis()
        if charge.source == "whole":
            await cast("Awaitable[int]", redis.hset(key, str(call_id), entry))
        else:
            await cast("Awaitable[bool]", redis.hsetnx(key, str(call_id), entry))
        await redis.expire(key, LEDGER_KEPT_S)
    except Exception as exc:
        log.warning(
            "carrier_charge_not_ledgered",
            extra={"call_id": str(call_id), "error": type(exc).__name__},
        )


#: Which figure a later one replaces: the whole charge replaces anything, the record alone the
#: notice's.
_RANK: Final = {"callback": 0, "record": 1, "whole": 2}


def _replaces(new: str, held: str | None) -> bool:
    return held is None or new == "whole" or _RANK[new] > _RANK.get(held, 0)


async def note_charge(
    session: AsyncSession, row: CallRow, charge: CarrierCharge, *, seconds: int, at: datetime
) -> None:
    """Keep Plivo's charge with the call (locked by the caller) and in its day's ledger."""
    if row.dial_sealed is not None:
        facts = row.facts()
        if _replaces(charge.source, facts.charged.source if facts.charged else None):
            stated = ChargedFacts(
                amount=str(charge.amount.figure),
                currency=charge.amount.currency,
                rate=None if charge.rate is None else str(charge.rate.figure),
                billed_s=charge.billed_s,
                source=charge.source,
                streams=None if charge.streams is None else str(charge.streams.figure),
            )
            await records.save_facts(session, facts.model_copy(update={"charged": stated}), row.id)
    await _ledger(row.id, charge, seconds=seconds, at=at)


async def on_call_over(session: AsyncSession, row: CallRow, event: CarrierEvent) -> None:
    """Asked by `voice_calls.apply_event` for every call the phone company says is over."""
    if row.carrier != "plivo":
        return
    seconds = event.duration_s or row.carrier_s or 0
    at = event.ended_at or datetime.now(UTC)
    if event.charged is not None:
        await note_charge(session, row, event.charged, seconds=seconds, at=at)
    if not seconds or not event.carrier_call_id:
        # Unanswered and failed calls are not billed (`voice/api/calls`, "Billing").
        return
    try:
        await enqueue(
            JOB,
            {
                "tenant_id": str(row.tenant_id),
                "call_id": str(row.id),
                "carrier_call_id": event.carrier_call_id,
                "seconds": seconds,
                "at": at.isoformat(),
            },
            job_id=job_id_for(JOB, str(row.id)),
            _defer_by=FIRST_READ_AFTER,
        )
    except Exception as exc:
        # The call is settled either way; only its comparison is lost.
        log.warning(
            "carrier_charge_not_queued", extra={"call_id": str(row.id), "error": type(exc).__name__}
        )


async def read_carrier_charge(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Plivo's whole charge for one call: its record and its streams."""
    tenant_id, call_id = UUID(str(payload["tenant_id"])), UUID(str(payload["call_id"]))
    carrier_call_id = str(payload["carrier_call_id"])
    try:
        stated = await read_plivo_charge(carrier_call_id)
        if stated is None and (sub := await subaccount_of(tenant_id)) is not None:
            # A call to a client's number is its sub-account's (D-1126): read as that account.
            stated = await read_plivo_charge(carrier_call_id, subaccount=sub)
        outcome = "not_stated"
    except ProblemError as exc:
        stated, outcome = None, f"unread:{exc.code}"
    if stated is None:
        if job_try(ctx) < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, job_try(ctx)))
        log.info("carrier_charge_not_read", extra={"call_id": str(call_id), "outcome": outcome})
        return outcome
    async with tenant_session(tenant_id) as session:
        row = await records.load_call(session, call_id, lock=True)
        if row is None:
            return "no_call"
        await note_charge(
            session,
            row,
            stated,
            seconds=int(payload.get("seconds") or 0),
            at=datetime.fromisoformat(str(payload["at"])),
        )
    return "noted"


# --- the morning's comparison ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Entry:
    call: Decimal
    streams: Decimal
    seconds: int
    at: datetime


def _entry(raw: str) -> _Entry | None:
    try:
        held = json.loads(raw)
        at = datetime.fromisoformat(str(held["at"]))
        call, streams = Decimal(str(held["call"])), Decimal(str(held.get("streams") or 0))
        return _Entry(call, streams, max(0, int(held["seconds"])), at) if at.tzinfo else None
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return None


async def _line_price(session: AsyncSession, at: datetime) -> EngineMinutePrice | None:
    return (await attested_minute_prices(session, engine=_ENGINE, at=at)).get(CARRIER_RATE_KEY)


@dataclass(frozen=True, slots=True)
class DayCompared:
    #: The calls' charges and their streams', each summed as Plivo stated it.
    calls: VendorAmount
    streams: VendorAmount
    #: The same calls at our attested line price, in rupees.
    ours: Decimal
    compared: int
    unpriced: int

    def plivo_inr(self) -> Decimal | None:
        """Plivo's whole charge in rupees; None while a unit or Plivo's rate is not confirmed."""
        rate = plivo_inr_per_usd()
        calls, streams = self.calls.in_rupees(rate), self.streams.in_rupees(rate)
        return None if calls is None or streams is None else calls + streams


async def compare_day(day: date) -> DayCompared | None:
    """None when the day's ledger holds nothing, or cannot be read."""
    try:
        raw = await cast("Awaitable[dict[str, str]]", get_redis().hgetall(ledger_key(day)))
    except Exception as exc:
        log.warning("carrier_charges_unread", extra={"error": type(exc).__name__})
        return None
    entries = [found for value in raw.values() if (found := _entry(value)) is not None]
    if not entries:
        return None
    calls = streams = ours = Decimal(0)
    compared = unpriced = 0
    async with untenanted_session() as session:
        latest = await _line_price(session, max(entry.at for entry in entries))
        # One read covers the day unless the price changed during it.
        whole_day = latest is not None and latest.effective_from <= min(e.at for e in entries)
        for entry in entries:
            price = latest if whole_day else await _line_price(session, entry.at)
            if price is None:
                unpriced += 1
                continue
            minutes = billed_minutes(Decimal(entry.seconds), pulse_s=PULSE_SECONDS[_ENGINE])
            ours += minutes * price.inr_per_min
            calls += entry.call
            streams += entry.streams
            compared += 1
    return DayCompared(
        calls=VendorAmount(calls, confirmed_currency("charge")),
        streams=VendorAmount(streams, DOCUMENTED),
        ours=ours,
        compared=compared,
        unpriced=unpriced,
    )


def _gap_pct(plivo: Decimal, ours: Decimal) -> Decimal | None:
    """None when there is nothing on our side to measure the gap against."""
    if ours == 0:
        return None
    return (abs(plivo - ours) / ours * 100).quantize(_PRICE_Q, rounding=ROUNDING)


def _unit_question(found: DayCompared) -> str | None:
    """What an operator has to settle before this day can be judged; None when nothing is."""
    confirmed = found.calls.currency
    likely = likely_currency(found.calls.figure, found.ours)
    if confirmed is None and found.calls.figure > 0:
        said = "nobody has recorded what Plivo's call charges are counted in"
    elif confirmed is not None and likely not in (None, confirmed):
        said = f"they are recorded as {CURRENCY_WORDS[confirmed]}"
    elif found.plivo_inr() is None:
        return (
            "part of them is in dollars and Plivo's rupees for one dollar are not recorded. Set "
            "that in the phone carrier step"
        )
    else:
        return None
    looks = {
        None: "",
        "USD": ", and this looks like dollars, not rupees",
        "INR": ", and this looks like rupees, not dollars",
    }[likely]
    return (
        f"{said}{looks}. Compare one of these calls with the same call in Plivo's console, then "
        "set What Plivo's call charges are counted in, in the phone carrier step"
    )


async def check_carrier_charges(ctx: dict[str, Any]) -> str:
    """Each morning: yesterday's charges from Plivo against our attested line price."""
    del ctx
    day = (datetime.now(IST) - timedelta(days=1)).date()
    found = await compare_day(day)
    if found is None:
        return "nothing"
    episode = f"carrier-charges:{day.isoformat()}"
    if found.compared == 0:
        alert(
            "CORE_LOGIC",
            "carrier_charges_unchecked",
            detail=f"Plivo stated its charge for {found.unpriced} call(s) on {day.isoformat()}, "
            "and no price is attested for the phone line alone, so nothing could be compared. "
            "Attest the line minute on the own call loop's price step.",
            episode=episode,
        )
        return "unpriced"
    ours = found.ours.quantize(_PRICE_Q, rounding=ROUNDING)
    question = _unit_question(found)
    if question is not None:
        alert(
            "CORE_LOGIC",
            "carrier_unit_not_confirmed",
            detail=f"Plivo stated {found.calls.figure} for {found.compared} call(s) on "
            f"{day.isoformat()}, where our attested line price makes {ours} rupees. The two were "
            f"not compared: {question}.",
            episode="plivo:charge-unit",
        )
        return "unit_not_confirmed"
    resolve_alert("CORE_LOGIC", "carrier_unit_not_confirmed", episode="plivo:charge-unit")
    plivo = found.plivo_inr()
    assert plivo is not None, "a day with no question left is in rupees"
    tolerance = Decimal(get_settings().carrier_charge_tolerance_pct)
    gap = _gap_pct(plivo, found.ours)
    if gap is not None and gap <= tolerance:
        return f"within:{gap}"
    if gap is None and plivo == 0:
        return "within:0"
    alert(
        "CORE_LOGIC",
        "carrier_charge_variance",
        detail=f"On {day.isoformat()} Plivo charged {plivo.quantize(_PRICE_Q, rounding=ROUNDING)} "
        f"rupees for {found.compared} call(s); our attested line price makes {ours} rupees of the "
        "same calls"
        + (f", {gap}% apart" if gap is not None else "")
        + f", more than the {tolerance}% allowed."
        + (
            f" {found.unpriced} call(s) had no attested line price and are left out."
            if found.unpriced
            else ""
        )
        + " Compare Plivo's invoice with the attested line price.",
        episode=episode,
    )
    return f"apart:{gap}"


__all__ = [
    "CHECK_HOUR",
    "CHECK_MINUTE",
    "JOB",
    "DayCompared",
    "check_carrier_charges",
    "compare_day",
    "ledger_key",
    "note_charge",
    "on_call_over",
    "read_carrier_charge",
]
