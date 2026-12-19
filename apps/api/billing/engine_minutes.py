"""Minutes of an engine that reports no cost, priced at an operator-attested rate (D-678).

Neither engine we run states what a call cost us as one figure we may meter: Bolna bills its
platform fee and the phone line it rents (`bolna-findings/snapshots/2026-12-02/pages/docs/
pricing/call-pricing.md`), and our own call loop pays the carrier and each speech vendor on our
own keys (D-1097). So the operator attests what one minute costs us per rung, and a call's cost
is

    billed minutes = ceil(seconds / pulse) x pulse / 60
    cost           = billed minutes x the ₹/min attested for that call's rate key, at `MONEY_Q`

Hard rule 7's structural form, exactly as `ops/model_pricing.tts_price_is_billable` keeps
it for a voice: the ONLY figure that reaches `unit_cost_paid` is one an operator attested
(`platform_engine_minute_prices`). With none, a minute is UNPRICED — the meter records it
with a NULL cost and alarms — never priced at zero, and `engine_minute_is_billable` is the
door the offer and publish seams consult so a minute without a rate is not sold at all.

`rate_key`: `studio` is the Clear minute (line, fee or hosting, Sarvam's hearing and voice) and
`byok_llm_voice` the Studio one (the same without a voice, which Cartesia bills on our key);
`carrier` is a call that ended before the agent spoke, and the phone line a person held after a
hand-over. The stored values are the keys these rungs had since D-688, kept so the prices and
routes already attested read alike. The published parts of each minute are listed beside the
rate to attest (`own_stack_costs`). Our model's tokens, and Cartesia's characters on Studio, are
metered apart. The key a vendor agent runs on, and the model of our key it answers with, are
stamped on its route row (`engine_agent_routes.engine_rate_key`, `.engine_own_model`).

Our own loop runs on our own server, whose rent is a month's bill, or on Pipecat Cloud, which is
paid by the minute, and one call may be on either (D-1140). So its rung's minute is attested
without hosting, and Pipecat Cloud's minute (`cost_attestations.LOOP_SESSION_SUBJECT`) is added to
the seconds a call ran there. A price recorded before that rule holds hosting already
(`EngineMinutePrice.includes_hosting`) and nothing is added to it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, cast, get_args
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES, SELECTABLE_ENGINES
from whyb_shared.engine import CostBreakdown

from apps.api.billing import rates
from apps.api.billing.cost_attestations import (
    GNANI_VOICE_SUBJECT,
    LOOP_SESSION_SUBJECT,
    attested_cost,
)
from apps.api.core.errors import ProblemError
from apps.api.core.fx import usd_inr_rate_now

EngineRateKey = Literal["studio", "byok_llm_voice"]
ENGINE_RATE_KEYS: Final[tuple[str, ...]] = get_args(EngineRateKey)

#: The Clear minute's key and the Studio minute's.
#: Also the band the Clear voices are listed under (`engine/catalogue.HostedVoiceBand`).
CLEAR_RATE_KEY: Final = "studio"
BYOK_LLM_VOICE_RATE_KEY: Final[EngineRateKey] = "byok_llm_voice"
#: The rate keys of a minute spoken on our own Cartesia key: the Studio rung.
OWN_VOICE_RATE_KEYS: Final[frozenset[str]] = frozenset({BYOK_LLM_VOICE_RATE_KEY})

#: The price of a call that ended before the agent spoke (D-813), and of the phone line alone
#: after a hand-over. A price key, never a route's: no agent is published on it, so it is not an
#: `EngineRateKey`. It reaches money only once an operator attests it; until then such a minute
#: is metered unpriced and alarmed.
CARRIER_RATE_KEY: Final = "carrier"

#: Every key a per-minute price may be attested for: the route keys and the carrier's fee.
PRICED_RATE_KEYS: Final[tuple[str, ...]] = (*ENGINE_RATE_KEYS, CARRIER_RATE_KEY)

#: Engines metered by attested minute, and their billing pulse in seconds. Bolna rounds the
#: phone line to whole minutes (`bolna-findings/snapshots/2026-12-02/pages/docs/pricing/
#: call-pricing.md`, "Telephony provider") and bills its own fee by the duration, so one step for
#: both can overstate a short call's cost and never understate it. Our own loop is stepped by
#: the carrier: Plivo's pulse is 30 seconds (https://www.plivo.com/voice/pricing/in/, read
#: 2 Dec 2026).
PULSE_SECONDS: Final[dict[str, int]] = {
    engine: 60 if engine == "bolna" else 30 for engine in sorted(SELECTABLE_ENGINES - {"fake"})
}
ATTESTED_MINUTE_ENGINES: Final = frozenset(PULSE_SECONDS)


_SIXTY: Final = Decimal(60)

#: Engines whose minutes are sold by rung (D-687), keyed by the client rung map below.
BAND_SOLD_ENGINES: Final = OWN_KEY_ENGINES


def hosting_is_apart(engine: str) -> bool:
    """Is where a minute ran paid for beside the minute? Only our own loop has two homes."""
    return engine == "pipecat"


def clear_rate_key(engine: str) -> Literal["studio"]:
    """The rate key `engine`'s Clear minute is priced under. Every engine on our own keys has one
    Clear voice provider, so its voices and routes read alike everywhere."""
    return CLEAR_RATE_KEY


def own_voice_rate_key(engine: str) -> EngineRateKey:
    """The rate key of a voice of our own Cartesia key: an engine on our own keys always
    answers on our model too, so its Studio minute has one key."""
    return BYOK_LLM_VOICE_RATE_KEY


def base_rate_key(engine: str) -> EngineRateKey:
    """The rate that opens `engine` for publishing, and what a call whose route carries no key
    is metered at: Clear's, since there is no minute without a voice."""
    return clear_rate_key(engine)


