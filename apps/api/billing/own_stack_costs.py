"""What a minute costs on the engines that run on our own keys, part by part (D-1097).

On Bolna and on our own call loop nobody sells us a whole minute: a call is a phone line, a
platform or hosting fee, Sarvam's hearing, a voice, and our Gemini's tokens. The parts below are
the vendors' published prices. They have two readers:

* the cost floors (`rates.cost_floor_inr_per_min`), which judge a rate card before it is sold;
* the operator's price screen, which lists them beside the rate to attest.

Neither is a price a call is metered at. `unit_cost_paid` comes only from the rate an operator
attests for the rung's minute (`engine_minutes`), plus our model's tokens and, on Studio,
Cartesia's characters, each at its own attested price (hard rule 7).

Every constant is VENDOR-PUBLISHED and was read on its vendor's page on `READ_ON`. Pipecat Cloud
publishes no figure in its docs, so its minutes are console inputs an operator attests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from whyb_shared.config import OWN_KEY_ENGINES

if TYPE_CHECKING:
    from apps.api.billing.rates import FloorInputs

READ_ON: Final = date(2026, 12, 2)

#: Bolna's fee on a call whose speech and model all run on our keys, in dollars a minute
#: (`bolna-findings/snapshots/2026-12-02/pages/docs/frequently-asked-questions.md`, "Call
#: pricing"). With any one of the three missing Bolna bills that leg at its own rate instead
#: (`pricing/call-pricing.md`, "BYOK on the basic plan").
BOLNA_PLATFORM_USD_PER_MIN: Final = Decimal("0.02")
#: A warm instance (`min_agents`) is billed as reserved minutes around the clock: "`--min-agents 1`
#: accrues 1,440 reserved minutes a day" (`own-loop-findings/2026-12-11/pipecat-docs/
#: pipecat-cloud/fundamentals/scaling.md:292`). Its price per minute is attested, never a constant.
RESERVED_MINUTES_PER_INSTANCE_DAY: Final = 1440
#: Plivo's Indian line, inbound and outbound alike, audio streaming included, in 30-second steps:
#: ₹0.376 a minute on our India-region account's own pricing page (console, Billing > Plans &
#: pricing > Pricing, read 11 Dec 2026), which the plan card rounds to ₹0.19 per 30 seconds.
#: It is what Plivo bills, so it outranks the ₹0.38 on the public page.
PLIVO_LINE_INR_PER_MIN: Final = Decimal("0.376")
#: Sarvam's pay-as-you-go speech to text.
SARVAM_HEARING_INR_PER_MIN: Final = Decimal("0.49")
#: Sarvam's pay-as-you-go Bulbul voices, in rupees per thousand characters.
SARVAM_SPEECH_INR_PER_KCHAR: Final = MappingProxyType(
    {"bulbul:v4-flash": Decimal("2.00"), "bulbul:v3": Decimal("3.00")}
)
#: Gnani's, for every voice and model: "₹18 per 10,000 characters of `text`", prices excluding GST
#: (docs.gnani.ai `resources/limits-and-billing`, read `GNANI_READ_ON`). Under Sarvam's cheapest, so
#: the Clear floor, struck on Sarvam's voice, holds for a call on a Gnani one.
GNANI_SPEECH_INR_PER_KCHAR: Final = Decimal("1.80")
GNANI_READ_ON: Final = date(2026, 12, 19)
GNANI_PAGE: Final = "https://docs.gnani.ai/resources/limits-and-billing"

_SARVAM_PAGE: Final = "https://www.sarvam.ai/api-pricing"
_PLIVO_PAGE: Final = "https://www.plivo.com/voice/pricing/in/"
_THOUSAND: Final = Decimal(1000)


@dataclass(frozen=True, slots=True)
class MinutePart:
    """One published part of a minute, as the operator's price screen lists it."""

    label: str
    #: The figure as the vendor states it.
    published: str
    #: What that is in rupees for one call minute, at the basis the floor is struck at.
    inr_per_min: Decimal
    source: str
    #: What the published figure leaves out, when it leaves something out.
    note: str | None = None


def _platform(engine: str, inputs: FloorInputs) -> MinutePart | None:
    if engine == "bolna":
        return MinutePart(
            label="Bolna's platform fee",
            published="$0.02 a minute",
            inr_per_min=BOLNA_PLATFORM_USD_PER_MIN * inputs.usd_inr,
            source="https://www.bolna.ai/docs/frequently-asked-questions",
            note="Only while Sarvam, Gemini and Cartesia all run on our keys. Wallet top-ups in "
            "rupees carry 18% GST.",
        )
    return _loop_hosting(inputs)


_PCC_PRICING: Final = "https://www.daily.co/pricing/pipecat-cloud/"


