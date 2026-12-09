"""A campaign calls inside the business's hours and days unless it sets its own, and the
business sets its own call-back grace and default day (Leads & hours).

1. **The clock.** Days in the resolved window close a campaign, move a first dial and skip a
   spread retry; a window with days only keeps the platform's hours.
2. **One resolver.** `business_window.effective_hours_sql` gives the campaign's own hours and
   days, else its business's, else nothing; the dispatcher's per-dial re-check reads it.
3. **Call-backs.** `expire_stale` keeps trying for the business's grace; the after-call
   default lands on its call-back day, inside its hours, past its days off.
4. **The settings.** `/v1/lead-calling` stores the two call-back settings, and a save of the
   hours alone (the screen's older body, or Pip's) keeps them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta

import pytest
from apps.api.callbacks import service as callbacks
from apps.api.campaigns import controls
from apps.api.campaigns import service as campaigns
from apps.api.campaigns.business_window import effective_hours_sql, validated_days
from apps.api.campaigns.call_timing import spread_retry_at
from apps.api.campaigns.scheduling import first_dial_not_before
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.ingest import lead_policy
from apps.api.ingest.lead_policy import CallbackPolicy, LeadCallPlan
from apps.api.ingest.policy_routes import router as lead_calling_router
from apps.workers.after_call_callbacks import default_bounds, default_slot
from calevate_shared.calling_window import IST
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.callback_campaign_hold_test import _book, _campaign, _row
from tests.callback_dispatch_test import _dialable_tenant
from tests.llm_model_selection_test import _tenant

WEEKDAYS_ONLY = ["mon", "tue", "wed", "thu", "fri"]


def _ist(day: int, hour: int, minute: int = 0) -> datetime:
    """An IST moment in November 2026 (2 Nov is a Monday, 7 Nov a Saturday)."""
    return datetime(2026, 11, day, hour, minute, tzinfo=IST)


# --- 1. the clock -----------------------------------------------------------------------


def test_a_day_off_closes_the_window_and_days_alone_keep_the_platform_hours() -> None:
    window = {"start": "10:00", "end": "18:00", "days": WEEKDAYS_ONLY}
    assert campaigns.campaign_window_open(window, _ist(6, 11))
    assert not campaigns.campaign_window_open(window, _ist(7, 11))
    days_only = {"days": WEEKDAYS_ONLY}
    assert campaigns.campaign_window_open(days_only, _ist(6, 20))
    assert not campaigns.campaign_window_open(days_only, _ist(8, 11))


def test_a_first_dial_on_a_day_off_moves_to_the_next_calling_day() -> None:
    window = {"start": "10:00", "end": "18:00", "days": WEEKDAYS_ONLY}
    friday_evening = _ist(6, 19).astimezone(UTC)
    assert first_dial_not_before(friday_evening, window).astimezone(IST) == _ist(9, 10)
    saturday_noon = _ist(7, 12).astimezone(UTC)
    assert first_dial_not_before(saturday_noon, window).astimezone(IST) == _ist(9, 10)
    tuesday_noon = _ist(3, 12).astimezone(UTC)
    assert first_dial_not_before(tuesday_noon, window) == tuesday_noon


def test_a_first_dial_on_a_business_holiday_moves_to_the_next_calling_day() -> None:
    window = {"start": "10:00", "end": "18:00", "days": WEEKDAYS_ONLY}
    tuesday_noon = _ist(3, 12).astimezone(UTC)
    holidays = {_ist(3, 0).date(), _ist(4, 0).date()}
    assert first_dial_not_before(tuesday_noon, window, holidays).astimezone(IST) == _ist(5, 10)
    # A holiday on Friday pushes past the weekend the window does not call on.
    friday_noon = _ist(6, 12).astimezone(UTC)
    assert first_dial_not_before(friday_noon, window, {_ist(6, 0).date()}).astimezone(IST) == _ist(
        9, 10
    )


@pytest.mark.anyio
async def test_scheduling_a_start_on_a_holiday_answers_the_next_calling_day() -> None:
    """The schedule endpoint's `first_dial_not_before` is the promise the screen shows; the
    dispatcher dials nobody on a business holiday, so the promise must skip it too."""
    from apps.api.campaigns.scheduling import schedule_campaign

    tenant_id, agent_id = await _dialable_tenant()
    campaign_id = await _campaign(tenant_id, agent_id, status="draft")
    start = (
        (datetime.now(UTC) + timedelta(days=3))
        .astimezone(IST)
        .replace(hour=12, minute=0, second=0, microsecond=0)
    )
    async with tenant_session(tenant_id) as session:
        await lead_policy.save_plan(
            session,
            tenant_id=tenant_id,
            plan=LeadCallPlan(holidays=(start.date(),)),
            user_id=None,
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET launched_at = NULL WHERE id = :c"), {"c": campaign_id}
        )
        recorded = await schedule_campaign(
            session, tenant_id=tenant_id, campaign_id=campaign_id, start_at=start
        )
    first = recorded.first_dial_not_before.astimezone(IST)
    assert first.date() == start.date() + timedelta(days=1)
    assert first.time() == time(9, 0)


def test_a_spread_retry_skips_the_days_the_campaign_does_not_call() -> None:
    window = {"start": "09:00", "end": "21:00", "days": WEEKDAYS_ONLY}
    retry = spread_retry_at(
        failed_at=_ist(6, 10).astimezone(UTC),
        earliest=_ist(7, 10).astimezone(UTC),
        calling_hours=window,
    )
    # Saturday and Sunday are skipped; Monday's first block is the one Friday's try failed
    # in, so the retry takes Monday's next.
    assert retry.astimezone(IST) == _ist(9, 12)


def test_calling_days_are_stored_in_week_order_and_never_empty() -> None:
    assert validated_days(["fri", "mon"]) == ["mon", "fri"]
    with pytest.raises(ProblemError) as refused:
        validated_days([])
    assert refused.value.code == "campaign_days_invalid"


# --- 2. one resolver ----------------------------------------------------------------------


async def _resolved(tenant_id: uuid.UUID, campaign_id: uuid.UUID) -> object:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(f"SELECT {effective_hours_sql('c')} FROM campaigns c WHERE c.id = :c"),
                {"c": campaign_id},
            )
        ).scalar()


async def _save_hours(tenant_id: uuid.UUID, days: list[str]) -> None:
    async with tenant_session(tenant_id) as session:
        await lead_policy.save_plan(
            session,
            tenant_id=tenant_id,
            plan=LeadCallPlan(hours_start=time(10), hours_end=time(18), days=tuple(days)),
            user_id=None,
        )


@pytest.mark.anyio
async def test_a_campaign_follows_its_business_unless_it_sets_its_own() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    other, _ = await _dialable_tenant()
    campaign_id = await _campaign(tenant_id, agent_id, status="running")
    assert await _resolved(tenant_id, campaign_id) is None

    await _save_hours(other, ["mon"])
    assert await _resolved(tenant_id, campaign_id) is None

    await _save_hours(tenant_id, WEEKDAYS_ONLY)
    assert await _resolved(tenant_id, campaign_id) == {
        "start": "10:00",
        "end": "18:00",
        "days": WEEKDAYS_ONLY,
    }

    async with tenant_session(tenant_id) as session:
        await controls.update_draft(
            session,
            campaign_id=campaign_id,
            changes={"calling_hours": {"start": "09:00", "end": "12:00"}, "calling_days": ["sat"]},
        )
    assert await _resolved(tenant_id, campaign_id) == {
        "start": "09:00",
        "end": "12:00",
        "days": ["sat"],
    }


@pytest.mark.anyio
async def test_the_per_dial_check_stops_a_campaign_on_its_business_day_off() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    campaign_id = await _campaign(tenant_id, agent_id, status="running")
    await _save_hours(tenant_id, WEEKDAYS_ONLY)
    async with tenant_session(tenant_id) as session:
        saturday = await campaigns.campaign_dialable_now(
            session, campaign_id=campaign_id, now_ist=_ist(7, 11)
        )
        friday = await campaigns.campaign_dialable_now(
            session, campaign_id=campaign_id, now_ist=_ist(6, 11)
        )
    assert saturday == campaigns.CAMPAIGN_WINDOW_CLOSED_RULE
    assert friday is None


@pytest.mark.anyio
async def test_the_campaign_screen_names_its_own_days_and_the_businesss() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    campaign_id = await _campaign(tenant_id, agent_id, status="draft")
    await _save_hours(tenant_id, WEEKDAYS_ONLY)
    async with tenant_session(tenant_id) as session:
        progress = await campaigns.campaign_progress(session, campaign_id)
    assert progress["calling_days"] is None
    assert progress["business_hours"] == {"start": "10:00", "end": "18:00", "days": WEEKDAYS_ONLY}


# --- 3. call-backs ----------------------------------------------------------------------


async def _save_callbacks(tenant_id: uuid.UUID, policy: CallbackPolicy) -> None:
    async with tenant_session(tenant_id) as session:
        await lead_policy.save_callback_policy(
            session, tenant_id=tenant_id, policy=policy, user_id=None
        )


@pytest.mark.anyio
async def test_a_call_back_is_tried_for_its_businesss_own_grace() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    three_hours_ago = datetime.now(UTC) - timedelta(hours=3)
    kept = await _book(tenant_id, agent_id, campaign_id=None, requested_at=three_hours_ago)
    await _save_callbacks(tenant_id, CallbackPolicy(grace_minutes=240, default_days=1))
    async with tenant_session(tenant_id) as session:
        assert await callbacks.expire_stale(session) == 0
    assert (await _row(tenant_id, kept))["status"] == "scheduled"

    await _save_callbacks(tenant_id, CallbackPolicy(grace_minutes=120, default_days=1))
    async with tenant_session(tenant_id) as session:
        assert await callbacks.expire_stale(session) == 1
    assert (await _row(tenant_id, kept))["status"] == "missed"


def test_the_default_call_back_keeps_to_the_businesss_day_hours_and_days_off() -> None:
    plan = LeadCallPlan(hours_start=time(10), hours_end=time(18), days=tuple(WEEKDAYS_ONLY))
    policy = CallbackPolicy(grace_minutes=60, default_days=2)
    assert default_bounds(plan, policy) == (time(11), time(17))
    now = _ist(4, 20).astimezone(UTC)
    # Wednesday 19:30 + 2 days is Friday, at the latest its hours allow.
    assert default_slot(_ist(4, 19, 30), now=now, plan=plan, policy=policy).astimezone(IST) == _ist(
        6, 17
    )
    # Thursday + 2 days is Saturday, a day off: Monday, at the hour they answered.
    assert default_slot(_ist(5, 14, 20), now=now, plan=plan, policy=policy).astimezone(IST) == _ist(
        9, 14, 20
    )


# --- 4. the settings ----------------------------------------------------------------------


def _lead_calling_app() -> FastAPI:
    from apps.api.core.errors import install_error_handlers

    application = FastAPI()
    install_error_handlers(application)
    application.include_router(lead_calling_router)
    return application


@pytest.mark.anyio
async def test_the_call_back_settings_are_saved_and_an_hours_save_keeps_them() -> None:
    _tenant_id, _agent_id, bearer = await _tenant()
    headers = {"Authorization": f"Bearer {bearer}"}
    async with AsyncClient(
        transport=ASGITransport(app=_lead_calling_app()), base_url="http://api"
    ) as client:
        current = (await client.get("/v1/lead-calling", headers=headers)).json()
        assert (current["callback_grace_minutes"], current["callback_default_days"]) == (120, 1)
        hours = {key: current[key] for key in ("hours_start", "hours_end", "days", "holidays")}
        saved = await client.put(
            "/v1/lead-calling",
            headers=headers,
            json={**hours, "callback_grace_minutes": 180, "callback_default_days": 3},
        )
        assert saved.status_code == 200, saved.text
        assert (saved.json()["callback_grace_minutes"], saved.json()["callback_default_days"]) == (
            180,
            3,
        )
        again = await client.put(
            "/v1/lead-calling", headers=headers, json={**hours, "hours_start": "10:00"}
        )
        assert (again.json()["callback_grace_minutes"], again.json()["callback_default_days"]) == (
            180,
            3,
        )
        refused = await client.put(
            "/v1/lead-calling", headers=headers, json={**hours, "callback_grace_minutes": 600}
        )
    assert refused.status_code == 422
