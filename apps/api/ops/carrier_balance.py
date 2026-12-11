"""The last reading of our Plivo balance, kept for the alarm and the set-up page.

An India Plivo account cannot top itself up and Plivo sends no balance webhook
(https://www.plivo.com/docs/faq/billing-and-invoices/payments, read 11 Dec 2026), so when the
balance runs out every call stops with hangup cause 1010 and nothing tells us first.
`workers/carrier_balance` reads the account every few minutes and keeps the reading here, in
Redis, because the page and the watch run in different processes and a lost reading costs one
interval.

The figure is kept exactly as Plivo states it. Plivo documents `cash_credits` as USD while an
India account pays in INR only; which one an India account reports is UNKNOWN, so nothing here
converts it or names a currency Plivo did not.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

from calevate_shared.config import Settings

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

KEY: Final = "calevate:carrier:plivo:balance"

#: `unread`: no figure has been read yet, or the last one is not a number.
BalanceStanding = Literal["unread", "ok", "low", "critical"]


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

    def figure(self) -> Decimal | None:
        try:
            return None if self.balance is None else Decimal(self.balance)
        except InvalidOperation:
            return None


def standing(reading: BalanceReading | None, cfg: Settings) -> BalanceStanding:
    figure = reading.figure() if reading is not None else None
    if figure is None:
        return "unread"
    if cfg.plivo_balance_critical and figure < cfg.plivo_balance_critical:
        return "critical"
    if cfg.plivo_balance_warning and figure < cfg.plivo_balance_warning:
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
