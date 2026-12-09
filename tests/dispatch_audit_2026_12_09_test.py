"""Outbound campaign audit, 9 Dec 2026: the slider counted per tick, and the progress read
counting people the campaign will never call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from apps.api.callbacks import service as callbacks
from apps.api.campaigns import controls, service
from apps.api.db.session import tenant_session
from apps.api.tenancy.models import CALL_LINES_MAX
from apps.workers import campaign_dispatch
from apps.workers.campaign_dispatch import dispatch_campaign_tick
from sqlalchemy import text
from tests.callback_on_call_test import _booked_call, _says
from tests.campaigns_test import _quiesce, _ready_campaign
from tests.pipeline_audit_test import _stub_storage as _stub_storage


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    """11:00 IST, as `campaigns_test` pins it: this file is not about the calling hours."""
    fixed = datetime(2026, 8, 11, 5, 30, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)


@pytest.fixture(autouse=True)
def _roomy_platform_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(campaign_dispatch, "_outbound_pool", lambda: 10_000)


async def _dialing(tenant_id: object, campaign_id: object) -> int:
    async with tenant_session(tenant_id) as session:  # type: ignore[arg-type]
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM campaign_contacts WHERE campaign_id = :c "
                        "AND status = 'dialing'"
                    ),
                    {"c": campaign_id},
                )
            ).scalar_one()
        )


async def test_a_second_tick_does_not_dial_past_the_slider_while_the_first_calls_are_on() -> None:
    """The campaign screen says "Calls at once: up to 2", and that held only within one
    tick. The next tick claimed two more while the first two were still on the line, so a
    campaign set to two rang four people at once, then six, up to the account's ceiling."""
    tenant_id, _, campaign_id = await _ready_campaign(
        phones=("9876590001", "9876590002", "9876590003", "9876590004", "9876590005"),
        concurrency=2,
    )
    async with tenant_session(tenant_id) as session:
        # The account's lines at their most, so only the slider can hold the second tick.
        await session.execute(
            text("UPDATE organizations SET call_lines = :n WHERE id = :t"),
            {"n": CALL_LINES_MAX, "t": tenant_id},
        )
        await service.launch_campaign(session, tenant_id=tenant_id, campaign_id=campaign_id)

    await _quiesce(campaign_id)
    await dispatch_campaign_tick({})
    assert await _dialing(tenant_id, campaign_id) == 2

    await dispatch_campaign_tick({})
    assert await _dialing(tenant_id, campaign_id) == 2, "the slider is calls at once"


async def test_progress_does_not_count_people_switched_off_or_left_out() -> None:
    """The campaign screen read "4 of 5 people called · 1 not called yet" and "It calls the
    5 people on the list" for a list where the owner had switched one person off and left
    another out: neither is ever dialled, so neither is on the list it calls."""
    tenant_id, _, campaign_id = await _ready_campaign(
        phones=("9876591001", "9876591002", "9876591003"), concurrency=3
    )
    async with tenant_session(tenant_id) as session:
        off = (
            await session.execute(
                text(
                    "SELECT id FROM campaign_contacts WHERE campaign_id = :c "
                    "AND phone_e164 = '+919876591003'"
                ),
                {"c": campaign_id},
            )
        ).scalar_one()
        await controls.set_included(
            session, campaign_id=campaign_id, contact_ids=[off], included=False
        )
        await controls.leave_out(
            session, tenant_id=tenant_id, campaign_id=campaign_id, phones=["9876591009"]
        )
        progress = await service.campaign_progress(session, campaign_id)

    assert progress["total"] == 2
    assert progress["contacts"].get("pending") == 2


async def test_a_call_back_the_gate_refused_at_its_time_takes_the_promise_off_the_call() -> None:
    """The gate refused a call-back at its time (the number may not be called any more) and
    settled it `refused`, but the call it was booked on still said "Call back booked for
    ..." and stayed `call_back_booked`: nobody is owed that call now, as after a cancel."""
    tenant_id, _, call_id, callback_id = await _booked_call("cb_refused_at_time")
    async with tenant_session(tenant_id) as session:
        await callbacks.settle(
            session,
            callback_id,
            status="refused",
            rule="dnc_blocked",
            reason="This number is on the do-not-call list.",
        )
    assert await _says(tenant_id, call_id) == ("answered", None, "nobody")