def priced_rate_keys(engine: str) -> tuple[str, ...]:
    """Every key a per-minute price may be attested for on `engine`."""
    return (clear_rate_key(engine), own_voice_rate_key(engine), CARRIER_RATE_KEY)


def client_rungs(engine: str) -> Mapping[str, rates.VoiceTier] | None:
    """Which of an engine's rate keys a client may be SOLD, and the client price rung each one
    bills on; None for an engine with no such rule (the agent's own voice decides).

    On our own keys (D-1097) Clear is the Sarvam-voiced minute and Studio the Cartesia one. The
    rate key is the one publish stamped on the route row from the chosen voice
    (`engine_agent_routes.engine_rate_key`), so the rung and the cost come from one fact.
    """
    if engine not in BAND_SOLD_ENGINES:
        return None
    return MappingProxyType(
        {
            clear_rate_key(engine): rates.VALUE_VOICE_TIER,
            own_voice_rate_key(engine): rates.PREMIUM_VOICE_TIER,
        }
    )


def client_voice_tier(engine: str, rate_key: str) -> rates.VoiceTier | None:
    """The client price rung a minute on this engine and rate key bills on; None when the
    key is not sold (or the engine has no rule, so the agent's own voice decides).

    A minute that RAN on our own voice key bills on Studio whatever the route says today:
    billing it at Clear would undercharge a minute we paid Cartesia for."""
    rungs = client_rungs(engine)
    if rungs is None:
        return None
    if rate_key in OWN_VOICE_RATE_KEYS:
        return rates.PREMIUM_VOICE_TIER
    return rungs.get(rate_key)


def billed_minutes(seconds: Decimal, *, pulse_s: int) -> Decimal:
    """Whole pulses, rounded UP, in minutes. A negative or zero duration bills nothing."""
    return rates.pulsed_seconds(seconds, pulse=Decimal(pulse_s)) / _SIXTY


@dataclass(frozen=True, slots=True)
class EngineMinutePrice:
    engine: str
    rate_key: str
    inr_per_min: Decimal
    effective_from: datetime
    attested_at: datetime
    attested_by: str
    source_note: str
    #: The figure holds what hosting the engine costs, so nothing is added for where a call ran.
    includes_hosting: bool = True


