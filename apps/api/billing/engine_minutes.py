"""Minutes of an engine that reports no cost, priced at an operator-attested rate (D-678).

ThinnestAI's call results carry no cost field (`thinnest-findings/mirror/pages/api-reference/
get-call.md:199-204`). What we pay is a per-minute fee billed in 30-second pulses
(`docs/evidence/thinnest-ai-evaluation.md` §2 — FOUNDER-RELAYED, not an invoice), so a
call's cost is

    billed minutes = ceil(seconds / 30) x 0.5
    cost           = billed minutes x the ₹/min attested for that call's rate key
                     x (1 + the wallet top-up fee), at `MONEY_Q`

THE FEE IS ADDED BY THE METER, NOT FOLDED INTO THE RATE. The attested rate is the platform's
posted price per billed minute, which is what its price page and its per-call charge
(`costMicro`) both state, and neither includes the payment gateway's charge on every rupee
loaded into the wallet. That fee is attested separately and effective-dated
(`billing/cost_attestations`, subject `thinnest_topup_fee`; D-840), and read at the minute's
own instant. Every rupee a minute costs passed through that wallet first, so the fee is part
of the minute's cost on every rate key, `byok_voice` included. Cartesia's synthesis on a
Studio call is billed to our own key and never enters the wallet, so its `tts_kchars` row
carries no fee. `wallet_topup_fee` is the one reader; the charge reconciler
(`apps/workers/engine_charges.py`) uses the same one, so what we meter and what we compare
against cannot drift apart.

Hard rule 7's structural form, exactly as `ops/model_pricing.tts_price_is_billable` keeps
it for a voice: the ONLY figure that reaches `unit_cost_paid` is one an operator attested
(`platform_engine_minute_prices`). With none, a minute is UNPRICED — the meter records it
with a NULL cost and alarms — never priced at zero, and `engine_minute_is_billable` is the
door the offer and publish seams consult so a minute without a rate is not sold at all.

`rate_key`: `platform` is the engine's base minute (`THINNEST_INR_PER_MIN`, D-678 §7);
`standard` / `premium` / `studio` are ThinnestAI's voice tiers (`api-reference/
voices-and-models.md`), each priced separately if the agent speaks on it; `byok_voice` is a
minute spoken on our own voice key (BYOK scope `voice`, ₹1.50 a minute with their phone line,
`thinnest-findings/mirror/snapshots/2026-10-07b/pages/api-reference/bring-your-own-keys.md:
19-24`), whose synthesis our voice provider bills us separately; `byok_llm_voice` is a minute
spoken on our voice key and answered on our model key (BYOK scope `llm_voice`, a flat ₹1.00 a
minute with their speech-to-text and phone line, `thinnest-findings/mirror/snapshots/
2026-10-13/pages/api-reference/bring-your-own-keys.md:18-20,26-29`), whose synthesis and model
tokens our providers bill us separately (D-764). A minute on our model key alone (scope `llm`)
is billed at the voice band's own rate (:21-24, :31-33), so it keeps that band's key. The key a
vendor agent runs on, and the model of our key it answers with, are stamped on its route row
(`engine_agent_routes.engine_rate_key`, `.engine_own_model`).

ON OUR OWN KEYS (`OWN_KEY_ENGINES`: Bolna and our own call loop, D-1097) nobody posts a price
for the whole minute, so the operator attests what one costs us per rung: `studio` is the Clear
minute (line, fee or hosting, Sarvam's hearing and voice) and `byok_llm_voice` the Studio one
(the same without a voice). The published parts are listed beside the rate to attest
(`own_stack_costs`). Our model's tokens, and Cartesia's characters on Studio, are metered apart
exactly as on ThinnestAI.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, cast, get_args
from uuid import UUID

from calevate_shared.config import OWN_KEY_ENGINES, SELECTABLE_ENGINES
from calevate_shared.engine import CostBreakdown
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing import rates
from apps.api.billing.cost_attestations import WALLET_TOPUP_FEE_SUBJECTS, attested_cost
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings

EngineRateKey = Literal["platform", "standard", "premium", "studio", "byok_voice", "byok_llm_voice"]
ENGINE_RATE_KEYS: Final[tuple[str, ...]] = get_args(EngineRateKey)
BASE_RATE_KEY: Final[EngineRateKey] = "platform"

#: The price of a call that ended before the agent spoke (D-813). It is the phone carrier's
#: fee only, and a price key, never a route's: no agent is published on it, so it is not an
#: `EngineRateKey`. ThinnestAI states ₹0.38 a minute (snapshots/2026-10-19/pages/
#: api-reference/calls/get-call.md:1236-1242), which reaches money only once an operator
#: attests it here; until then such a minute is metered unpriced and alarmed. A forwarded
#: call is not carrier-only (:1249-1254, D-835): see `engine_minute_cost`.
CARRIER_RATE_KEY: Final = "carrier"
#: The voice plan a forwarded call is billed at when no agent is attached to the number: the
#: Premium plan (docs.thinnest.ai api-reference/calls/get-call.md, read 24 Oct 2026), Standard
#: before standard voices were retired on 23 Oct 2026 ("`standard` appears only on calls
#: before 23 October 2026"; snapshots/2026-10-19 get-call.md:1249-1253 said Standard). The
#: vendor names no hour or zone for the switch, so the cut-off is the earliest reading of the
#: day, which can only cost a call of that day above what was billed, never below. In a
#: workspace on our own keys it is that key setting's price instead (§21.0 of `docs/vendor/
#: thinnest-replies-2026-10-12.md`). Our calls always carry an agent, so it is reached only for
#: a call whose agent has no route row, where which key set ran is not known to us.
FORWARD_WITHOUT_AGENT_RATE_KEY: Final[EngineRateKey] = "premium"
FORWARD_WITHOUT_AGENT_BEFORE_RETIREMENT: Final[EngineRateKey] = "standard"
#: 00:00 IST on 23 Oct 2026, the earliest instant the vendor's "23 October" can mean.
STANDARD_VOICES_RETIRED_AT: Final = datetime(2026, 10, 22, 18, 30, tzinfo=UTC)


def forward_without_agent_rate_key(at: datetime) -> EngineRateKey:
    """The plan an agentless forward at `at` was billed at."""
    if at < STANDARD_VOICES_RETIRED_AT:
        return FORWARD_WITHOUT_AGENT_BEFORE_RETIREMENT
    return FORWARD_WITHOUT_AGENT_RATE_KEY


#: Every key a per-minute price may be attested for: the route keys and the carrier's fee.
PRICED_RATE_KEYS: Final[tuple[str, ...]] = (*ENGINE_RATE_KEYS, CARRIER_RATE_KEY)

#: Engines metered by attested minute, and their billing pulse in seconds. ThinnestAI's
#: 30-second pulse is FOUNDER-RELAYED (evaluation §2), the founder's call of 6 Oct 2026, and
#: documented since (get-call.md:1283-1292, "30-second steps ... at half of this each").
#: Bolna rounds the phone line to whole minutes (`bolna-findings/snapshots/2026-12-02/pages/
#: docs/pricing/call-pricing.md`, "Telephony provider") and bills its own fee by the duration,
#: so one step for both can overstate a short call's cost and never understate it. Our own loop
#: is stepped by the carrier: Plivo's pulse is 30 seconds (https://www.plivo.com/voice/pricing/
#: in/, read 2 Dec 2026).
PULSE_SECONDS: Final[dict[str, int]] = {
    engine: 60 if engine == "bolna" else 30 for engine in sorted(SELECTABLE_ENGINES - {"fake"})
}
ATTESTED_MINUTE_ENGINES: Final = frozenset(PULSE_SECONDS)
#: The carrier's block a carrier-only call is charged in, in seconds: 30 on ThinnestAI
#: (get-call.md:1236-1243, "charged in 30-second blocks (₹0.19 each)"), so a 4-second call
#: bills 30 seconds (ThinnestAI email of 18 Oct 2026). A length, not a price. The others are
#: `PULSE_SECONDS`' sources.
CARRIER_BLOCK_SECONDS: Final[dict[str, int]] = dict(PULSE_SECONDS)


def billed_step_seconds(engine: str, rate_key: str) -> int:
    """The step `engine` bills a minute on `rate_key` in: the carrier's block for a
    carrier-only call, the engine's pulse for every other rate."""
    if rate_key == CARRIER_RATE_KEY:
        return CARRIER_BLOCK_SECONDS[engine]
    return PULSE_SECONDS[engine]


