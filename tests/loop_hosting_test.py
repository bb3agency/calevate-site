"""What hosting our call loop costs: added to the calls that ran on Pipecat Cloud and to no other,
and the two places side by side (D-1140)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing.cost_attestations import attest_cost
from apps.api.billing.engine_minutes import EngineMinutePrice
from apps.api.billing.loop_hosting import LoopHosting, loop_hosting
from apps.api.db.session import untenanted_session
from apps.api.engine.pipecat import _cloud_seconds
from apps.api.engine.voice_parts import CallPart
from apps.api.engine.voice_records import CallFacts, CallRow
from apps.api.ops.engine_minute_routes import _row
from apps.workers import pipeline
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests import own_key_engine_money_test as money
from tests.call_fixtures import operator as make_operator
from tests.call_fixtures import usage_rows
from tests.cost_floor_test import _inputs
from tests.model_pricing_test import _purge_table
from tests.own_loop_fakes import FakeCarrier, configured
from whyb_shared.config import Settings

_NOTE = "loop-hosting-test fixture"
#: ₹95 to the dollar, as production converted on 19 Dec 2026.
AT_95: dict[str, Any] = {"usd_inr_rate": Decimal(95), "usd_inr_rate_override": True}
SESSION, WARM, SERVER = (
    "pipecat_cloud_session_usd_min",
    "pipecat_cloud_warm_usd_min",
    "own_server_month",
)


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    async def purge() -> None:
        owner = create_async_engine(str(Settings().alembic_database_url))
        try:
            async with owner.begin() as conn:
                await _purge_table(conn, "platform_cost_attestations", "source_note", [_NOTE])
                await _purge_table(
                    conn, "platform_engine_minute_prices", "source_note", [money._NOTE]
                )
        finally:
            await owner.dispose()

    await purge()
    yield
    await purge()


async def _cost(subject: str, value: str) -> None:
    actor = await make_operator()
    async with untenanted_session() as session:
        await attest_cost(
            session,
            subject=subject,
            value=Decimal(value),
            # The newest figure is the one in force, whatever another test left.
            effective_from=datetime.now(UTC),
            source_note=_NOTE,
            actor_id=actor,
        )


async def _metered(hosted_s: int) -> tuple[Decimal | None, dict[str, Any]]:
    """(what a one-minute Clear call cost us beside its model, the row's meta)."""
    tenant_id, call_id, ref = await money._call_on("pipecat", "studio")
    snapshot = money._snapshot("pipecat", ref, call_id, 60)
    await pipeline._meter(tenant_id, call_id, snapshot.model_copy(update={"hosted_s": hosted_s}))
    qty, unit, meta = (await usage_rows(tenant_id, call_id))["platform_min"]
    return (None if unit is None else (qty * unit).quantize(Decimal("0.0001"))), meta


async def test_hosting_is_paid_for_only_by_the_calls_that_ran_there() -> None:
    await money._attest("pipecat", "studio", "2.20")
    with configured(FakeCarrier(), **AT_95):
        # On our own server the minute is the whole of it, whatever Pipecat Cloud charges.
        assert (await _metered(0))[0] == Decimal("2.2000")
        # With no price for it the call is unpriced and says which figure is missing: never free.
        cost, meta = await _metered(45)
        assert cost is None and meta["engine_rate_key"] == SESSION
        await _cost(SESSION, "0.01")
        cost, meta = await _metered(45)
    # 45 seconds of it at 95 paise a minute: by the second, not in the phone line's steps.
    assert cost == Decimal("2.9125")
    assert Decimal(meta["hosted_minutes"]) == Decimal("0.75")
    assert Decimal(meta["hosted_inr_per_min"]) == Decimal("0.95")


async def test_a_minute_recorded_with_hosting_in_it_is_not_charged_hosting_twice() -> None:
    """Production's rows of 19 Dec 2026 hold Pipecat Cloud's cent already."""
    actor = await make_operator()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_engine_minute_prices (engine, rate_key, effective_from, "
                "inr_per_min, attested_by, source_note) VALUES ('pipecat', 'studio', :at, 3.15, "
                ":by, :note)"
            ),
            {"at": datetime.now(UTC) - timedelta(hours=1), "by": actor, "note": money._NOTE},
        )
    await _cost(SESSION, "0.01")
    cost, meta = await _metered(60)
    assert cost == Decimal("3.1500") and "hosted_minutes" not in meta
    async with untenanted_session() as session:
        held = await loop_hosting(session, at=datetime.now(UTC))
    assert held.prices_with_hosting == ("studio",)


