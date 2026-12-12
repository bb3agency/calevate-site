"""What `billing/engine_minutes` refuses before an attested minute price is stored (hard rule 7).

A minute price is NUMERIC rupees per minute, strictly positive, storable in the ledger's
column, and attested once per effective instant; a lookup needs an instant with a zone.
Each refusal is asserted by its code. The duplicate case attests inside one transaction
that the refusal rolls back, so no price row outlives the test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.api.billing.engine_minutes import (
    attest_engine_minute_price,
    attested_minute_prices,
    clear_rate_key,
)
from apps.api.core.errors import ProblemError
from apps.api.db.session import untenanted_session
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.call_fixtures import operator as _operator

pytestmark = pytest.mark.asyncio

ENGINE = "bolna"
_NOTE = "engine minute refusal test"


async def _attest(session: AsyncSession, inr: str, at: datetime) -> None:
    await attest_engine_minute_price(
        session,
        engine=ENGINE,
        rate_key=clear_rate_key(ENGINE),
        inr_per_min=Decimal(inr),
        effective_from=at,
        source_note=_NOTE,
        actor_id=await _operator(),
    )


async def test_a_lookup_at_a_naive_instant_is_refused() -> None:
    async with untenanted_session() as session:
        with pytest.raises(ValueError, match="timezone-aware"):
            await attested_minute_prices(session, engine=ENGINE, at=datetime(2026, 12, 1))


@pytest.mark.parametrize(
    ("inr", "code"),
    [
        ("0", "engine_minute_price_not_positive"),
        ("-1.00", "engine_minute_price_not_positive"),
        ("0.00001", "attested_price_not_meterable"),
    ],
)
async def test_a_price_that_is_not_a_sellable_figure_is_refused(inr: str, code: str) -> None:
    async with untenanted_session() as session:
        with pytest.raises(ProblemError) as refused:
            await _attest(session, inr, datetime.now(UTC) - timedelta(hours=1))
    assert refused.value.code == code


async def test_a_second_price_at_the_same_instant_is_refused_not_overwritten() -> None:
    at = datetime(2999, 1, 1, tzinfo=UTC) + timedelta(microseconds=datetime.now(UTC).microsecond)
    with pytest.raises(ProblemError) as refused:
        async with untenanted_session() as session:
            await _attest(session, "2.00", at)
            await _attest(session, "3.00", at)
    assert refused.value.code == "engine_minute_price_duplicate_instant"
    async with untenanted_session() as session:
        left = await session.scalar(
            text("SELECT count(*) FROM platform_engine_minute_prices WHERE source_note = :n"),
            {"n": _NOTE},
        )
    assert left == 0
