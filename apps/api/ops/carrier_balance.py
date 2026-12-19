"""The last reading of our Plivo balance, kept for the alarm and the set-up page.

An India Plivo account cannot top itself up and Plivo sends no balance webhook
(https://www.plivo.com/docs/faq/billing-and-invoices/payments, read 11 Dec 2026), so when the
balance runs out every call stops with hangup cause 1010 and nothing tells us first.
`workers/carrier_balance` reads the account every few minutes and keeps the reading here, in
Redis, because the page and the watch run in different processes and a lost reading costs one
interval.

The figure is kept exactly as Plivo states it and named when it is judged, so a unit confirmed or
corrected in the console applies to the reading already held. It is judged and shown in rupees at
Plivo's own rupees per dollar, never the market's: on our India account `cash_credits` 12.5 was
₹1,000 in Plivo's console (19 Dec 2026). Until both are confirmed it is shown as stated and no
balance alarm is raised or kept.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Final, Literal

from whyb_shared.config import Settings

from apps.api.billing.display import exact_inr
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.vendor_money import VendorAmount, stated_currency, vendor_amount
from apps.api.engine.plivo_units import confirmed_currency, plivo_inr_per_usd

log = get_logger(__name__)

KEY: Final = "whyb:carrier:plivo:balance"

#: `unread`: no figure has been read yet, or the last one is not a number. `unconfirmed`: nobody
#: has said what the figure is in, so it is neither enough nor low.
BalanceStanding = Literal["unread", "unconfirmed", "ok", "low", "critical"]


@dataclass(frozen=True, slots=True)
class BalanceReading:
    #: The last figure read, as Plivo stated it; None until one was.
    balance: str | None = None
    #: A currency only where Plivo's answer named one.
    currency: str | None = None
    account_type: str | None = None
    billing_mode: str | None = None
    #: Unix seconds of the last figure, and of the last attempt to read one.
    read_at: float | None = None
    tried_at: float | None = None
    #: Attempts in a row that read nothing.
    failures: int = 0

    def failed(self, at: float) -> BalanceReading:
        return replace(self, tried_at=at, failures=self.failures + 1)

    def amount(self) -> VendorAmount | None:
        return vendor_amount(
            self.balance, currency=stated_currency(self.currency) or confirmed_currency("balance")
        )

    def rupees(self) -> Decimal | None:
        held = self.amount()
        return None if held is None else held.in_rupees(plivo_inr_per_usd())

    def shown(self) -> str | None:
        """ "₹1,000 (12.5 credits)", or the bare figure saying its unit is not confirmed."""
        held, rupees = self.amount(), self.rupees()
        if held is None:
            return None
        if rupees is None:
            return f"{held.figure} (unit not confirmed)"
        return f"{exact_inr(rupees)} ({held.figure.normalize():f} credits)"


def standing(reading: BalanceReading | None, cfg: Settings) -> BalanceStanding:
    if reading is None or reading.amount() is None:
        return "unread"
    rupees = reading.rupees()
    if rupees is None:
        return "unconfirmed"
    if cfg.plivo_balance_critical and rupees < cfg.plivo_balance_critical:
        return "critical"
    if cfg.plivo_balance_warning and rupees < cfg.plivo_balance_warning:
        return "low"
    return "ok"


async def kept_balance() -> BalanceReading | None:
    """None when nothing was kept, or Redis cannot say."""
    try:
        held = json.loads(await get_redis().get(KEY) or "null")
        return BalanceReading(**held) if isinstance(held, dict) else None
    except Exception as exc:
        log.warning("carrier_balance_unread_from_store", extra={"error": type(exc).__name__})
        return None


async def keep_balance(reading: BalanceReading) -> None:
    """Never raises: a reading that cannot be kept is taken again at the next interval."""
    try:
        await get_redis().set(KEY, json.dumps(asdict(reading)))
    except Exception as exc:
        log.warning("carrier_balance_not_kept", extra={"error": type(exc).__name__})


__all__ = [
    "KEY",
    "BalanceReading",
    "BalanceStanding",
    "keep_balance",
    "kept_balance",
    "standing",
]
