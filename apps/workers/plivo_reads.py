"""Daily reads of our Plivo account, and the contact-line lookup a campaign upload queues.

    sweep_carrier_recordings  daily — alarms on any recording Plivo holds (WP5)
    check_carrier_prices      daily — Plivo's published India prices against the attested (WP4)
    look_up_campaign_lines    from the outbox — what kind of line each new contact is (WP3)

None of them writes a cost, deletes anything at Plivo, or logs a number or a recording URL.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.cost_attestations import attested_cost
from apps.api.billing.engine_minutes import CARRIER_RATE_KEY, attested_minute_prices
from apps.api.campaigns import line_types
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import VendorAmount
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.carriers import carrier
from apps.api.engine.plivo_reads import (
    LookupRefusedError,
    PriceList,
    india_price_list,
    list_recordings,
    lookup,
)
from apps.api.engine.plivo_units import CURRENCY_WORDS, likely_currency, plivo_inr_per_usd
from apps.api.ops.carrier_list_price import ListPriceReading, keep

log = get_logger(__name__)

#: `campaigns/line_types.LOOKUP_JOB`, the name the upload queues it under.
LOOKUP_JOB: Final = "look_up_campaign_lines"
#: Seconds one run spends looking numbers up before it queues the rest, inside arq's 300 s.
LOOKUP_BUDGET_S: Final = 200.0
#: Call ids an alarm names; the count says how many there are in all.
NAMED_IDS: Final = 10
#: The engine whose carrier-only minute is Plivo's line.
_OWN_LOOP: Final = "pipecat"
#: Attestations are in rupees (`billing/cost_attestations`, `billing/engine_minutes`).


# --- recordings ------------------------------------------------------------------------------


async def sweep_carrier_recordings(ctx: dict[str, Any]) -> str:
    """`none`, `found`, or `skipped` where no Plivo keys are saved."""
    del ctx
    if not carrier("plivo").ready():
        return "skipped"
    listed = await list_recordings(now=datetime.now(UTC))
    if not listed.total:
        log.info("carrier_recordings_none")
        return "none"
    call_ids = sorted({r.call_id for r in listed.recordings if r.call_id})
    named = ", ".join(call_ids[:NAMED_IDS])
    more = len(call_ids) - NAMED_IDS
    alert(
        "CORE_LOGIC",
        "plivo_recordings_found",
        detail=(
            f"Plivo holds {listed.total} call recording(s) from the last 29 days, on call(s) "
            f"{named or 'unnamed'}{f' and {more} more' if more > 0 else ''}. We never ask it to "
            "record, and its recording links are public unless HTTP Auth on recordings is on. "
            "Find what recorded them, then delete each from Carrier recordings in the console."
        ),
        count=str(listed.total),
    )
    return "found"


# --- prices ----------------------------------------------------------------------------------


def _unit_question(
    listed: PriceList, compared: Sequence[tuple[str, VendorAmount | None, Decimal | None]]
) -> str | None:
    """Why the list cannot be compared yet, or None when it can: nobody has said what it is in,
    it is in dollars with no rate to turn them, or its figures sit where the other currency
    would put them."""
    if listed.currency is None:
        asked = "nobody has said which currency Plivo's price list is in for our account."
    elif listed.currency == "USD" and plivo_inr_per_usd() is None:
        return "they are in dollars and Plivo's rupees for one dollar are not recorded."
    else:
        asked = f"they are recorded as {CURRENCY_WORDS[listed.currency]}."
    likely = next(
        (
            found
            for _, figure, attested in compared
            if figure is not None
            and attested is not None
            and (found := likely_currency(figure.figure, attested)) is not None
        ),
        None,
    )
    if listed.currency is not None and likely in (None, listed.currency):
        return None
    looks = f" Beside the attested rates they look like {CURRENCY_WORDS[likely]}." if likely else ""
    return (
        f"{asked}{looks} Compare them with the prices in Plivo's console and set Currency of "
        "Plivo's price list for our account in Platform configuration."
    )


def _stated(amount: VendorAmount | None) -> str | None:
    return None if amount is None else str(amount.figure)


def _drifted(listed: Decimal | None, attested: Decimal | None, pct: int) -> bool:
    if listed is None or attested is None or attested <= 0:
        return False
    return abs(listed - attested) * 100 > attested * pct


async def _attested(session: AsyncSession, at: datetime) -> tuple[Decimal | None, Decimal | None]:
    minute = (await attested_minute_prices(session, engine=_OWN_LOOP, at=at)).get(CARRIER_RATE_KEY)
    rent = await attested_cost(session, subject="carrier_number_month", at=at)
    return (
        None if minute is None else minute.inr_per_min,
        None if rent is None else rent.value,
    )


async def check_carrier_prices(ctx: dict[str, Any]) -> str:
    """`same`, `drift`, `not_compared`, or `skipped` where no Plivo keys are saved.

    Plivo's figures are kept as stated for the price screen whatever the outcome. They are
    compared in rupees, and only once it is known what they are in.
    """
    del ctx
    if not carrier("plivo").ready():
        return "skipped"
    now = datetime.now(UTC)
    listed = await india_price_list()
    await keep(
        ListPriceReading(
            inbound_per_min=_stated(listed.inbound_per_min),
            outbound_per_min=_stated(listed.outbound_per_min),
            number_month=_stated(listed.number_month),
            currency=listed.currency,
            currency_from=listed.currency_from,
            read_at=now.isoformat(),
        )
    )
    async with untenanted_session() as session:
        minute, rent = await _attested(session, now)
    compared = (
        ("outbound minute", listed.outbound_per_min, minute),
        ("inbound minute", listed.inbound_per_min, minute),
        ("number rent", listed.number_month, rent),
    )
    question = _unit_question(listed, compared)
    if question is not None:
        alert(
            "CORE_LOGIC",
            "plivo_price_not_compared",
            detail="Plivo's published India prices were read but not compared with the attested "
            f"rates: {question}",
            currency=listed.currency or "unknown",
        )
        return "not_compared"
    pct, rate = get_settings().plivo_price_drift_pct, plivo_inr_per_usd()
    moved = [
        f"{name} ₹{rupees} against ₹{attested} attested"
        for name, figure, attested in compared
        if _drifted(rupees := None if figure is None else figure.in_rupees(rate), attested, pct)
    ]
    if not moved:
        log.info("carrier_prices_same", extra={"minute_attested": minute is not None})
        return "same"
    alert(
        "CORE_LOGIC",
        "plivo_price_drift",
        detail=(
            f"Plivo's published India price differs from the attested one by more than {pct}%: "
            f"{'; '.join(moved)}. Check the latest invoice and record a new rate if it changed. "
            "Plivo's list price is never used as a cost."
        ),
        figures=str(len(moved)),
    )
    return "drift"


# --- line lookup -----------------------------------------------------------------------------


async def look_up_campaign_lines(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Look up each of a campaign's numbers not already known, once. `off`, `done`, `more`
    (the budget ran out and the rest is queued), or `stood_down`."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    campaign_id = UUID(str(payload["campaign_id"]))
    async with untenanted_session() as glob:
        if not await line_types.lookup_switched_on(glob):
            return "off"
    async with tenant_session(tenant_id) as session:
        phones = await line_types.campaign_numbers(session, campaign_id)
    known = await line_types.known_types(tenant_id, phones)
    started = time.monotonic()
    looked = 0
    for phone in phones:
        if phone in known:
            continue
        if time.monotonic() - started > LOOKUP_BUDGET_S:
            await enqueue(
                LOOKUP_JOB,
                payload,
                job_id=job_id_for(LOOKUP_JOB, str(campaign_id), str(looked), str(time.time_ns())),
            )
            log.info("contact_lines_continued", extra={"campaign_id": str(campaign_id)})
            return "more"
        try:
            answered = await lookup().line_type(phone)
        except LookupRefusedError as exc:
            await _stand_down(campaign_id, reason=str(exc))
            return "stood_down"
        await line_types.remember(tenant_id, phone, answered.line_type)
        looked += 1
    log.info(
        "contact_lines_looked_up",
        extra={"campaign_id": str(campaign_id), "looked_up": looked, "known": len(known)},
    )
    return "done"


async def _stand_down(campaign_id: UUID, *, reason: str) -> None:
    async with untenanted_session() as glob:
        first = await line_types.stand_down(glob)
    log.warning(
        "contact_lines_stood_down", extra={"campaign_id": str(campaign_id), "reason": reason}
    )
    if first:
        alert(
            "CORE_LOGIC",
            "plivo_lookup_stood_down",
            detail=(
                f"Plivo's Lookup refused a number ({reason}), so checking campaign numbers for "
                "landlines has stopped. Try one Indian number in Plivo's console; switch "
                "'Check which campaign numbers are landlines' off and on to start again."
            ),
        )


__all__ = [
    "LOOKUP_BUDGET_S",
    "LOOKUP_JOB",
    "NAMED_IDS",
    "check_carrier_prices",
    "look_up_campaign_lines",
    "sweep_carrier_recordings",
]
