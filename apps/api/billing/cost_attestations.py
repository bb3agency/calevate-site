"""Cost inputs an operator attests that are not a per-minute engine price (D-840).

Each subject is effective-dated in `platform_cost_attestations` and read at the instant
the cost was incurred, never as a code constant:

* `razorpay_topup_fee` — the payment gateway's fee on what a client pays for credit, a
  FRACTION of the sale, counted in the per-minute cost floor (founder, 20 Oct 2026). Not
  seeded: the gateway's rate for this account has not been read off a statement here, so
  until an operator attests it the floor omits it and says so.
* `bolna_number_month`, `carrier_number_month` — what a number rented at Bolna, and at the
  phone carrier our own call loop runs on, costs us a month in RUPEES (D-1097). Not seeded:
  Plivo publishes ₹200 a month for a domestic number (https://www.plivo.com/voice/pricing/in/,
  read 2 Dec 2026) and Bolna's number search quotes its own, and an operator attests what the
  invoice says.

* `pipecat_cloud_session_usd_min`, `pipecat_cloud_warm_usd_min` — what Pipecat Cloud charges
  for a minute one instance of our call loop carries a session, and for a minute one is held
  warm with none, in DOLLARS. Their docs only link to a pricing page
  (`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/fundamentals/scaling.md:261-293`),
  so an operator reads both off the account. They feed the cost floor and the warm-instance
  cost on the ops page, and the session minute is metered on a call that ran there, where the
  rung's own price leaves hosting out (`engine_minutes.engine_minute_cost`).
* `own_server_month` — what the call loop's own server costs a month in RUPEES, tax included. No
  call is metered at it: a month's rent is the same for one call and for ten thousand. The ops
  page says what it comes to per minute (`billing/loop_hosting`).
* `sarvam_voice_inr_kchar` — what Sarvam's voice costs us per thousand characters, in RUPEES.
  It prices the stand-in voice that speaks for a Studio voice that failed (and a Bolna voice
  backup on Sarvam), a leg no minute rate covers. It is not a voice price
  (`ops/model_pricing.TTS_PROVIDERS`): Sarvam's voice is no rung a client picks (D-629).
* `gnani_voice_inr_kchar` — what a Gnani voice costs us per thousand characters, in RUPEES: a
  Clear voice our own loop pays for by the character, apart from the minute (`own_stack.ran_on`).
  The figure Gnani publishes is listed beside it (`own_stack_costs.GNANI_SPEECH_INR_PER_KCHAR`).

No engine has a wallet top-up fee subject: only Bolna's part of a minute passes through a
wallet, so what loading it costs belongs in the attested rate. Rows of the subjects a
retired engine used stay in the table as history and are not read (D-1124).

An absent subject is UNPRICED, never zero: the meter writes a NULL cost and alarms, and the
floor names the missing input (hard rule 7).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, get_args

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import engine_holding
from whyb_shared.config import SELECTABLE_ENGINES

from apps.api.billing import rates
from apps.api.core.errors import ProblemError

CostSubject = Literal[
    "razorpay_topup_fee",
    "bolna_number_month",
    "carrier_number_month",
    "pipecat_cloud_session_usd_min",
    "pipecat_cloud_warm_usd_min",
    "sarvam_voice_inr_kchar",
    "own_server_month",
    "gnani_voice_inr_kchar",
]
COST_SUBJECTS: Final[tuple[str, ...]] = get_args(CostSubject)

#: Subjects that are a fraction of an amount (0 <= value < 1).
FRACTION_SUBJECTS: Final = frozenset({"razorpay_topup_fee"})
#: Subjects in dollars a minute.
USD_PER_MINUTE_SUBJECTS: Final = frozenset(
    {"pipecat_cloud_session_usd_min", "pipecat_cloud_warm_usd_min"}
)
#: Subjects in rupees per thousand characters. Every other subject is rupees a month.
INR_PER_KCHAR_SUBJECTS: Final = frozenset({"sarvam_voice_inr_kchar", "gnani_voice_inr_kchar"})
#: Sarvam's voice, per thousand characters: the stand-in's price (`workers/pipeline`).
SARVAM_VOICE_SUBJECT: Final[CostSubject] = "sarvam_voice_inr_kchar"
#: A Gnani voice's, which a call on one is costed at and no such voice is offered without.
GNANI_VOICE_SUBJECT: Final[CostSubject] = "gnani_voice_inr_kchar"
#: Pipecat Cloud's minute with a call on it, and its minute held warm with none.
LOOP_SESSION_SUBJECT: Final[CostSubject] = "pipecat_cloud_session_usd_min"
LOOP_WARM_SUBJECT: Final[CostSubject] = "pipecat_cloud_warm_usd_min"
#: The rent of the loop's own server.
LOOP_SERVER_SUBJECT: Final[CostSubject] = "own_server_month"


def _number_rent_subject(engine: str) -> CostSubject:
    if engine == "bolna":
        return "bolna_number_month"
    # Our own call loop rents from the phone carrier it runs on.
    return "carrier_number_month"


#: The monthly rent of a number rented for each engine: in its own console, or from the carrier.
ENGINE_NUMBER_RENT_SUBJECTS: Final[Mapping[str, CostSubject]] = MappingProxyType(
    {engine: _number_rent_subject(engine) for engine in sorted(SELECTABLE_ENGINES - {"fake"})}
)


def number_rent_subject_of(provider: str | None) -> CostSubject | None:
    """The attested rent a number recorded under `provider` is metered at: the engine's whose
    account rents it. None for a number no engine of ours rents."""
    return ENGINE_NUMBER_RENT_SUBJECTS.get(engine_holding(provider) or "")


#: The payment gateway's fee on a client's top-up.
GATEWAY_FEE_SUBJECT: Final[CostSubject] = "razorpay_topup_fee"

#: What each subject is, for the operator's console. Names the vendor: admin realm only.
SUBJECT_LABELS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "razorpay_topup_fee": "Razorpay fee on a client's top-up",
        "bolna_number_month": "Bolna number rent, per month",
        "carrier_number_month": "Phone carrier number rent, per month",
        "pipecat_cloud_session_usd_min": "Pipecat Cloud, a minute with a call on it",
        "pipecat_cloud_warm_usd_min": "Pipecat Cloud, a minute held warm",
        "sarvam_voice_inr_kchar": "Sarvam voice (the stand-in), per 1,000 characters",
        "own_server_month": "Our call loop's own server, per month",
        "gnani_voice_inr_kchar": "Gnani voice, per 1,000 characters",
    }
)

#: NUMERIC(14,6): eight integer digits.
_MAX_VALUE: Final = Decimal("100000000")


@dataclass(frozen=True, slots=True)
class AttestedCost:
    subject: str
    value: Decimal
    effective_from: datetime
    attested_at: datetime
    #: None only on the row carried over from the code constant.
    attested_by: str | None
    source_note: str


def _require_subject(subject: str) -> None:
    if subject not in COST_SUBJECTS:
        raise ProblemError(
            kind="not_found",
            code="cost_attestation_unknown_subject",
            title="No such cost",
            detail=f"{subject!r} is not one of {', '.join(COST_SUBJECTS)}.",
        )


async def attested_costs(session: AsyncSession, *, at: datetime) -> dict[str, AttestedCost]:
    """Every subject's figure in force at `at`. An unattested subject is ABSENT."""
    if at.tzinfo is None:
        raise ValueError("`at` must be timezone-aware")
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (subject) subject, value, effective_from, attested_at, "
                "attested_by, source_note FROM platform_cost_attestations "
                "WHERE effective_from <= :at ORDER BY subject, effective_from DESC"
            ),
            {"at": at},
        )
    ).all()
    return {
        str(row[0]): AttestedCost(
            subject=str(row[0]),
            value=Decimal(str(row[1])),
            effective_from=row[2],
            attested_at=row[3],
            attested_by=None if row[4] is None else str(row[4]),
            source_note=str(row[5]),
        )
        for row in rows
    }


