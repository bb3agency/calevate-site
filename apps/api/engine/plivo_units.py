"""Which currency each of Plivo's API figures is in, on our account.

Plivo's documents (read 19 Dec 2026) call `cash_credits` "Account credits in USD"
(docs/account/api/account.md), a stream's `billed_amount` "Cost in USD"
(docs/voice-agents/audio-streaming/api/audio-streams.md) and a number's `monthly_rental_rate`
"Monthly rental fee in USD" (docs/numbers/phone-numbers.md). They name no currency for a call's
`total_amount` (docs/voice/api/calls.md), the notice's `TotalCost` (docs/voice/xml/overview.md) or
the price list (docs/account/api/pricing.md), and no page says what an India account, which pays
in rupees only, is told. So the figures an alarm or a comparison rests on are in what an operator
confirmed in the console, whose setting keeps who said so, when and where they read it. The full
inventory is `docs/evidence/money-units-2026-12-19.md`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final, Literal

from apps.api.core.fx import usd_inr_rate_now
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import Currency, looks_like

PlivoFigure = Literal["balance", "charge", "price_list", "rent"]

#: A stream's `billed_amount`, which Plivo documents in dollars.
DOCUMENTED: Final[Currency] = "USD"

CURRENCY_WORDS: Final[dict[Currency, str]] = {"INR": "rupees", "USD": "dollars"}


def confirmed_currency(figure: PlivoFigure) -> Currency | None:
    """What an operator confirmed; None until one has."""
    cfg = get_settings()
    if figure == "balance":
        return cfg.plivo_balance_currency
    if figure == "rent":
        return cfg.plivo_rent_currency
    return cfg.plivo_charge_currency if figure == "charge" else cfg.plivo_price_list_currency


def plivo_inr_per_usd() -> Decimal | None:
    """The rupees Plivo itself counts for a dollar, which is not the market's rate."""
    return get_settings().plivo_inr_per_usd


def likely_currency(figure: Decimal, expected_inr: Decimal) -> Currency | None:
    """`looks_like` at Plivo's own rate, or at ours until somebody has recorded Plivo's."""
    return looks_like(figure, expected_inr, plivo_inr_per_usd() or usd_inr_rate_now().rate)


__all__ = [
    "CURRENCY_WORDS",
    "DOCUMENTED",
    "PlivoFigure",
    "confirmed_currency",
    "likely_currency",
    "plivo_inr_per_usd",
]
