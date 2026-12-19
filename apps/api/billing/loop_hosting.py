"""What running our call loop costs in each of its two homes, side by side (D-1140).

Our own server is a month's rent whatever it carries. Pipecat Cloud is a fee for every minute a call
is on it, and one for every minute a copy is kept ready: without a ready copy a caller waits ten
seconds or more in silence, so the comparison that means anything has one. Which is cheaper depends
on the minutes, so the operator is shown both at this month's minutes and at a few others, and the
minutes at which they cost the same (the table of
`docs/evidence/cost-per-minute-2026-12-19.md`, section 4, at the figures in force). Every price is
attested (`cost_attestations`), never ours to state: with one missing, what rests on it is left out.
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
    LOOP_WARM_SUBJECT,
    attested_costs,
)
from apps.api.billing.engine_minutes import ENGINE_RATE_KEYS, attested_minute_prices
from apps.api.billing.own_stack_costs import warm_usd_per_day
from apps.api.billing.plans import ist_billing_month
from apps.api.core.fx import usd_inr_rate_now

_SIXTY = Decimal(60)
#: Minutes a month the two are compared at, beside this month's own.
COMPARED_AT = (Decimal(500), Decimal(1000), Decimal(3000), Decimal(10000))
#: The month a ready copy is priced over, as the evidence does.
_DAYS = 30


@dataclass(frozen=True, slots=True)
class AtMinutes:
    minutes: Decimal
    server_inr_per_min: Decimal | None
    cloud_inr_per_min: Decimal | None


@dataclass(frozen=True, slots=True)
class LoopHosting:
    #: Agents' minutes on calls this IST month, over every client.
    minutes: Decimal
    server_inr_month: Decimal | None
    cloud_inr_per_min: Decimal | None
    #: One copy kept ready on Pipecat Cloud for a month.
    cloud_ready_inr_month: Decimal | None
    #: Rungs of our own loop whose recorded minute still holds hosting.
    prices_with_hosting: tuple[str, ...]

    def at(self, minutes: Decimal) -> AtMinutes:
        """A minute of hosting in each place, at so many a month. None with no minutes."""
        server = cloud = None
        if minutes and self.server_inr_month is not None:
            server = self.server_inr_month / minutes
        if (
            minutes
            and self.cloud_inr_per_min is not None
            and self.cloud_ready_inr_month is not None
        ):
            cloud = self.cloud_inr_per_min + self.cloud_ready_inr_month / minutes
        return AtMinutes(minutes, server, cloud)

    @property
    def breakeven_minutes(self) -> Decimal | None:
        """From these minutes a month our own server is the cheaper; 0 when it always is."""
        if (
            self.server_inr_month is None
            or self.cloud_ready_inr_month is None
            or not self.cloud_inr_per_min
        ):
            return None
        more = max(self.server_inr_month - self.cloud_ready_inr_month, Decimal(0))
        return (more / self.cloud_inr_per_min).to_integral_value(ROUND_CEILING)


async def loop_hosting(session: AsyncSession, *, at: datetime) -> LoopHosting:
    """Any session: none of the tables read carries a tenant."""
    costs = await attested_costs(session, at=at)
    server, cloud = costs.get(LOOP_SERVER_SUBJECT), costs.get(LOOP_SESSION_SUBJECT)
    ready = warm_usd_per_day(
        1, costs[LOOP_WARM_SUBJECT].value if LOOP_WARM_SUBJECT in costs else None
    )
    rupees = usd_inr_rate_now().rate
    seconds = await session.scalar(
        text("SELECT call_seconds FROM platform_speaking_rate WHERE month = :month"),
        {"month": ist_billing_month(at)},
    )
    prices = await attested_minute_prices(session, engine="pipecat", at=at)
    return LoopHosting(
        minutes=Decimal(str(seconds or 0)) / _SIXTY,
        server_inr_month=None if server is None else server.value,
        cloud_inr_per_min=None if cloud is None else cloud.value * rupees,
        cloud_ready_inr_month=None if ready is None else ready * _DAYS * rupees,
        prices_with_hosting=tuple(
            key for key in ENGINE_RATE_KEYS if key in prices and prices[key].includes_hosting
        ),
    )


__all__ = ["COMPARED_AT", "AtMinutes", "LoopHosting", "loop_hosting"]