def _require_engine(engine: str) -> None:
    if engine not in ATTESTED_MINUTE_ENGINES:
        raise ProblemError(
            kind="not_found",
            code="engine_minute_price_unknown_engine",
            title="This engine is not priced by the minute",
            detail=f"{engine!r} reports its own cost or is not an engine WHYB Voice runs.",
        )


def _require_rate_key(rate_key: str, *, keys: tuple[str, ...] = PRICED_RATE_KEYS) -> None:
    if rate_key not in keys:
        raise ProblemError(
            kind="not_found",
            code="engine_minute_price_unknown_rate_key",
            title="No such rate",
            detail=f"{rate_key!r} is not one of {', '.join(keys)}.",
        )


async def attested_minute_prices(
    session: AsyncSession, *, engine: str, at: datetime
) -> dict[str, EngineMinutePrice]:
    """Every rate key's price effective at `at`. An unattested key is ABSENT."""
    if at.tzinfo is None:
        raise ValueError("`at` must be timezone-aware — a naive instant has no month")
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (rate_key) rate_key, inr_per_min, effective_from, "
                "attested_at, attested_by, source_note, includes_hosting "
                "FROM platform_engine_minute_prices "
                "WHERE engine = :engine AND effective_from <= :at "
                "ORDER BY rate_key, effective_from DESC"
            ),
            {"engine": engine, "at": at},
        )
    ).all()
    return {
        str(row[0]): EngineMinutePrice(
            engine=engine,
            rate_key=str(row[0]),
            inr_per_min=Decimal(str(row[1])),
            effective_from=row[2],
            attested_at=row[3],
            attested_by=str(row[4]),
            source_note=str(row[5]),
            includes_hosting=bool(row[6]),
        )
        for row in rows
    }


async def engine_minute_is_billable(
    session: AsyncSession, *, engine: str, rate_key: str, at: datetime
) -> bool:
    """May a minute on this engine and rate key be SOLD? THE one door (hard rule 7)."""
    _require_engine(engine)
    _require_rate_key(rate_key)
    return rate_key in await attested_minute_prices(session, engine=engine, at=at)


async def attested_rate_keys(session: AsyncSession, *, engine: str, at: datetime) -> frozenset[str]:
    """Every rate key a minute on `engine` may be sold at, asked through the one door, and
    on our own call loop, the one engine that speaks them, `GNANI_VOICE_SUBJECT` while the
    characters a Gnani voice speaks are priced: such a voice is sold only with both
    (`hosted_voices.HostedVoiceRow.priced_by`)."""
    keys = [
        key
        for key in ENGINE_RATE_KEYS
        if await engine_minute_is_billable(session, engine=engine, rate_key=key, at=at)
    ]
    if (
        engine == "pipecat"
        and await attested_cost(session, subject=GNANI_VOICE_SUBJECT, at=at) is not None
    ):
        keys.append(GNANI_VOICE_SUBJECT)
    return frozenset(keys)


