"""Operator-attested per-minute engine prices (D-678) and the cost inputs beside them (D-840).

    GET  /v1/ops/engine-minute-prices                   every engine priced by the minute,
                                                         every rate key, attested or not, and
                                                         every attested cost input
    POST /v1/ops/engine-minute-prices/{engine}/{rate}   attest one; step-up
                                                         `attest_engine_minute_price:<engine>:<rate>`
    POST /v1/ops/cost-attestations/{subject}            attest the gateway fee or a number
                                                         rent; step-up
                                                         `attest_cost:<subject>`

The same act as the TTS price on `ops/model_price_routes.py` — an operator reads a figure
off an invoice this deployment cannot fetch and puts their name to it — with the same
permission, step-up, audit-in-transaction and append-only history. Its own module because
the subject is an ENGINE's minute, not a model's token or a voice's character. The cost
inputs (`billing/cost_attestations`) share it because an operator reads a number's rent and
the gateway fee from the same invoices as the minutes.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES

from apps.api.billing.cost_attestations import (
    COST_SUBJECTS,
    FRACTION_SUBJECTS,
    GNANI_VOICE_SUBJECT,
    INR_PER_KCHAR_SUBJECTS,
    SUBJECT_LABELS,
    USD_PER_MINUTE_SUBJECTS,
    AttestedCost,
    attest_cost,
    attested_costs,
    parse_cost_value,
)
from apps.api.billing.display import fixed_point, typed_figure
from apps.api.billing.engine_minutes import (
    ATTESTED_MINUTE_ENGINES,
    CARRIER_RATE_KEY,
    PULSE_SECONDS,
    EngineMinutePrice,
    attest_engine_minute_price,
    attested_minute_prices,
    clear_rate_key,
    client_rungs,
    hosting_is_apart,
    priced_rate_keys,
)
from apps.api.billing.floor_inputs import floor_inputs
from apps.api.billing.own_stack_costs import (
    GNANI_PAGE,
    GNANI_READ_ON,
    GNANI_SPEECH_INR_PER_KCHAR,
    READ_ON,
    MinutePart,
    carrier_parts,
    minute_parts,
    parts_total,
)
from apps.api.billing.rates import MONEY_Q, ROUNDING, VOICE_TIER_LABELS, FloorInputs
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import HAS_UTC_INSTANT
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.ops.carrier_list_price import ListPriceReading, last_reading

router = APIRouter(prefix="/v1/ops/engine-minute-prices", tags=["ops"])
cost_router = APIRouter(prefix="/v1/ops/cost-attestations", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
PriceOperator = Annotated[Principal, Depends(requires("platform:config", realm="admin"))]
EngineId = Annotated[str, Path(max_length=32, pattern=r"^[a-z][a-z0-9_-]*$")]
RateKeyId = Annotated[str, Path(max_length=32, pattern=r"^[a-z][a-z0-9_]*$")]
SubjectId = Annotated[str, Path(max_length=40, pattern=r"^[a-z][a-z0-9_]*$")]

# NUMERIC(12,6): six integer digits.
_MAX_PRICE = Decimal("1000000")


def engine_minute_confirmation(engine: str, rate_key: str) -> str:
    """The step-up string, bound to the engine AND the rate so a captured header cannot
    re-price another tier."""
    return f"attest_engine_minute_price:{engine}:{rate_key}"


def cost_confirmation(subject: str) -> str:
    """The step-up string for one cost input, bound to its subject."""
    return f"attest_cost:{subject}"


class MinutePartOut(BaseModel):
    """One vendor's published part of a minute on an engine that runs on our own keys."""

    model_config = ConfigDict(extra="forbid")

    label: str
    #: The figure as the vendor states it.
    published: str
    #: That figure as rupees for one call minute, at today's dollar and our agents' speaking rate.
    inr_per_min: str
    source: str
    note: str | None


class EngineMinutePriceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    engine: str
    rate_key: str
    #: What a billed minute costs us, the figure metered, as a decimal string; null while
    #: unattested.
    inr_per_min: str | None
    effective_from: str | None
    attested_at: str | None
    source_note: str | None
    #: Whether a minute on this rate may be sold (hard rule 7's one door).
    billable: bool
    #: The step a call on this rate is billed in, in seconds (`engine_minutes.PULSE_SECONDS`),
    #: so the panel states it rather than a copy.
    billed_in_seconds: int
    #: The client price rung a minute on this rate is sold on ("Clear"), or null when no
    #: client is sold this rate (the carrier's line).
    sold_as: str | None
    #: The vendors' published parts this rate has to cover (`own_stack_costs`). Shown
    #: beside the box so an operator knows what to add up from the invoices. Never metered.
    published_parts: list[MinutePartOut]
    #: Those parts added up, in rupees a minute; null when there are none.
    published_total_inr: str | None
    #: Where a minute runs is paid for beside it: Pipecat Cloud's is added to the calls that ran
    #: there, so this figure leaves hosting out (`engine_minutes.hosting_is_apart`).
    hosting_apart: bool
    #: The figure in force was recorded before that and still holds hosting.
    includes_hosting: bool


class CostAttestationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    #: What the figure is, naming the vendor (admin realm only).
    label: str
    #: `percent` for a fee, typed and shown in percent; `inr_per_month` for a rent;
    #: `usd_per_min` for a hosting minute; `inr_per_kchar` for a voice's characters.
    unit: Literal["percent", "inr_per_month", "usd_per_min", "inr_per_kchar"]
    #: The figure in force, in `unit`, as a decimal string; null while unattested.
    value: str | None
    effective_from: str | None
    attested_at: str | None
    source_note: str | None
    #: What the vendor publishes, in `unit` and before GST, with the day it was read and where;
    #: null where none is on a page we read. Shown beside the box, never metered.
    published: str | None = None
    published_read_on: str | None = None
    published_source: str | None = None


class CarrierListPriceOut(BaseModel):
    """Plivo's published India prices as last read (`ops/carrier_list_price`). Shown beside the
    attested carrier minute and number rent; never a cost (hard rule 7)."""

    model_config = ConfigDict(extra="forbid")

    #: Decimal strings exactly as Plivo stated them, in `currency`; never converted.
    inbound_per_min: str | None
    outbound_per_min: str | None
    number_month: str | None
    #: Null while nobody knows: Plivo's answer names no currency.
    currency: str | None
    #: `answer` (Plivo said), `console` (an operator set it), or null.
    currency_from: str | None
    read_at: str


class EngineMinutePricesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prices: list[EngineMinutePriceOut]
    #: The engine new work goes to. The others' rates are recorded before a switch to them.
    engine_in_use: str
    #: The day the published parts were read on their vendors' pages.
    parts_read_on: str
    #: Every cost input (D-840), attested or not, in `COST_SUBJECTS` order.
    costs: list[CostAttestationOut]
    #: Plivo's list price for the carrier minute and number rent, or null before a reading.
    carrier_list_price: CarrierListPriceOut | None = None
    as_of: str


