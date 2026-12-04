"""How many of our own loop's places one business may hold (D-1102).

The loop is shared, and a place nobody of one business holds is one the next business's caller
needs. A business gets `own_loop_places_per_business_pct` of the places, and never more than the
calls its plan allows at once (`plans.concurrency_ceiling`). Inside its own share its callers come
before its campaigns, by the arithmetic the whole account is held to (`dial_lines`): a dial must
leave the reserve free, a caller may take it.

Bolna needs none of this: "inbound calls are never restricted or queued"
(`bolna-findings/snapshots/2026-12-02/pages/docs/pricing/outbound-calling-concurrency.md`).
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from calevate_shared.config import Settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.plans import NOW_SQL, plan_in_effect_sql
from apps.api.engine.dial_lines import inbound_line_reserve

#: A caller talking to a person has left the loop, and so has a call it has reported; a call the
#: phone company has ended has too, whatever became of its report.
_HELD_SQL: Final = text(
    "SELECT count(*) FILTER (WHERE direction = 'inbound' AND status = 'in_progress'), "
    "count(*) FILTER (WHERE direction = 'outbound') FROM voice_calls "
    "WHERE settled_at IS NULL AND reported_at IS NULL AND carrier_over_at IS NULL "
    "AND handed_over_at IS NULL "
    "AND status IN ('queued', 'ringing', 'in_progress')"
)
_CEILING_SQL: Final = text(f"SELECT ({plan_in_effect_sql('concurrency_ceiling', at=NOW_SQL)})")


def places_of(cfg: Settings, ceiling: int | None) -> int:
    """At least one, whatever the plan says: a business with a number answers it."""
    share = cfg.pipecat_max_concurrent_calls * cfg.own_loop_places_per_business_pct // 100
    return max(1, share if ceiling is None else min(share, ceiling))


def places_for_dials(cfg: Settings, places: int) -> int:
    reserve = inbound_line_reserve(places, cfg.inbound_reserved_lines, cfg.inbound_reserve_ratio)
    return max(1, places - reserve)


async def has_room(session: AsyncSession, cfg: Settings, *, tenant_id: UUID, caller: bool) -> bool:
    """May the call just written in this transaction stay? It is counted with the rest, under a
    lock, so two at once cannot both be the last. `caller`: somebody rang in."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"voice-places:{tenant_id}"},
    )
    callers, dials = (await session.execute(_HELD_SQL)).one()
    places = places_of(cfg, (await session.execute(_CEILING_SQL, {"tid": tenant_id})).scalar())
    held = int(callers) + int(dials)
    return held <= (places if caller else places_for_dials(cfg, places))


__all__ = ["has_room", "places_for_dials", "places_of"]