async def attest_engine_minute_price(
    session: AsyncSession,
    *,
    engine: str,
    rate_key: str,
    inr_per_min: Decimal,
    effective_from: datetime,
    source_note: str,
    actor_id: object,
) -> EngineMinutePrice:
    """Record one attested rate as a NEW effective-dated row. Never an UPDATE.

    The caller MUST be step-up confirmed and MUST write the audit row on this session —
    `ops/model_pricing.attest_tts_price`'s contract, because it is the same act.
    """
    _require_engine(engine)
    _require_rate_key(rate_key, keys=priced_rate_keys(engine))
    if inr_per_min <= 0:
        raise ProblemError(
            kind="validation",
            code="engine_minute_price_not_positive",
            title="A price must be greater than zero",
            detail="The figure is rupees per billed minute and must be strictly positive.",
        )
    try:
        rates.assert_rate_is_meterable(
            inr_per_min, subject=f"the attested {engine} {rate_key} rate", unit="minute"
        )
    except ValueError as too_small:
        raise ProblemError(
            kind="validation",
            code="attested_price_not_meterable",
            title="This price is quoted in too small a unit to meter",
            detail=str(too_small),
        ) from too_small
    existing = (
        await session.execute(
            text(
                "SELECT 1 FROM platform_engine_minute_prices "
                "WHERE engine = :e AND rate_key = :k AND effective_from = :ef"
            ),
            {"e": engine, "k": rate_key, "ef": effective_from},
        )
    ).first()
    if existing is not None:
        raise ProblemError(
            kind="conflict",
            code="engine_minute_price_duplicate_instant",
            title="A price already exists for this rate at this instant",
            detail="A correction is a NEW effective instant, never an edit of an existing one.",
        )
    row = (
        await session.execute(
            text(
                "INSERT INTO platform_engine_minute_prices "
                "(engine, rate_key, effective_from, inr_per_min, attested_by, source_note, "
                "includes_hosting) "
                "VALUES (:e, :k, :ef, :rate, :by, :note, :hosted) RETURNING attested_at"
            ),
            {
                "e": engine,
                "k": rate_key,
                "ef": effective_from,
                "rate": inr_per_min,
                "by": actor_id,
                "note": source_note,
                "hosted": not hosting_is_apart(engine),
            },
        )
    ).one()
    return EngineMinutePrice(
        engine=engine,
        rate_key=rate_key,
        inr_per_min=inr_per_min,
        effective_from=effective_from,
        attested_at=row[0],
        attested_by=str(actor_id),
        source_note=source_note,
        includes_hosting=not hosting_is_apart(engine),
    )


async def record_engine_rate_key(
    session: AsyncSession,
    *,
    engine: str,
    engine_agent_ref: str,
    rate_key: EngineRateKey,
    own_model: str | None = None,
) -> None:
    """Stamp which rate a vendor agent's minutes are metered at, and the model of our own
    key it answers with (None: the engine's own model). For the publish path, in the tenant
    session that wrote the route row. `rate_key_changed_at` moves only when the key does: it
    is what the meter reads to tell a voice moved mid-call (D-987)."""
    _require_rate_key(rate_key, keys=ENGINE_RATE_KEYS)
    await session.execute(
        text(
            "UPDATE engine_agent_routes SET engine_rate_key = :k, engine_own_model = :m, "
            "rate_key_changed_at = CASE WHEN engine_rate_key IS DISTINCT FROM CAST(:k AS text) "
            "THEN now() ELSE rate_key_changed_at END, "
            "updated_at = now() WHERE engine = :e AND engine_agent_ref = :ref"
        ),
        {"k": rate_key, "m": own_model, "e": engine, "ref": engine_agent_ref},
    )


@dataclass(frozen=True, slots=True)
class MinuteCost:
    rate_key: str
    billed_minutes: Decimal
    #: The attested rate. None when the rate key is unattested: the minute is UNPRICED, not
    #: free.
    inr_per_min: Decimal | None
    cost: CostBreakdown
    #: The rate key the CLIENT rung is read from: the agent's own, also on a carrier-only call.
    client_rate_key: str = ""
    #: The model of our own key the call answered with (D-764).
    own_model: str | None = None
    #: Minutes of phone line alone in `cost`, at the carrier's attested price: both legs of a
    #: call after a person took it on our own account's line (D-1097).
    line_minutes: Decimal = Decimal(0)
    line_inr_per_min: Decimal | None = None
    #: Minutes of hosting paid for by the minute in `cost`, where the call ran on Pipecat Cloud, and
    #: the attested dollars at the rupee rate of the day (D-1140).
    hosted_minutes: Decimal = Decimal(0)
    hosted_inr_per_min: Decimal | None = None

    @property
    def priced(self) -> bool:
        return self.inr_per_min is not None


def rate_key_ran(keys: str | None, voice_plan: str | None) -> EngineRateKey | None:
    """The rate key a call RAN on, from the engine's own billing of it (`CallBilling`, as
    `engine/own_stack.ran_on` writes it): our voice key with our model (`llm_voice`) is the
    Studio minute; our model on a voice of the Clear band (`llm`) is that band. None where it
    says neither."""
    if keys == "llm_voice":
        return BYOK_LLM_VOICE_RATE_KEY
    if keys == "llm" and voice_plan in ENGINE_RATE_KEYS:
        return cast(EngineRateKey, voice_plan)
    return None