_SIXTY: Final = Decimal(60)

BYOK_VOICE_RATE_KEY: Final[EngineRateKey] = "byok_voice"
BYOK_LLM_VOICE_RATE_KEY: Final[EngineRateKey] = "byok_llm_voice"
#: The rate keys of a minute spoken on our own voice key: the Studio rung, with or without
#: our model (D-764).
OWN_VOICE_RATE_KEYS: Final[frozenset[str]] = frozenset({"byok_voice", "byok_llm_voice"})

#: Engines whose own voices are sold by band (D-687), keyed by the client rung map below.
BAND_SOLD_ENGINES: Final = frozenset({"thinnest"}) | OWN_KEY_ENGINES


def clear_rate_key(engine: str) -> Literal["premium", "studio"]:
    """The voice band `engine`'s Clear minute is priced under. ThinnestAI sells two and the
    console names the one we sell; an engine on our own keys has one Clear voice provider, and
    its voices are listed under the same band so a voice and a route read alike everywhere."""
    if engine in OWN_KEY_ENGINES:
        return "studio"
    return get_settings().thinnest_clear_voice_band


def own_voice_rate_key(engine: str) -> EngineRateKey:
    """The rate key of a voice of our own Cartesia key. An engine on our own keys always answers
    on our model too, so its Studio minute has one key; ThinnestAI's starts as the voice-only one
    and moves when our model is switched on (`agents/own_model.own_model_rate_key`)."""
    return BYOK_LLM_VOICE_RATE_KEY if engine in OWN_KEY_ENGINES else BYOK_VOICE_RATE_KEY