async def attested_cost(
    session: AsyncSession, *, subject: CostSubject, at: datetime
) -> AttestedCost | None:
    """One subject's figure in force at `at`, or None while unattested."""
    return (await attested_costs(session, at=at)).get(subject)


def parse_cost_value(subject: str, raw: str) -> Decimal:
    """An operator's typed figure as an exact Decimal, or this subject's refusal. A fraction
    subject is typed in PERCENT ("2.36") and stored as a fraction."""
    _require_subject(subject)
    try:
        value = Decimal(raw.strip())
    except ArithmeticError:
        value = Decimal("NaN")
    fraction = subject in FRACTION_SUBJECTS
    stored = value / 100 if fraction and value.is_finite() else value
    exponent = stored.as_tuple().exponent if stored.is_finite() else None
    if (
        not stored.is_finite()
        or stored < 0
        or (fraction and stored >= 1)
        or (not fraction and (stored <= 0 or stored >= _MAX_VALUE))
        or (isinstance(exponent, int) and -exponent > 6)
    ):
        raise ProblemError(
            kind="validation",
            code="cost_attestation_invalid",
            title="That is not a valid figure",
            detail=(
                "A percentage from 0 up to (not including) 100, with at most four decimals."
                if fraction
                else "Dollars a minute: a positive decimal with at most six decimals."
                if subject in USD_PER_MINUTE_SUBJECTS
                else "Rupees per 1,000 characters: a positive decimal with at most six decimals."
                if subject in INR_PER_KCHAR_SUBJECTS
                else "Rupees a month: a positive decimal with at most six decimals."
            ),
            remediation="Type the figure from the invoice or statement, like 2.36 or 349.00.",
        )
    return stored


