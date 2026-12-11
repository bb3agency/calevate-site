"""Our Plivo balance, read every five minutes (`ops/carrier_balance` says why).

Three alarms, each closed the reading it no longer holds:

* `carrier_balance_low`: below `plivo_balance_warning`. Somebody should add money today.
* `carrier_balance_critical`: below `plivo_balance_critical`. Pages, because at nothing every
  call stops at once.
* `carrier_balance_unread`: two readings in a row read nothing, so we are blind to the balance
  for at least one whole interval. One failed read is a blip the next interval repeats; two is
  ten minutes in which the balance could have run out unseen.

Nothing runs on a deployment without Plivo keys.
"""

from __future__ import annotations

import time
from typing import Any, Final

import httpx

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.carriers import carrier, read_plivo_account
from apps.api.ops.carrier_balance import (
    BalanceReading,
    keep_balance,
    kept_balance,
    standing,
)

log = get_logger(__name__)

#: Every fifth minute, offset from the minutes other watches use.
BALANCE_MINUTES: Final = set(range(3, 60, 5))
BALANCE_SECOND: Final = 15
#: Readings in a row that read nothing before an operator is told.
UNREAD_ALARM_AFTER: Final = 2

_LOW: Final = "carrier_balance_low"
_CRITICAL: Final = "carrier_balance_critical"
_UNREAD: Final = "carrier_balance_unread"
_UNITS: Final = (
    "Plivo's API states it without a currency; its console shows this account's balance in "
    "rupees (read 11 Dec 2026)."
)


def _quiet() -> None:
    for code in (_LOW, _CRITICAL, _UNREAD):
        resolve_alert("CORE_LOGIC", code, episode=f"plivo:{code}")


def _judge(reading: BalanceReading) -> str:
    cfg = get_settings()
    found = standing(reading, cfg)
    shown = f"{reading.balance}" + (f" {reading.currency}" if reading.currency else "")
    if found == "critical":
        resolve_alert("CORE_LOGIC", _LOW, episode=f"plivo:{_LOW}")
        alert(
            "CORE_LOGIC",
            _CRITICAL,
            detail=f"Plivo's balance is {shown}, below {cfg.plivo_balance_critical}. At nothing "
            f"every call stops at once. Add money in Plivo's console now. {_UNITS}",
            episode=f"plivo:{_CRITICAL}",
        )
    elif found == "low":
        resolve_alert("CORE_LOGIC", _CRITICAL, episode=f"plivo:{_CRITICAL}")
        alert(
            "CORE_LOGIC",
            _LOW,
            detail=f"Plivo's balance is {shown}, below {cfg.plivo_balance_warning}. Indian "
            f"accounts are not topped up automatically: add money in Plivo's console. {_UNITS}",
            episode=f"plivo:{_LOW}",
        )
    else:
        resolve_alert("CORE_LOGIC", _LOW, episode=f"plivo:{_LOW}")
        resolve_alert("CORE_LOGIC", _CRITICAL, episode=f"plivo:{_CRITICAL}")
    return found


async def watch_carrier_balance(ctx: dict[str, Any]) -> str:
    del ctx
    if not carrier("plivo").ready():
        _quiet()
        return "not_configured"
    now = time.time()
    held = await kept_balance() or BalanceReading()
    try:
        account = await read_plivo_account()
    except (ProblemError, httpx.HTTPError, OSError) as exc:
        log.warning("carrier_balance_not_read", extra={"error": type(exc).__name__})
        account = None
    if account is None or account.balance is None:
        failed = held.failed(now)
        await keep_balance(failed)
        if failed.failures >= UNREAD_ALARM_AFTER:
            alert(
                "CORE_LOGIC",
                _UNREAD,
                detail=f"Plivo's balance could not be read {failed.failures} times in a row, so "
                "a balance running out would not be seen before calls stop. Check the Plivo keys "
                "with Check now on the engine set-up page.",
                episode=f"plivo:{_UNREAD}",
            )
        return "unread"
    reading = BalanceReading(
        balance=str(account.balance),
        currency=account.currency,
        account_type=account.account_type,
        billing_mode=account.billing_mode,
        read_at=now,
        tried_at=now,
    )
    await keep_balance(reading)
    resolve_alert("CORE_LOGIC", _UNREAD, episode=f"plivo:{_UNREAD}")
    return _judge(reading)


__all__ = ["BALANCE_MINUTES", "BALANCE_SECOND", "UNREAD_ALARM_AFTER", "watch_carrier_balance"]
