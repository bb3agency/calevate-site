"""The band one self-serve top-up must fall in: the console's `wallet_topup_min_inr` and
`wallet_topup_max_inr`.

Every reader goes through here rather than reading the two settings itself: the top-up
intent, the automatic recharge, the first-payment rule, the partner terms and the screens'
capability read must agree on one band, and a second reader is where a form starts offering
an amount the route refuses.

The floor stops the tiny test payments that cost more in provider fees than they add; the
ceiling is a typo guard, far more talk time than a small business buys at once. Both are
policy, not a price: neither reaches a ledger row or `unit_cost_paid` (hard rule 7).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final

from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings

_MIN_KEY: Final = "wallet_topup_min_inr"


def topup_min_inr() -> Decimal:
    """The least one top-up, first payment or automatic recharge may be."""
    return get_settings().wallet_topup_min_inr


def topup_max_inr() -> Decimal:
    """The most one self-serve top-up may be."""
    return get_settings().wallet_topup_max_inr


def assert_band_holds(key: str, stored: Any) -> None:
    """A console save that would put the floor above the ceiling is refused, so no amount
    is ever both too small and too large. `stored` is the validated JSON form (a decimal
    string)."""
    value = Decimal(str(stored))
    low, high = (value, topup_max_inr()) if key == _MIN_KEY else (topup_min_inr(), value)
    if low > high:
        raise ProblemError.business_rule(
            "topup_band_inverted",
            "The smallest top-up cannot be above the largest top-up.",
            remediation="Change the other limit first, or choose a value inside it.",
        )


__all__ = ["assert_band_holds", "topup_max_inr", "topup_min_inr"]
