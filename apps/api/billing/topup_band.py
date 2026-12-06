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

from calevate_shared.config import Settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import typed_value
from apps.api.core.settings import env_declares, get_settings

_MIN_KEY: Final = "wallet_topup_min_inr"
_MAX_KEY: Final = "wallet_topup_max_inr"

#: One lock for BOTH keys. The console's own lock is per key, so a save of the floor and a
#: save of the ceiling never wait for each other: each would check the other's old value,
#: both would land, and the band would be inverted with no save refused.
_BAND_LOCK: Final = "platform_config:wallet_topup_band"


def topup_min_inr() -> Decimal:
    """The least one top-up, first payment or automatic recharge may be."""
    return get_settings().wallet_topup_min_inr


def topup_max_inr() -> Decimal:
    """The most one self-serve top-up may be."""
    return get_settings().wallet_topup_max_inr


async def _stored_limit(session: AsyncSession, key: str) -> Decimal:
    """The other limit as committed now: its console row, or the environment or default
    when it has none. Not `get_settings()`, which is this process's last refresh and can
    predate a save another process has just committed. A row the environment shadows, or
    one this release no longer accepts, is not in force (`platform_config._resolve`)."""
    row = (
        await session.execute(
            text("SELECT value FROM platform_settings WHERE key = :k"), {"k": key}
        )
    ).first()
    typed = None if row is None or env_declares(key) else typed_value(key, row[0])
    return Decimal(str(getattr(Settings(), key) if typed is None else typed))


async def assert_band_holds(session: AsyncSession, key: str, stored: Any) -> None:
    """A console save that would put the floor above the ceiling is refused, so no amount
    is ever both too small and too large. `stored` is the validated JSON form (a decimal
    string). Holds the band's lock until the caller's transaction, which writes the row,
    ends."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": _BAND_LOCK}
    )
    value = Decimal(str(stored))
    other = await _stored_limit(session, _MAX_KEY if key == _MIN_KEY else _MIN_KEY)
    low, high = (value, other) if key == _MIN_KEY else (other, value)
    if low > high:
        raise ProblemError.business_rule(
            "topup_band_inverted",
            "The smallest top-up cannot be above the largest top-up.",
            remediation="Change the other limit first, or choose a value inside it.",
        )


__all__ = ["assert_band_holds", "topup_max_inr", "topup_min_inr"]