def _loop_hosting(inputs: FloorInputs) -> MinutePart | None:
    """Where the loop runs is a console setting. On our own server the server is a monthly
    bill, not a price per minute, so the minute has no hosting part. On Pipecat Cloud it is the
    operator's attested session minute (`cost_attestations.LOOP_SESSION_SUBJECT`): their docs
    only link to a pricing page (`pipecat-cloud/fundamentals/active-sessions.md:26`), so nothing
    here is a constant, and an unattested figure is left out of the floor and named
    (`FloorInputs.unattested`). Warm instances are a daily cost, not a call's, and the ops
    Pipecat Cloud panel shows it."""
    if not inputs.loop_hosted:
        return None
    active = inputs.loop_session_usd_min
    warm = (
        f"Warm instances are billed besides: {RESERVED_MINUTES_PER_INSTANCE_DAY:,} reserved "
        "minutes a day each, on the Pipecat Cloud panel."
    )
    if active is None:
        return MinutePart(
            label="Running the call loop on Pipecat Cloud",
            published="Not attested",
            inr_per_min=Decimal(0),
            source=_PCC_PRICING,
            note="Attest the minute with a call on it below; until then this floor leaves it "
            f"out. {warm}",
        )
    return MinutePart(
        label="Running the call loop on Pipecat Cloud",
        published=f"${active} a minute with a call on it (attested)",
        inr_per_min=active * inputs.usd_inr,
        source=_PCC_PRICING,
        note=warm,
    )


def warm_usd_per_day(min_agents: int, usd_per_warm_min: Decimal | None) -> Decimal | None:
    """What `min_agents` warm instances cost a day on Pipecat Cloud, or None while the warm
    minute is not attested. EXACT."""
    if usd_per_warm_min is None:
        return None
    return usd_per_warm_min * RESERVED_MINUTES_PER_INSTANCE_DAY * max(min_agents, 0)


def _line(carrier: str) -> MinutePart:
    return MinutePart(
        label="The phone line",
        published="₹0.376 a minute on Plivo, in 30-second steps",
        inr_per_min=PLIVO_LINE_INR_PER_MIN,
        source=_PLIVO_PAGE,
        note=None
        if carrier == "plivo"
        else "This account is not on Plivo and its carrier publishes no price. Read the rate "
        "off the carrier's quote.",
    )


def _hearing() -> MinutePart:
    return MinutePart(
        label="Sarvam's speech to text",
        published="₹0.49 a minute",
        inr_per_min=SARVAM_HEARING_INR_PER_MIN,
        source=_SARVAM_PAGE,
    )


def _clear_voice(model: str, chars_per_call_minute: Decimal) -> MinutePart:
    # A model not on the list is costed at the dearest one, so an unread price raises the floor.
    per_kchar = SARVAM_SPEECH_INR_PER_KCHAR.get(model) or max(SARVAM_SPEECH_INR_PER_KCHAR.values())
    spoken = format(chars_per_call_minute.quantize(Decimal(1), rounding=ROUND_HALF_UP), "f")
    return MinutePart(
        label="Sarvam's voice",
        published=f"₹{per_kchar} per 1,000 characters",
        inr_per_min=per_kchar * chars_per_call_minute / _THOUSAND,
        source=_SARVAM_PAGE,
        note=f"At {spoken} characters spoken in a call minute.",
    )


def _carrier_of(engine: str) -> str:
    if engine not in OWN_KEY_ENGINES:
        raise ValueError(f"{engine!r} does not run on our own keys")
    from apps.api.core.settings import get_settings

    settings = get_settings()
    return settings.bolna_telephony_provider if engine == "bolna" else settings.carrier


def carrier_parts(engine: str) -> tuple[MinutePart, ...]:
    """What a call that ended before the agent spoke costs: the phone line alone."""
    return (_line(_carrier_of(engine)),)


def shared_parts(engine: str, *, inputs: FloorInputs) -> tuple[MinutePart, ...]:
    """The parts both rungs pay on `engine`: the fee or hosting, the line and the hearing."""
    line = _line(_carrier_of(engine))
    hosting = _platform(engine, inputs)
    return (*(() if hosting is None else (hosting,)), line, _hearing())


def minute_parts(
    engine: str, *, clear: bool, inputs: FloorInputs, clear_model: str | None = None
) -> tuple[MinutePart, ...]:
    """What the attested minute of one rung has to cover. Clear's holds Sarvam's voice; Studio's
    does not, because Cartesia is metered by the character it speaks."""
    shared = shared_parts(engine, inputs=inputs)
    if not clear:
        return shared
    if clear_model is None:
        from apps.api.core.settings import get_settings

        clear_model = get_settings().own_stack_clear_tts_model
    return (*shared, _clear_voice(clear_model, inputs.speaking_rate.chars_per_call_minute))


def parts_total(parts: tuple[MinutePart, ...]) -> Decimal:
    return sum((part.inr_per_min for part in parts), Decimal(0))


__all__ = [
    "BOLNA_PLATFORM_USD_PER_MIN",
    "GNANI_PAGE",
    "GNANI_READ_ON",
    "GNANI_SPEECH_INR_PER_KCHAR",
    "PLIVO_LINE_INR_PER_MIN",
    "READ_ON",
    "RESERVED_MINUTES_PER_INSTANCE_DAY",
    "SARVAM_HEARING_INR_PER_MIN",
    "SARVAM_SPEECH_INR_PER_KCHAR",
    "MinutePart",
    "carrier_parts",
    "minute_parts",
    "parts_total",
    "shared_parts",
    "warm_usd_per_day",
]
