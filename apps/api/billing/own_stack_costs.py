"""What a minute costs on the engines that run on our own keys, part by part (D-1097).

On Bolna and on our own call loop nobody sells us a whole minute: a call is a phone line, a
platform or hosting fee, Sarvam's hearing, a voice, and our Gemini's tokens. The parts below are
the vendors' published prices. They have two readers:

* the cost floors (`rates.cost_floor_inr_per_min`), which judge a rate card before it is sold;
* the operator's price screen, which lists them beside the rate to attest.

Neither is a price a call is metered at. `unit_cost_paid` comes only from the rate an operator
attests for the rung's minute (`engine_minutes`), plus our model's tokens and, on Studio,
Cartesia's characters, each at its own attested price (hard rule 7).

Every figure is VENDOR-PUBLISHED and was read on its vendor's page on `READ_ON`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from calevate_shared.config import OWN_KEY_ENGINES

if TYPE_CHECKING:
    from apps.api.billing.rates import FloorInputs

READ_ON: Final = date(2026, 12, 2)

#: Bolna's fee on a call whose speech and model all run on our keys, in dollars a minute
#: (`bolna-findings/snapshots/2026-12-02/pages/docs/frequently-asked-questions.md`, "Call
#: pricing"). With any one of the three missing Bolna bills that leg at its own rate instead
#: (`pricing/call-pricing.md`, "BYOK on the basic plan").
BOLNA_PLATFORM_USD_PER_MIN: Final = Decimal("0.02")
#: Pipecat Cloud's smallest machine (`agent-1x`) while a call is on it, in dollars a minute.
PIPECAT_CLOUD_USD_PER_MIN: Final = Decimal("0.01")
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


def _platform(engine: str, usd_inr: Decimal) -> MinutePart:
    if engine == "bolna":
        return MinutePart(
            label="Bolna's platform fee",
            published="$0.02 a minute",
            inr_per_min=BOLNA_PLATFORM_USD_PER_MIN * usd_inr,
            source="https://www.bolna.ai/docs/frequently-asked-questions",
            note="Only while Sarvam, Gemini and Cartesia all run on our keys. Wallet top-ups in "
            "rupees carry 18% GST.",
        )
    return MinutePart(
        label="Running the call loop",
        published="$0.01 a minute on Pipecat Cloud",
        inr_per_min=PIPECAT_CLOUD_USD_PER_MIN * usd_inr,
        source="https://www.daily.co/pricing/pipecat-cloud/",
        note="On our own server this is the server's monthly bill divided by the month's minutes.",
    )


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


def shared_parts(engine: str, *, usd_inr: Decimal) -> tuple[MinutePart, ...]:
    """The parts both rungs pay on `engine`: the fee or hosting, the line and the hearing."""
    line = _line(_carrier_of(engine))
    return (_platform(engine, usd_inr), line, _hearing())


def minute_parts(
    engine: str, *, clear: bool, inputs: FloorInputs, clear_model: str | None = None
) -> tuple[MinutePart, ...]:
    """What the attested minute of one rung has to cover. Clear's holds Sarvam's voice; Studio's
    does not, because Cartesia is metered by the character it speaks."""
    shared = shared_parts(engine, usd_inr=inputs.usd_inr)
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
    "PIPECAT_CLOUD_USD_PER_MIN",
    "PLIVO_LINE_INR_PER_MIN",
    "READ_ON",
    "SARVAM_HEARING_INR_PER_MIN",
    "SARVAM_SPEECH_INR_PER_KCHAR",
    "MinutePart",
    "carrier_parts",
    "minute_parts",
    "parts_total",
    "shared_parts",
]
