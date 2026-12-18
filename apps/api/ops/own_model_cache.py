"""How much of our own model's input was served from Google's cache (D-839, founder 20 Oct).

A call on our own model (D-764) is metered with the input tokens the engine counted and the
part of them it read from the provider's cache (`usage_events.meta.llm_input_tokens` and
`llm_cached_input_tokens` on the call's `llm_ktok_in` row, written by `workers/pipeline`).
Cached input is billed cheaper, so the share is what tells an operator whether the cost floor's
uncached assumption is far from what calls cost. It is read per call, for the admin Spend
screen's call list (`call_cache_shares`, tenant session).

A call whose counts are missing (metered before the engine reported them) is left out, never
counted as zero cached.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.logging import get_logger

log = get_logger(__name__)

#: The most calls one per-call read answers for (the Spend screen lists the costliest 50).
MAX_CALLS: Final = 200

_COUNTED: Final = (
    "unit_type = 'llm_ktok_in' AND meta->>'own_model' IS NOT NULL "
    "AND meta->>'llm_input_tokens' IS NOT NULL "
    "AND meta->>'llm_cached_input_tokens' IS NOT NULL"
)
_PER_CALL: Final = (
    "SELECT call_id, SUM((meta->>'llm_cached_input_tokens')::bigint), "
    "SUM((meta->>'llm_input_tokens')::bigint) FROM usage_events "
    f"WHERE call_id = ANY(:ids) AND {_COUNTED} GROUP BY call_id"
)


@dataclass(frozen=True, slots=True)
class CacheShare:
    cached_input_tokens: int
    input_tokens: int
    calls: int

    @property
    def share(self) -> Decimal | None:
        """Cached input as a fraction of all input, to four places; None with no input."""
        if self.input_tokens <= 0:
            return None
        return (Decimal(self.cached_input_tokens) / Decimal(self.input_tokens)).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )


async def call_cache_shares(session: AsyncSession, call_ids: list[UUID]) -> dict[UUID, CacheShare]:
    """Each listed own-model call's cached and total input; other calls are absent. Tenant
    session: RLS is the filter."""
    if not call_ids:
        return {}
    rows = (await session.execute(text(_PER_CALL), {"ids": call_ids[:MAX_CALLS]})).all()
    return {
        UUID(str(r[0])): CacheShare(cached_input_tokens=int(r[1]), input_tokens=int(r[2]), calls=1)
        for r in rows
    }


__all__ = ["MAX_CALLS", "CacheShare", "call_cache_shares"]