def _a_call(**over: Any) -> CallRow:
    began = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    held = dict.fromkeys(CallRow.__dataclass_fields__)
    return CallRow(
        **{
            **held,
            "status": "completed",
            "answered_at": began,
            "opened_at": began,
            "ended_at": began + timedelta(seconds=100),
            **over,
        }
    )


def test_only_the_parts_of_a_call_that_ran_there_count() -> None:
    own, cloud = CallFacts(), CallFacts(on_cloud=True)
    assert _cloud_seconds(_a_call(), own, None) == 0
    assert _cloud_seconds(_a_call(), cloud, None) == 100
    # Our own server lost the caller at 40 seconds and Pipecat Cloud had them from 45.
    moved = CallFacts(on_cloud=True, began_ms=45_000, parts=[CallPart(began_ms=0, seconds=40)])
    assert _cloud_seconds(_a_call(), moved, None) == 55
    back = CallFacts(began_ms=45_000, parts=[CallPart(began_ms=0, seconds=40, on_cloud=True)])
    assert _cloud_seconds(_a_call(), back, None) == 40
    # Still on, or never picked up: nothing to pay for yet.
    assert _cloud_seconds(_a_call(ended_at=None), cloud, None) == 0
    assert _cloud_seconds(_a_call(answered_at=None), cloud, None) == 0


def test_the_two_places_compare_as_the_evidence_of_19_december_does() -> None:
    """docs/evidence/cost-per-minute-2026-12-19.md, section 4, at its own figures."""
    held = LoopHosting(
        minutes=Decimal(0),
        server_inr_month=Decimal("1414.82"),
        cloud_inr_per_min=Decimal("0.92"),
        cloud_ready_inr_month=Decimal(1992),
        prices_with_hosting=(),
    )
    for minutes, server, cloud in ((1000, "1.41", "2.91"), (10000, "0.14", "1.12")):
        row = held.at(Decimal(minutes))
        assert row.server_inr_per_min is not None and row.cloud_inr_per_min is not None
        assert row.server_inr_per_min.quantize(Decimal("0.01")) == Decimal(server)
        assert row.cloud_inr_per_min.quantize(Decimal("0.01")) == Decimal(cloud)
    assert held.breakeven_minutes == Decimal(0), "cheaper than one copy kept ready from the start"
    empty = held.at(Decimal(0))
    assert empty.server_inr_per_min is None and empty.cloud_inr_per_min is None


def test_a_missing_figure_leaves_out_what_rests_on_it_and_a_cheap_server_always_wins() -> None:
    none = LoopHosting(Decimal(10), None, None, None, ())
    row = none.at(Decimal(10))
    assert none.breakeven_minutes is row.server_inr_per_min is row.cloud_inr_per_min is None
    cheap = LoopHosting(Decimal(10), Decimal(1297), Decimal("0.92"), Decimal(1992), ())
    assert cheap.breakeven_minutes == Decimal(0)
    # A dearer one wins only once enough minutes are paid for by the minute.
    dear = LoopHosting(Decimal(10), Decimal(2831), Decimal("0.92"), Decimal(1992), ())
    assert dear.breakeven_minutes == Decimal(912)


async def test_hosting_is_read_from_the_recorded_figures() -> None:
    for subject, value in ((SERVER, "2831"), (SESSION, "0.01"), (WARM, "0.0005")):
        await _cost(subject, value)
    with configured(FakeCarrier(), **AT_95):
        async with untenanted_session() as session:
            held = await loop_hosting(session, at=datetime.now(UTC))
    assert held.server_inr_month == Decimal(2831)
    assert held.cloud_inr_per_min == Decimal("0.95")
    assert held.cloud_ready_inr_month == Decimal(2052)


def test_the_price_screen_leaves_hosting_out_of_our_loops_minute_and_says_which_hold_it() -> None:
    def row(engine: str, *, includes: bool) -> Any:
        at = datetime.now(UTC)
        price = EngineMinutePrice(
            engine, "studio", Decimal("3.15"), at, at, "x", "x", includes_hosting=includes
        )
        return _row(engine, "studio", price, _inputs())

    old, new = row("pipecat", includes=True), row("pipecat", includes=False)
    assert old.includes_hosting and not new.includes_hosting and new.hosting_apart
    assert not any("Pipecat" in part.label for part in new.published_parts)
    assert not row("bolna", includes=True).includes_hosting