@dataclass(frozen=True, slots=True)
class TransferredLine:
    """A call put through to a person on our own account's line: the engine's part is billed at
    its minute, and after it the line runs on for two legs."""

    #: How long the engine was on the call, the caller's whole leg, and the person's.
    engine_s: Decimal
    caller_s: Decimal
    person_s: Decimal

    def line_minutes(self, *, pulse_s: int) -> Decimal:
        """Line minutes the engine's own do not already hold. The caller's leg is one call, so
        it is stepped whole, not from where the engine left it."""
        beyond = billed_minutes(self.caller_s, pulse_s=pulse_s) - billed_minutes(
            self.engine_s, pulse_s=pulse_s
        )
        return max(beyond, Decimal(0)) + billed_minutes(self.person_s, pulse_s=pulse_s)


async def engine_minute_cost(
    session: AsyncSession,
    *,
    engine: str,
    tenant_id: UUID,
    call_id: UUID,
    seconds: Decimal,
    at: datetime,
    carrier_only: bool = False,
    engine_agent_ref: str | None = None,
    ran_keys: str | None = None,
    ran_voice_plan: str | None = None,
    transferred: TransferredLine | None = None,
    hosted_seconds: Decimal = Decimal(0),
    voice_apart: bool = False,
) -> MinuteCost:
    """This call's supplier cost at the rate attested for its vendor agent's rate key, or
    for the carrier's fee when it ended before the agent spoke (`carrier_only`).

    `engine_agent_ref` is the vendor agent that ran the call. When the agent was recreated
    (an experiment arm, a line adopting it) the call's route is retired beside a newer one, and
    its late result must be metered at ITS route's rate key, not the replacement's, which a
    voice-rung change can make different. Without the ref (or for a ref no route carries) the
    agent's active route is used.

    `ran_keys` / `ran_voice_plan` are the engine's billing of the call (`CallBilling`). When
    they name another rate than the route's AND the route's rate key changed after the call began
    (the agent's voice moved mid-flight, as a healer switch does, D-987), the call is metered
    at what it ran on: each call billed on the voice that spoke it.

    The whole minute is ONE leg (`platform_inr`): the operator attests one figure for the rung,
    so splitting it across our per-leg rows would invent a breakdown nobody quoted.

    `transferred` adds the phone line's own minutes, at the carrier's attested price, for a call
    a person took on our account's line. With no carrier price attested the whole call is
    unpriced and names that key: a cost with two legs missing would read as complete.

    `hosted_seconds` is how long the call was on Pipecat Cloud. Its minute is added, unrounded (it
    is "measured to the second", `pipecat-cloud/fundamentals/scaling.md:274`), unless the rung's
    price holds hosting already; with no price attested for it the call is unpriced and names it.

    `voice_apart`: the voice was paid for by the character and is metered beside the minute
    (`CallBilling.voice_apart`), so a Clear call costs the minute without a voice, which is the one
    the Studio rung is costed at. The client's rung stays Clear.
    """
    _require_engine(engine)
    # `currency_stated=True` on both returns below: the figure is an operator-attested
    # rupee rate, so no vendor amount is converted and no currency is assumed (gate 7).
    stamped = (
        await session.execute(
            text(
                "SELECT r.engine_rate_key, r.engine_own_model, "
                # Not `updated_at`: the drift and knowledge sweeps bump it hourly.
                "r.rate_key_changed_at > coalesce(c.started_at, c.created_at) FROM calls c "
                "JOIN engine_agent_routes r "
                "ON r.agent_id = c.agent_id AND r.tenant_id = c.tenant_id AND r.engine = :e "
                "WHERE c.id = :cid AND c.tenant_id = :tid "
                "ORDER BY r.engine_agent_ref IS NOT DISTINCT FROM CAST(:ref AS text) DESC, "
                "r.active DESC, r.updated_at DESC LIMIT 1"
            ),
            {"e": engine, "cid": call_id, "tid": tenant_id, "ref": engine_agent_ref},
        )
    ).first()
    route_key = str(stamped[0]) if stamped is not None and stamped[0] else base_rate_key(engine)
    own_model = str(stamped[1]) if stamped is not None and stamped[1] else None
    ran = rate_key_ran(ran_keys, ran_voice_plan)
    if (
        ran is not None
        and ran != route_key
        and not carrier_only
        and stamped is not None
        and bool(stamped[2])
    ):
        # The route moved to another voice after this call began (a voice switch, D-987):
        # the call is billed on the voice the engine says spoke it, client rung included.
        route_key = ran
    # The client's rung stays the agent's on every call.
    rate_key = CARRIER_RATE_KEY if carrier_only else route_key
    if voice_apart and rate_key == clear_rate_key(engine):
        rate_key = own_voice_rate_key(engine)
    pulse_s = PULSE_SECONDS[engine]
    minutes = billed_minutes(seconds, pulse_s=pulse_s)
    prices = await attested_minute_prices(session, engine=engine, at=at)
    price = prices.get(rate_key)
    line_minutes = (
        transferred.line_minutes(pulse_s=pulse_s) if transferred is not None else Decimal(0)
    )
    line = prices.get(CARRIER_RATE_KEY) if line_minutes else None
    if line_minutes and line is None and price is not None:
        rate_key, price = CARRIER_RATE_KEY, None
    hosted_minutes, hosted = Decimal(0), None
    if price is not None and not price.includes_hosting and not carrier_only and hosted_seconds:
        hosted_minutes = hosted_seconds / _SIXTY
        session_usd = await attested_cost(session, subject=LOOP_SESSION_SUBJECT, at=at)
        if session_usd is None:
            rate_key, price = LOOP_SESSION_SUBJECT, None
        else:
            hosted = session_usd.value * usd_inr_rate_now().rate
    if price is None:
        return MinuteCost(
            rate_key=rate_key,
            client_rate_key=route_key,
            own_model=own_model,
            billed_minutes=minutes,
            inr_per_min=None,
            cost=CostBreakdown(total_inr=Decimal(0), source_currency="INR", currency_stated=True),
            line_minutes=line_minutes,
            hosted_minutes=hosted_minutes,
        )
    line_inr = line_minutes * line.inr_per_min if line is not None else Decimal(0)
    hosted_inr = hosted_minutes * hosted if hosted is not None else Decimal(0)
    total = (minutes * price.inr_per_min + line_inr + hosted_inr).quantize(
        rates.MONEY_Q, rounding=rates.ROUNDING
    )
    return MinuteCost(
        rate_key=rate_key,
        client_rate_key=route_key,
        own_model=own_model,
        billed_minutes=minutes,
        inr_per_min=price.inr_per_min,
        cost=CostBreakdown(
            total_inr=total, platform_inr=total, source_currency="INR", currency_stated=True
        ),
        line_minutes=line_minutes,
        line_inr_per_min=line.inr_per_min if line is not None else None,
        hosted_minutes=hosted_minutes,
        hosted_inr_per_min=hosted,
    )


__all__ = [
    "ATTESTED_MINUTE_ENGINES",
    "BAND_SOLD_ENGINES",
    "BYOK_LLM_VOICE_RATE_KEY",
    "CARRIER_RATE_KEY",
    "CLEAR_RATE_KEY",
    "ENGINE_RATE_KEYS",
    "OWN_VOICE_RATE_KEYS",
    "PRICED_RATE_KEYS",
    "PULSE_SECONDS",
    "EngineMinutePrice",
    "EngineRateKey",
    "MinuteCost",
    "TransferredLine",
    "attest_engine_minute_price",
    "attested_minute_prices",
    "attested_rate_keys",
    "base_rate_key",
    "billed_minutes",
    "clear_rate_key",
    "client_rungs",
    "client_voice_tier",
    "engine_minute_cost",
    "engine_minute_is_billable",
    "hosting_is_apart",
    "own_voice_rate_key",
    "priced_rate_keys",
    "rate_key_ran",
    "record_engine_rate_key",
]