def base_rate_key(engine: str) -> EngineRateKey:
    """The rate that opens `engine` for publishing, and what a call whose route carries no key
    is metered at. An engine on our own keys has no minute without a voice, so it is Clear's."""
    return clear_rate_key(engine) if engine in OWN_KEY_ENGINES else BASE_RATE_KEY


def priced_rate_keys(engine: str) -> tuple[str, ...]:
    """Every key a per-minute price may be attested for on `engine`."""
    if engine in OWN_KEY_ENGINES:
        return (clear_rate_key(engine), own_voice_rate_key(engine), CARRIER_RATE_KEY)
    return PRICED_RATE_KEYS


#: Engines paid from a prepaid wallet that charges a fee on each top-up.
WALLET_TOPUP_ENGINES: Final = frozenset(WALLET_TOPUP_FEE_SUBJECTS)

#: `usage_events.meta` key on a metered minute row: the top-up fee its cost includes. A row
#: without it was metered before the fee was added.
TOPUP_FEE_META_KEY: Final = "topup_fee"

#: `meta.kind` of the compensating row that adds the top-up fee to a minute metered without it
#: (`apps/workers/engine_charges.restate_minutes_without_fee`).
FEE_RESTATEMENT_META_KIND: Final = "engine_topup_fee_restatement"
#: `meta.kind` of the compensating row that takes back a fee costed above the stated one.
FEE_CORRECTION_META_KIND: Final = "engine_topup_fee_correction"


def minute_cost_rows(prefix: str = "") -> str:
    """The rows a call's engine-minute cost is: its metered minute, any fee restatement and
    any fee correction. One spelling for the reconciler and the margin screen."""
    return (
        f"({prefix}unit_type = 'platform_min' OR ({prefix}unit_type = 'other' "
        f"AND {prefix}meta->>'kind' IN ('{FEE_RESTATEMENT_META_KIND}', "
        f"'{FEE_CORRECTION_META_KIND}')))"
    )