class _AttestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_from: Annotated[datetime, HAS_UTC_INSTANT] | None = None
    #: The invoice or written quote the figure was read from.
    source_note: str = Field(min_length=3, max_length=500)

    @field_validator("source_note")
    @classmethod
    def _not_whitespace(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("say where this figure came from — the invoice or written quote")
        return stripped

    @field_validator("effective_from")
    @classmethod
    def _tz_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("effective_from must carry a timezone")
        return value


class EngineMinutePriceAttestIn(_AttestIn):
    #: What a billed minute costs us, as a decimal STRING, never a JSON number (hard rule 7).
    inr_per_min: str = Field(max_length=32)


class CostAttestIn(_AttestIn):
    #: The figure as a decimal STRING: a fee in PERCENT ("2.36"), a rent in rupees a month.
    value: str = Field(max_length=32)


def _sold_as(engine: str, rate_key: str) -> str | None:
    tier = (client_rungs(engine) or {}).get(rate_key)
    return None if tier is None else VOICE_TIER_LABELS[tier]


def _percent(fee: Decimal) -> str:
    return format((fee * 100).normalize(), "f")


def _parts(engine: str, rate_key: str, inputs: FloorInputs | None) -> tuple[MinutePart, ...]:
    if engine not in OWN_KEY_ENGINES or inputs is None:
        return ()
    if rate_key == CARRIER_RATE_KEY:
        return carrier_parts(engine)
    if hosting_is_apart(engine):
        inputs = replace(inputs, loop_hosted=False)
    return minute_parts(engine, clear=rate_key == clear_rate_key(engine), inputs=inputs)


def _rupees(value: Decimal) -> str:
    return str(value.quantize(MONEY_Q, rounding=ROUNDING))


def _row(
    engine: str,
    rate_key: str,
    price: EngineMinutePrice | None,
    inputs: FloorInputs | None = None,
) -> EngineMinutePriceOut:
    parts = _parts(engine, rate_key, inputs)
    apart = hosting_is_apart(engine) and rate_key != CARRIER_RATE_KEY
    return EngineMinutePriceOut(
        engine=engine,
        rate_key=rate_key,
        inr_per_min=fixed_point(price.inr_per_min) if price else None,
        effective_from=price.effective_from.isoformat() if price else None,
        attested_at=price.attested_at.isoformat() if price else None,
        source_note=price.source_note if price else None,
        billable=price is not None,
        billed_in_seconds=PULSE_SECONDS[engine],
        sold_as=_sold_as(engine, rate_key),
        published_parts=[
            MinutePartOut(
                label=part.label,
                published=part.published,
                inr_per_min=_rupees(part.inr_per_min),
                source=part.source,
                note=part.note,
            )
            for part in parts
        ],
        published_total_inr=_rupees(parts_total(parts)) if parts else None,
        hosting_apart=apart,
        includes_hosting=apart and price is not None and price.includes_hosting,
    )


def _cost_row(subject: str, attested: AttestedCost | None) -> CostAttestationOut:
    fraction = subject in FRACTION_SUBJECTS
    value: str | None = None
    if attested is not None:
        value = _percent(attested.value) if fraction else typed_figure(attested.value)
    unit: Literal["percent", "inr_per_month", "usd_per_min", "inr_per_kchar"] = (
        "percent"
        if fraction
        else "usd_per_min"
        if subject in USD_PER_MINUTE_SUBJECTS
        else "inr_per_kchar"
        if subject in INR_PER_KCHAR_SUBJECTS
        else "inr_per_month"
    )
    return CostAttestationOut(
        subject=subject,
        label=SUBJECT_LABELS[subject],
        unit=unit,
        value=value,
        effective_from=attested.effective_from.isoformat() if attested else None,
        attested_at=attested.attested_at.isoformat() if attested else None,
        source_note=attested.source_note if attested else None,
        **(
            {
                "published": str(GNANI_SPEECH_INR_PER_KCHAR),
                "published_read_on": GNANI_READ_ON.isoformat(),
                "published_source": GNANI_PAGE,
            }
            if subject == GNANI_VOICE_SUBJECT
            else {}
        ),
    )


def parse_minute_rate(raw: str) -> Decimal:
    """An operator's typed per-minute figure as an exact Decimal, or this route's refusal.
    Pip's attestation (`copilot/admin_actions.py`) parses through here too."""
    try:
        value = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        value = Decimal("NaN")
    exponent = value.as_tuple().exponent if value.is_finite() else None
    if (
        not value.is_finite()
        or value <= 0
        or value >= _MAX_PRICE
        or (isinstance(exponent, int) and -exponent > 6)
    ):
        raise ProblemError(
            kind="validation",
            code="engine_minute_price_invalid",
            title="That is not a valid price",
            detail="Rupees per billed minute: a positive decimal with at most six decimals.",
            remediation="Type the figure from the invoice, like 1.00 or 2.50.",
        )
    return value


def _require_operator(principal: Principal) -> object:
    if principal.user_id is None:
        raise ProblemError(
            kind="auth",
            code="engine_minute_price_actor_unknown",
            title="This session has no admin identity",
            detail="A price attestation has to be attributable to an operator.",
        )
    return principal.user_id


@router.get(
    "",
    response_model=EngineMinutePricesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Every engine priced by the minute, each rate's attested price, and the fees",
)
async def list_engine_minute_prices(
    session: GlobalSession, _: PriceOperator
) -> EngineMinutePricesOut:
    at = datetime.now(UTC)
    costs = await attested_costs(session, at=at)
    rows: list[EngineMinutePriceOut] = []
    for engine in sorted(ATTESTED_MINUTE_ENGINES):
        attested = await attested_minute_prices(session, engine=engine, at=at)
        inputs = await floor_inputs(session, engine=engine, at=at)
        rows.extend(
            _row(engine, key, attested.get(key), inputs) for key in priced_rate_keys(engine)
        )
    return EngineMinutePricesOut(
        prices=rows,
        engine_in_use=get_settings().engine,
        parts_read_on=READ_ON.isoformat(),
        costs=[_cost_row(subject, costs.get(subject)) for subject in COST_SUBJECTS],
        carrier_list_price=_list_price(await last_reading()),
        as_of=at.isoformat(),
    )


def _list_price(reading: ListPriceReading | None) -> CarrierListPriceOut | None:
    return None if reading is None else CarrierListPriceOut(**asdict(reading))


@router.post(
    "/{engine}/{rate_key}",
    response_model=EngineMinutePriceOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Attest one engine rate per billed minute (step-up confirmed, audited)",
    description=(
        "Records what a billed minute of that rung costs us across its vendors, which "
        "`published_parts` lists, as a NEW effective-dated row. It is the figure metered. "
        "Requires `X-Confirm-Action: attest_engine_minute_price:<engine>:<rate_key>`. "
        "Until a rate exists, minutes on it are not offered and any that run are metered with "
        "no cost and alarmed."
    ),
)
async def attest_engine_minute(
    payload: EngineMinutePriceAttestIn,
    session: GlobalSession,
    request: Request,
    principal: PriceOperator,
    engine: EngineId,
    rate_key: RateKeyId,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineMinutePriceOut:
    step_up.require(x_confirm_action, engine_minute_confirmation(engine, rate_key))
    actor = _require_operator(principal)
    attested = await attest_engine_minute_price(
        session,
        engine=engine,
        rate_key=rate_key,
        inr_per_min=parse_minute_rate(payload.inr_per_min),
        effective_from=payload.effective_from or datetime.now(UTC),
        source_note=payload.source_note,
        actor_id=actor,
    )
    await write_audit(
        session,
        action="platform.engine_minute_price_attested",
        actor=principal,
        object_type="platform_engine_minute_prices",
        object_id=f"{engine}:{rate_key}",
        ip=client_request_ip(request),
        summary={
            "engine": engine,
            "rate_key": rate_key,
            "inr_per_min": fixed_point(attested.inr_per_min),
            "effective_from": attested.effective_from.isoformat(),
            "source_note": attested.source_note,
        },
    )
    now = datetime.now(UTC)
    current = (await attested_minute_prices(session, engine=engine, at=now)).get(rate_key)
    return _row(engine, rate_key, current, await floor_inputs(session, engine=engine, at=now))


@cost_router.post(
    "/{subject}",
    response_model=CostAttestationOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Attest a fee or a number rent (step-up confirmed, audited)",
    description=(
        "Records one cost input as a NEW effective-dated row: the payment gateway's fee on a "
        "client's top-up, in PERCENT, or the monthly rent of a number rented at an engine or "
        "its carrier, in rupees. Requires "
        "`X-Confirm-Action: attest_cost:<subject>`. Rows already metered are not re-priced."
    ),
)
async def attest_cost_input(
    payload: CostAttestIn,
    session: GlobalSession,
    request: Request,
    principal: PriceOperator,
    subject: SubjectId,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> CostAttestationOut:
    step_up.require(x_confirm_action, cost_confirmation(subject))
    actor = _require_operator(principal)
    attested = await attest_cost(
        session,
        subject=subject,
        value=parse_cost_value(subject, payload.value),
        effective_from=payload.effective_from or datetime.now(UTC),
        source_note=payload.source_note,
        actor_id=actor,
    )
    await write_audit(
        session,
        action="platform.cost_attested",
        actor=principal,
        object_type="platform_cost_attestations",
        object_id=subject,
        ip=client_request_ip(request),
        summary={
            "subject": subject,
            "value": fixed_point(attested.value),
            "effective_from": attested.effective_from.isoformat(),
            "source_note": attested.source_note,
        },
    )
    current = (await attested_costs(session, at=datetime.now(UTC))).get(subject)
    return _cost_row(subject, current)


__all__ = [
    "cost_confirmation",
    "cost_router",
    "engine_minute_confirmation",
    "parse_minute_rate",
    "router",
]