async def attest_cost(
    session: AsyncSession,
    *,
    subject: str,
    value: Decimal,
    effective_from: datetime,
    source_note: str,
    actor_id: object,
) -> AttestedCost:
    """Record one attested figure as a NEW effective-dated row. Never an UPDATE.

    The caller MUST be step-up confirmed and MUST write the audit row on this session, the
    contract `engine_minutes.attest_engine_minute_price` carries."""
    _require_subject(subject)
    # A dollar minute is a floor input and is never metered, so the ledger's scale is not its.
    if subject not in FRACTION_SUBJECTS | USD_PER_MINUTE_SUBJECTS:
        try:
            unit = "1,000 characters" if subject in INR_PER_KCHAR_SUBJECTS else "month"
            rates.assert_rate_is_meterable(value, subject=f"the attested {subject}", unit=unit)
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
                "SELECT 1 FROM platform_cost_attestations "
                "WHERE subject = :s AND effective_from = :ef"
            ),
            {"s": subject, "ef": effective_from},
        )
    ).first()
    if existing is not None:
        raise ProblemError(
            kind="conflict",
            code="cost_attestation_duplicate_instant",
            title="A figure already exists for this cost at this instant",
            detail="A correction is a NEW effective instant, never an edit of an existing one.",
        )
    row = (
        await session.execute(
            text(
                "INSERT INTO platform_cost_attestations "
                "(subject, effective_from, value, attested_by, source_note) "
                "VALUES (:s, :ef, :v, :by, :note) RETURNING attested_at"
            ),
            {"s": subject, "ef": effective_from, "v": value, "by": actor_id, "note": source_note},
        )
    ).one()
    return AttestedCost(
        subject=subject,
        value=value,
        effective_from=effective_from,
        attested_at=row[0],
        attested_by=str(actor_id),
        source_note=source_note,
    )


__all__ = [
    "COST_SUBJECTS",
    "ENGINE_NUMBER_RENT_SUBJECTS",
    "FRACTION_SUBJECTS",
    "GATEWAY_FEE_SUBJECT",
    "GNANI_VOICE_SUBJECT",
    "INR_PER_KCHAR_SUBJECTS",
    "LOOP_SERVER_SUBJECT",
    "LOOP_SESSION_SUBJECT",
    "LOOP_WARM_SUBJECT",
    "SARVAM_VOICE_SUBJECT",
    "SUBJECT_LABELS",
    "USD_PER_MINUTE_SUBJECTS",
    "AttestedCost",
    "CostSubject",
    "attest_cost",
    "attested_cost",
    "attested_costs",
    "number_rent_subject_of",
    "parse_cost_value",
]
