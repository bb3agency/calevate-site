"""An amount another company stated, held with the currency it is in.

Plivo's account API says `12.5` where its console says ₹1,000: the API counts dollars and names
no currency, and code that took the figure for rupees paged about an account with nothing wrong
(19 Dec 2026, D-1138). So a figure read from a vendor enters our code only through
`vendor_amount`, which makes the reader name its currency, and `scripts/check_vendor_amounts`
fails the build on one read any other way.

`VendorAmount` has no arithmetic and no ordering on purpose: two amounts are added or compared
only as rupees, through `in_rupees`, which is given the vendor's own rate and answers None while
the currency, or the rate a dollar figure needs, is not known. What is not known is shown as the
vendor stated it and is never alarmed on as money, compared, or recorded as a cost.

`engine.CostBreakdown` is the priced cost of a call; this is the raw figure before any of that.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

Currency = Literal["INR", "USD"]

#: How far, as a share, a figure may sit from what a currency would make of it and still look
#: like that currency. Rupees and dollars are some eighty-fold apart, so a wide band is safe.
_LOOKS_LIKE: Final = Decimal("0.25")


@dataclass(frozen=True, slots=True)
class VendorAmount:
    """`figure` exactly as the vendor stated it. `currency` is None while nobody has confirmed
    it: neither the vendor's answer, its documentation, nor an operator."""

    figure: Decimal
    currency: Currency | None

    def in_rupees(self, inr_per_usd: Decimal | None) -> Decimal | None:
        # Nothing is nothing in either currency.
        if self.currency == "INR" or self.figure == 0:
            return self.figure
        if self.currency == "USD" and inr_per_usd is not None:
            return self.figure * inr_per_usd
        return None


def vendor_amount(raw: object, *, currency: Currency | None) -> VendorAmount | None:
    """A non-negative figure stated as text or a JSON number; None for anything else."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        figure = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return VendorAmount(figure, currency) if figure.is_finite() and figure >= 0 else None


def stated_currency(raw: object) -> Currency | None:
    """The currency an answer names in a field of its own; None for none, or one we cannot read."""
    named = raw.strip().upper() if isinstance(raw, str) else None
    return "INR" if named == "INR" else "USD" if named == "USD" else None


def looks_like(figure: Decimal, expected_inr: Decimal, inr_per_usd: Decimal) -> Currency | None:
    """Which currency `figure` would be in for it to agree with the rupees we expected; None when
    it agrees with neither. A hint to put in front of a person, never a confirmation."""
    if figure <= 0 or expected_inr <= 0:
        return None
    share = figure / expected_inr
    if abs(share - 1) <= _LOOKS_LIKE:
        return "INR"
    return "USD" if abs(share * inr_per_usd - 1) <= _LOOKS_LIKE else None


__all__ = ["Currency", "VendorAmount", "looks_like", "stated_currency", "vendor_amount"]