@dataclass(frozen=True, slots=True)
class WalletFee:
    """The top-up fee in force for an engine at an instant, and from when."""

    fee: Decimal
    #: When this figure took effect; None for an engine not paid from a topped-up wallet.
    effective_from: datetime | None


async def wallet_fee(session: AsyncSession, *, engine: str, at: datetime) -> WalletFee | None:
    """The fee on the rupees that pay for this engine's minutes at `at`, as a fraction: zero
    for an engine not paid from a topped-up wallet, None while the fee is unattested."""
    subject = WALLET_TOPUP_FEE_SUBJECTS.get(engine)
    if subject is None:
        return WalletFee(fee=Decimal(0), effective_from=None)
    attested = await attested_cost(session, subject=subject, at=at)
    if attested is None:
        return None
    # A fraction below one, so `normalize` cannot produce an exponent: "0.0236", not "0.023600".
    return WalletFee(fee=attested.value.normalize(), effective_from=attested.effective_from)


async def wallet_topup_fee(session: AsyncSession, *, engine: str, at: datetime) -> Decimal | None:
    """`wallet_fee`'s figure alone."""
    found = await wallet_fee(session, engine=engine, at=at)
    return None if found is None else found.fee


async def required_wallet_fee(session: AsyncSession, *, engine: str, at: datetime) -> WalletFee:
    """`wallet_fee` for a reader that cannot proceed without one (a reconciliation, a quote):
    an unattested fee is refused rather than read as zero."""
    found = await wallet_fee(session, engine=engine, at=at)
    if found is None:
        raise ProblemError(
            kind="business_rule",
            code="wallet_topup_fee_unattested",
            title="The voice platform's top-up fee is not attested",
            detail=f"No wallet top-up fee is attested for {engine} at {at.isoformat()}.",
            remediation="Attest the fee in the ops engine-minute panel.",
        )
    return found


def cost_with_fee(amount: Decimal, *, fee: Decimal) -> Decimal:
    """What `amount` paid from the wallet cost us once the top-up fee on it is added."""
    return (amount * (Decimal(1) + fee)).quantize(rates.MONEY_Q, rounding=rates.ROUNDING)


def client_rungs(engine: str) -> Mapping[str, rates.VoiceTier] | None:
    """Which of an engine's rate keys a client may be SOLD, and the client price rung each one
    bills on; None for an engine with no such rule (the agent's own voice decides).

    On ThinnestAI (D-688, founder, 8 Oct 2026) the Clear rung is the voice band
    `Settings.thinnest_clear_voice_band` names (Studio by default, D-792; Premium for an
    account without ThinnestAI Pro); the Studio rung is a voice of our own Cartesia key. No
    other band is sold. The rate key is the one publish stamped on the route row from the
    chosen voice (`engine_agent_routes.engine_rate_key`), so the rung and the cost come from
    one fact.

    On our own keys (D-1097) Clear is the Sarvam-voiced minute and Studio the Cartesia one.
    """
    if engine not in BAND_SOLD_ENGINES:
        return None
    if engine in OWN_KEY_ENGINES:
        return MappingProxyType(
            {
                clear_rate_key(engine): rates.VALUE_VOICE_TIER,
                own_voice_rate_key(engine): rates.PREMIUM_VOICE_TIER,
            }
        )
    settings = get_settings()
    sold: dict[str, rates.VoiceTier] = {
        settings.thinnest_clear_voice_band: rates.VALUE_VOICE_TIER,
        BYOK_VOICE_RATE_KEY: rates.PREMIUM_VOICE_TIER,
    }
    # The Studio minute on our own model is sold only while that set-up is switched on
    # (D-764), so a deploy changes nothing a client is offered until the founder turns it on.
    if settings.thinnest_own_model:
        sold[BYOK_LLM_VOICE_RATE_KEY] = rates.PREMIUM_VOICE_TIER
    return MappingProxyType(sold)


def client_voice_tier(engine: str, rate_key: str) -> rates.VoiceTier | None:
    """The client price rung a minute on this engine and rate key bills on; None when the
    key is not sold (or the engine has no rule, so the agent's own voice decides).

    A minute that RAN on our own voice key bills on Studio whether or not that key is on sale
    today: a call placed on our model just before the switch went off is still a Studio call,
    and billing it at Clear would undercharge a minute we paid Cartesia for."""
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


