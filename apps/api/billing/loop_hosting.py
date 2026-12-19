"""What running our call loop costs in each of its two homes, side by side (D-1140).

Our own server is a month's rent whatever it carries; Pipecat Cloud is a fee for every minute a call
is on it. Which is cheaper depends on the minutes, so the operator is shown both at this month's
minutes and the number of minutes at which they cost the same. Both figures are attested
(`cost_attestations`), never ours to state: with either missing, what rests on it is left out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.cost_attestations import (
    LOOP_SERVER_SUBJECT,
    LOOP_SESSION_SUBJECT,
    attested_costs,
)
from apps.api.billing.engine_minutes import ENGINE_RATE_KEYS, attested_minute_prices
from apps.api.billing.plans import ist_billing_month
from apps.api.core.fx import usd_inr_rate_now

_SIXTY = Decimal(60)


@dataclass(frozen=True, slots=True)
class LoopHosting:
    #: Agents' minutes on calls this IST month, over every client.
    minutes: Decimal
    server_inr_month: Decimal | None
    cloud_inr_per_min: Decimal | None
    #: Rungs of our own loop whose recorded minute still holds hosting.
    prices_with_hosting: tuple[str, ...]

    @property
    def server_inr_per_min(self) -> Decimal | None:
        """The rent shared over this month's minutes; None with no call yet."""
        if self.server_inr_month is None or not self.minutes:
            return None
        return self.server_inr_month / self.minutes

    @property
    def cloud_inr_month(self) -> Decimal | None:
        return None if self.cloud_inr_per_min is None else self.cloud_inr_per_min * self.minutes

    @property
    def breakeven_minutes(self) -> Decimal | None:
        """Above these minutes a month our own server is the cheaper of the two."""
        if self.server_inr_month is None or not self.cloud_inr_per_min:
            return None
        return (self.server_inr_month / self.cloud_inr_per_min).to_integral_value(ROUND_CEILING)


async def loop_hosting(session: AsyncSession, *, at: datetime) -> LoopHosting:
    """Any session: none of the tables read carries a tenant."""
    costs = await attested_costs(session, at=at)
    server, cloud = costs.get(LOOP_SERVER_SUBJECT), costs.get(LOOP_SESSION_SUBJECT)
    seconds = await session.scalar(
        text("SELECT call_seconds FROM platform_speaking_rate WHERE month = :month"),
        {"month": ist_billing_month(at)},
    )
    prices = await attested_minute_prices(session, engine="pipecat", at=at)
    return LoopHosting(
        minutes=Decimal(str(seconds or 0)) / _SIXTY,
        server_inr_month=None if server is None else server.value,
        cloud_inr_per_min=None if cloud is None else cloud.value * usd_inr_rate_now().rate,
        prices_with_hosting=tuple(
            key for key in ENGINE_RATE_KEYS if key in prices and prices[key].includes_hosting
        ),
    )


__all__ = ["LoopHosting", "loop_hosting"]
