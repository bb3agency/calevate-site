"""Plivo's published India prices as last read, kept for the operator's price screen (WP4).

A reading is shown beside the rates an operator attested and compared with them by the daily
check (`apps/workers/plivo_reads.check_carrier_prices`). It is held in Redis and nowhere a cost
is computed from: `billing/rates` and the attestation tables never read it (hard rule 7).
Figures stay the decimal strings Plivo sent, beside the currency they are confirmed to be in.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Final

from redis.exceptions import RedisError

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

KEY: Final = "whyb:plivo:price_list"
#: Three daily checks: a reading older than that is not shown as current.
KEEP_S: Final = 3 * 86400


@dataclass(frozen=True, slots=True)
class ListPriceReading:
    inbound_per_min: str | None
    outbound_per_min: str | None
    number_month: str | None
    #: The currency, from Plivo's answer or the console setting; None while unknown.
    currency: str | None
    #: Where `currency` came from: `answer`, `console`, or None.
    currency_from: str | None
    read_at: str


async def keep(reading: ListPriceReading) -> None:
    await get_redis().set(KEY, json.dumps(asdict(reading)), ex=KEEP_S)


async def last_reading() -> ListPriceReading | None:
    """The last reading, or None when there is none or Redis cannot say."""
    try:
        raw = await get_redis().get(KEY)
    except RedisError:
        log.warning("carrier_list_price_unreadable")
        return None
    if not raw:
        return None
    try:
        return ListPriceReading(**json.loads(raw))
    except (TypeError, ValueError):
        log.warning("carrier_list_price_malformed")
        return None


__all__ = ["KEEP_S", "KEY", "ListPriceReading", "keep", "last_reading"]