def _require_engine(engine: str) -> None:
    if engine not in ATTESTED_MINUTE_ENGINES:
        raise ProblemError(
            kind="not_found",
            code="engine_minute_price_unknown_engine",
            title="This engine is not priced by the minute",
            detail=f"{engine!r} reports its own cost or is not an engine Calevate runs.",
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
                "attested_at, attested_by, source_note FROM platform_engine_minute_prices "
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
    """Every rate key a minute on `engine` may be sold at, asked through the one door."""
    return frozenset(
        [
            key
            for key in ENGINE_RATE_KEYS
            if await engine_minute_is_billable(session, engine=engine, rate_key=key, at=at)
        ]
    )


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
                "(engine, rate_key, effective_from, inr_per_min, attested_by, source_note) "
                "VALUES (:e, :k, :ef, :rate, :by, :note) RETURNING attested_at"
            ),
            {
                "e": engine,
                "k": rate_key,
                "ef": effective_from,
                "rate": inr_per_min,
                "by": actor_id,
                "note": source_note,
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
    #: The attested posted rate, before the top-up fee. None when the rate key is
    #: unattested: the minute is UNPRICED, not free.
    inr_per_min: Decimal | None
    #: The top-up fee `cost` includes, as a fraction; None while the fee is unattested,
    #: which leaves the minute UNPRICED like a missing rate.
    topup_fee: Decimal | None
    cost: CostBreakdown
    #: The rate key the CLIENT rung is read from: the agent's own, also on a carrier-only call.
    client_rate_key: str = ""
    #: The model of our own key the call answered with (D-764); None on the engine's own.
    own_model: str | None = None
    #: Minutes of phone line alone in `cost`, at the carrier's attested price: both legs of a
    #: call after a person took it on our own account's line (D-1097).
    line_minutes: Decimal = Decimal(0)
    line_inr_per_min: Decimal | None = None

    @property
    def priced(self) -> bool:
        return self.inr_per_min is not None and self.topup_fee is not None


#: The engine voice bands, as a call's billing names its plan (`CallBilling.voice_plan`).
_BAND_KEYS: Final[frozenset[str]] = frozenset({"standard", "premium", "studio"})


def rate_key_ran(keys: str | None, voice_plan: str | None) -> EngineRateKey | None:
    """The rate key a call RAN on, from the platform's own billing of it (`CallBilling`):
    our voice key (`voice`, `llm_voice`) is the own-key minute; the platform's voices on a
    band (`off`, or `llm` on our model) are that band. None where it says neither."""
    if keys == "voice":
        return BYOK_VOICE_RATE_KEY
    if keys == "llm_voice":
        return BYOK_LLM_VOICE_RATE_KEY
    if keys in ("off", "llm") and voice_plan in _BAND_KEYS:
        return cast(EngineRateKey, voice_plan)
    return None


async def _on_brought_number(session: AsyncSession, *, tenant_id: UUID, call_id: UUID) -> bool:
    """Did this call ring one of the client's numbers that we record as brought, not rented
    from the platform (`phone_numbers.engine_owned` false)? A number we hold no row for is
    read as rented: costing a free minute is caught by the charge reconciler, while a
    rented minute read as free would hide a real cost.

    The number is `calls.to_e164`. An inbound call's record never names the number it rang
    (`from` is "always null on a call that came in", snapshots/2026-10-19/pages/
    api-reference/calls/get-call.md:878-883), so the pipeline fills it only when the
    answering agent holds exactly one number (D-842). When it is still NULL, the call is
    on a brought number only if EVERY number that agent holds is brought: which of them it
    rang cannot matter then, and with any rented one among them the minute stays rented."""
    brought = (
        await session.execute(
            text(
                "SELECT CASE WHEN c.to_e164 IS NOT NULL THEN ("
                "  SELECT NOT n.engine_owned FROM phone_numbers n "
                "  WHERE n.tenant_id = c.tenant_id AND n.e164 = c.to_e164 "
                "  ORDER BY n.released_at IS NULL DESC, n.released_at DESC LIMIT 1"
                ") WHEN c.direction = 'inbound' THEN ("
                "  SELECT bool_and(NOT n.engine_owned) FROM phone_numbers n "
                "  WHERE n.tenant_id = c.tenant_id AND n.agent_id = c.agent_id "
                "  AND n.released_at IS NULL"
                ") END FROM calls c WHERE c.id = :cid AND c.tenant_id = :tid"
            ),
            {"cid": call_id, "tid": tenant_id},
        )
    ).scalar()
    return brought is True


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
    forwarded: bool = False,
    engine_agent_ref: str | None = None,
    ran_keys: str | None = None,
    ran_voice_plan: str | None = None,
    transferred: TransferredLine | None = None,
) -> MinuteCost:
    """This call's supplier cost at the rate attested for its vendor agent's rate key, or
    for the carrier's fee when it ended before the agent spoke (`carrier_only`).

    `engine_agent_ref` is the vendor agent that ran the call. When the agent was recreated
    (a move into the client's own workspace, an experiment arm) the call's route is retired
    beside a newer one, and its late result must be metered at ITS route's rate key, not the
    replacement's, which a voice-rung change can make different. Without the ref (or for a
    ref no route carries) the agent's active route is used.

    `ran_keys` / `ran_voice_plan` are the platform's billing of the call (`CallBilling`). When
    they name another rate than the route's AND the route's rate key changed after the call began
    (the agent's voice moved mid-flight, as a healer switch does, D-987), the call is metered
    at what it ran on: each call billed on the voice that spoke it.

    A `forwarded` call (a number forward put it through to a phone) is billed every
    connected second at the plan it was admitted at: the attached agent's, or Premium when
    no agent is attached (`forward_without_agent_rate_key`); on a number the client brought
    nothing is charged (snapshots/2026-10-19/pages/api-reference/calls/get-call.md:1249-1254,
    api-reference/phone-numbers/update-phone-number.md:654-657; D-835, replacing D-813's
    carrier fee for a forward). On an agent of our own key sets (`byok_voice`,
    `byok_llm_voice`) a rented-number forward bills that set's flat price although no key
    is used (VENDOR-STATED, `docs/vendor/thinnest-replies-2026-10-12.md` §21.0, D-847). A
    brought-number forward is zero on every key set: it is answered and forwarded at one
    instant, so it bills zero seconds (VENDOR-STATED, §25.0, D-852). Both are ThinnestAI's
    terms: on our own keys a forwarded call holds the carrier's line like any other.

    The whole minute is ONE leg (`platform_inr`): ThinnestAI sells telephony, speech and
    model as one per-minute price (evaluation §2), and on our own keys the operator attests one
    figure for the rung, so splitting it across our per-leg rows would invent a breakdown nobody
    quoted. The wallet's top-up fee is added on top of the attested rate (module docstring).

    `transferred` adds the phone line's own minutes, at the carrier's attested price, for a call
    a person took on our account's line. With no carrier price attested the whole call is
    unpriced and names that key: a cost with two legs missing would read as complete.
    """
    _require_engine(engine)
    # `currency_stated=True` on both returns below: the figure is an operator-attested
    # rupee rate, so no vendor amount is converted and no currency is assumed (gate 7).
    stamped = (
        await session.execute(
            text(
                "SELECT r.engine_rate_key, r.engine_own_model, "
                # Not `updated_at`: the drift, knowledge and webhook sweeps bump it hourly.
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
        and not (carrier_only or forwarded)
        and stamped is not None
        and bool(stamped[2])
    ):
        # The route moved to another voice after this call began (a voice switch, D-987):
        # the call is billed on the voice the platform says spoke it, client rung included.
        # A route unchanged since the call began keeps its key, so a key of ours gone at the
        # start still reads as a mismatch in the charge comparison.
        route_key = ran
    forwarded = forwarded and engine not in OWN_KEY_ENGINES
    # The client's rung stays the agent's on every call.
    if carrier_only:
        rate_key = CARRIER_RATE_KEY
    elif forwarded and (stamped is None or not stamped[0]):
        rate_key = forward_without_agent_rate_key(at)
    else:
        rate_key = route_key
    minutes = billed_minutes(seconds, pulse_s=billed_step_seconds(engine, rate_key))
    fee = await wallet_topup_fee(session, engine=engine, at=at)
    if forwarded and await _on_brought_number(session, tenant_id=tenant_id, call_id=call_id):
        return MinuteCost(
            rate_key=rate_key,
            client_rate_key=route_key,
            own_model=own_model,
            billed_minutes=minutes,
            inr_per_min=Decimal(0),
            topup_fee=Decimal(0) if fee is None else fee,
            cost=CostBreakdown(
                total_inr=Decimal(0),
                platform_inr=Decimal(0),
                source_currency="INR",
                currency_stated=True,
            ),
        )
    prices = await attested_minute_prices(session, engine=engine, at=at)
    price = prices.get(rate_key)
    line_minutes = (
        transferred.line_minutes(pulse_s=billed_step_seconds(engine, CARRIER_RATE_KEY))
        if transferred is not None
        else Decimal(0)
    )
    line = prices.get(CARRIER_RATE_KEY) if line_minutes else None
    if line_minutes and line is None and price is not None:
        rate_key, price = CARRIER_RATE_KEY, None
    if price is None or fee is None:
        return MinuteCost(
            rate_key=rate_key,
            client_rate_key=route_key,
            own_model=own_model,
            billed_minutes=minutes,
            inr_per_min=None if price is None else price.inr_per_min,
            topup_fee=fee,
            cost=CostBreakdown(total_inr=Decimal(0), source_currency="INR", currency_stated=True),
            line_minutes=line_minutes,
        )
    line_inr = line_minutes * line.inr_per_min if line is not None else Decimal(0)
    total = cost_with_fee(minutes * price.inr_per_min + line_inr, fee=fee)
    return MinuteCost(
        rate_key=rate_key,
        client_rate_key=route_key,
        own_model=own_model,
        billed_minutes=minutes,
        inr_per_min=price.inr_per_min,
        topup_fee=fee,
        cost=CostBreakdown(
            total_inr=total, platform_inr=total, source_currency="INR", currency_stated=True
        ),
        line_minutes=line_minutes,
        line_inr_per_min=line.inr_per_min if line is not None else None,
    )


__all__ = [
    "ATTESTED_MINUTE_ENGINES",
    "BAND_SOLD_ENGINES",
    "BASE_RATE_KEY",
    "BYOK_LLM_VOICE_RATE_KEY",
    "BYOK_VOICE_RATE_KEY",
    "CARRIER_BLOCK_SECONDS",
    "CARRIER_RATE_KEY",
    "ENGINE_RATE_KEYS",
    "FEE_CORRECTION_META_KIND",
    "FEE_RESTATEMENT_META_KIND",
    "FORWARD_WITHOUT_AGENT_BEFORE_RETIREMENT",
    "FORWARD_WITHOUT_AGENT_RATE_KEY",
    "OWN_VOICE_RATE_KEYS",
    "PRICED_RATE_KEYS",
    "PULSE_SECONDS",
    "STANDARD_VOICES_RETIRED_AT",
    "TOPUP_FEE_META_KEY",
    "WALLET_TOPUP_ENGINES",
    "EngineMinutePrice",
    "EngineRateKey",
    "MinuteCost",
    "TransferredLine",
    "WalletFee",
    "attest_engine_minute_price",
    "attested_minute_prices",
    "attested_rate_keys",
    "base_rate_key",
    "billed_minutes",
    "billed_step_seconds",
    "clear_rate_key",
    "client_rungs",
    "client_voice_tier",
    "cost_with_fee",
    "engine_minute_cost",
    "engine_minute_is_billable",
    "forward_without_agent_rate_key",
    "minute_cost_rows",
    "own_voice_rate_key",
    "priced_rate_keys",
    "rate_key_ran",
    "record_engine_rate_key",
    "required_wallet_fee",
    "wallet_fee",
    "wallet_topup_fee",
]
