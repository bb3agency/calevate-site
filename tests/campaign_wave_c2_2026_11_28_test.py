"""Wave C lane C2 (28 Nov 2026): holidays on campaigns, "Leave these people out", the cost
estimate before a campaign starts, copying a script from another job, and adding calls at
once from the Phone number screen.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from apps.api.campaigns import controls, estimate, workspace
from apps.api.campaigns import service as campaigns
from apps.api.campaigns.workspace_routes import router as workspace_router
from apps.api.core.errors import ProblemError, install_error_handlers
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.ingest.lead_policy import LeadCallPlan, business_holidays, save_plan
from apps.api.tenancy import call_lines
from apps.api.tenancy.call_lines_routes import router as call_lines_router
from calevate_shared.call_script import CallScript, ScriptStep
from calevate_shared.calling_window import IST
from calevate_shared.opening_notices import OpeningNotices
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.call_lines_test import _on_trial
from tests.campaign_controls_test import Account, _account, _campaign
from tests.campaign_controls_test import _client as campaigns_client
from tests.credit_lots_helpers import add_lot

pytestmark = [pytest.mark.rls]


def _app(*routers: object) -> AsyncClient:
    application = FastAPI()
    install_error_handlers(application)
    for router in routers:
        application.include_router(router)  # type: ignore[arg-type]
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://api")


async def _holidays(account: Account, days: tuple[date, ...]) -> None:
    async with tenant_session(account.tenant_id) as session:
        await save_plan(
            session, tenant_id=account.tenant_id, plan=LeadCallPlan(holidays=days), user_id=None
        )


async def _running(account: Account, campaign_id: uuid.UUID) -> None:
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET status = 'running', launched_at = now() WHERE id = :c"),
            {"c": campaign_id},
        )


# --- holidays (W6.3) -------------------------------------------------------------------


async def test_a_campaign_calls_nobody_on_the_business_holiday() -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=2)
    await _running(account, campaign_id)
    today = datetime.now(UTC).astimezone(IST)
    tomorrow = today.date() + timedelta(days=1)
    async with tenant_session(account.tenant_id) as session:
        assert await campaigns.campaign_dialable_now(
            session, campaign_id=campaign_id, now_ist=today.replace(hour=11)
        ) in (None, campaigns.CAMPAIGN_WINDOW_CLOSED_RULE)
    await _holidays(account, (today.date(), tomorrow))
    async with tenant_session(account.tenant_id) as session:
        assert await business_holidays(session) == (today.date(), tomorrow)
        assert await campaigns.holiday_today(session, today)
        assert (
            await campaigns.campaign_dialable_now(
                session, campaign_id=campaign_id, now_ist=today.replace(hour=11, minute=0)
            )
            == campaigns.CAMPAIGN_HOLIDAY_RULE
        )
        progress = await campaigns.campaign_progress(session, campaign_id)
    assert progress["holiday_today"] is True
    assert progress["holidays_ahead"] == [today.date(), tomorrow]


async def test_another_account_s_holidays_do_not_stop_this_one() -> None:
    mine, theirs = await _account(), await _account()
    today = datetime.now(UTC).astimezone(IST)
    await _holidays(theirs, (today.date(),))
    async with tenant_session(mine.tenant_id) as session:
        assert await business_holidays(session) == ()
        assert not await campaigns.holiday_today(session, today)


# --- leave these people out (W6.2) ------------------------------------------------------


async def test_left_out_people_stay_out_through_a_later_upload_and_switch_all_on() -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=3)
    async with tenant_session(account.tenant_id) as session:
        result = await controls.leave_out(
            session,
            tenant_id=account.tenant_id,
            campaign_id=campaign_id,
            phones=["98765 00000", "+91 99999 11111", "not a number"],
        )
        assert result == {"left_out": 2, "already": 0, "malformed": 1}
        again = await controls.leave_out(
            session, tenant_id=account.tenant_id, campaign_id=campaign_id, phones=["9876500000"]
        )
        assert again == {"left_out": 0, "already": 1, "malformed": 0}
        added = await campaigns.add_contacts(
            session,
            tenant_id=account.tenant_id,
            campaign_id=campaign_id,
            contacts=[{"phone": "9999911111", "name": "Existing customer"}],
        )
        assert added["added"] == 0 and added["duplicate"] == 1
        await controls.set_included(
            session, campaign_id=campaign_id, contact_ids=None, included=True
        )
        people, total = await controls.left_out_people(session, campaign_id=campaign_id)
        assert total == 2
        assert {p["phone_e164"]: p["on_list"] for p in people} == {
            "+919876500000": True,
            "+919999911111": False,
        }
        progress = await campaigns.campaign_progress(session, campaign_id)
        assert (progress["to_call"], progress["left_out"]) == (2, 2)
        put = await controls.put_back(
            session, campaign_id=campaign_id, contact_ids=[p["id"] for p in people]
        )
        assert put == 2
        progress = await campaigns.campaign_progress(session, campaign_id)
    # The one who was on the list is back; the number only ever left out is gone.
    assert (progress["to_call"], progress["left_out"], progress["total"]) == (3, 0, 3)


async def test_the_left_out_list_is_only_this_account_s() -> None:
    mine, theirs = await _account(), await _account()
    campaign_id = await _campaign(mine, contacts=1)
    async with tenant_session(mine.tenant_id) as session:
        await controls.leave_out(
            session, tenant_id=mine.tenant_id, campaign_id=campaign_id, phones=["9876500000"]
        )
    async with tenant_session(theirs.tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT count(*) FROM campaign_contacts WHERE left_out IS NOT NULL")
            )
        ).scalar_one()
        assert rows == 0
        with pytest.raises(ProblemError, match="not_found"):
            await controls.left_out_people(session, campaign_id=campaign_id)
    async with campaigns_client() as client:
        seen = await client.get(f"/v1/campaigns/{campaign_id}/left-out", headers=theirs.headers)
        assert seen.status_code == 404, seen.text
        listed = await client.get(f"/v1/campaigns/{campaign_id}/left-out", headers=mine.headers)
        assert listed.status_code == 200 and listed.json()["total"] == 1


async def test_leave_out_through_the_route_is_audited() -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=1)
    async with campaigns_client() as client:
        done = await client.post(
            f"/v1/campaigns/{campaign_id}/left-out",
            headers=account.headers,
            json={"phones": ["9876500000"]},
        )
    assert done.status_code == 200, done.text
    assert done.json() == {"left_out": 1, "already": 0, "malformed": 0}
    async with tenant_session(account.tenant_id) as session:
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE action = 'campaign.contacts_left_out' "
                    "AND object_id = :c"
                ),
                {"c": str(campaign_id)},
            )
        ).scalar_one()
    assert audited == 1


# --- cost estimate (W9.4) ----------------------------------------------------------------


def test_the_price_range_by_hand() -> None:
    # 100 people, 3 tries, half answer; answered calls bill 1.5 min at the median and 2.0 at
    # the 75th percentile; an unanswered dial bills nothing; ₹4.50 a minute.
    low, high = estimate.price_range(
        people=100,
        tries=3,
        answered_share=Decimal("0.5"),
        median_min=Decimal("1.5"),
        upper_min=Decimal("2.0"),
        unanswered_min=Decimal("0"),
        inr_per_min=Decimal("4.50"),
    )
    # low: 100 x 0.5 x 1.5 x 4.50 = 337.50; high: answered within 3 tries = 0.875,
    # 100 x 0.875 x 2.0 x 4.50 = 787.50.
    assert (low, high) == (Decimal("337.50"), Decimal("787.50"))


def test_unanswered_dials_that_bill_are_counted_on_every_try() -> None:
    low, high = estimate.price_range(
        people=10,
        tries=2,
        answered_share=Decimal("0.5"),
        median_min=Decimal("1"),
        upper_min=Decimal("1"),
        unanswered_min=Decimal("0.5"),
        inr_per_min=Decimal("6"),
    )
    # low per person: 0.5 x 1 + 0.5 x 0.5 = 0.75 -> 10 x 0.75 x 6 = 45.00. high: dials
    # 1 + 0.5 = 1.5, answered 0.75, unanswered 0.75: 0.75 x 1 + 0.75 x 0.5 = 1.125 -> 67.50.
    assert (low, high) == (Decimal("45.00"), Decimal("67.50"))


async def _calls(account: Account, campaign_id: uuid.UUID, durations: list[int | None]) -> None:
    async with tenant_session(account.tenant_id) as session:
        for n, seconds in enumerate(durations):
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "status, campaign_id, to_e164, duration_s, started_at, ended_at, "
                    "created_at, updated_at) VALUES (:id, :tid, :aid, :ref, 'outbound', :st, "
                    ":cid, :to, :d, now(), now(), now(), now())"
                ),
                {
                    "id": uuid7(),
                    "tid": account.tenant_id,
                    "aid": account.agent_id,
                    "ref": f"est-{uuid.uuid4()}",
                    "st": "no_answer" if seconds is None else "completed",
                    "cid": campaign_id,
                    "to": f"+9198700{n:05d}",
                    "d": seconds,
                },
            )


async def test_the_estimate_is_unknown_until_the_account_has_enough_calls() -> None:
    account = await _account()
    empty = await _campaign(account)
    listed = await _campaign(account, contacts=10)
    async with tenant_session(account.tenant_id) as session:
        assert (await estimate.estimate_campaign_cost(session, empty)).unknown == "no_people"
        found = await estimate.estimate_campaign_cost(session, listed)
    assert found.unknown == "too_few_calls" and found.low_inr is None


async def test_the_estimate_is_struck_from_the_account_s_own_calls_and_rate() -> None:
    account = await _account()
    listed = await _campaign(account, contacts=10)
    await add_lot(account.tenant_id, credits_inr="500.00", rates=(Decimal("4.50"), Decimal("6.00")))
    # 20 dials: 10 answered at 40-80 s (1.0 or 1.5 billed minutes), 10 not answered.
    await _calls(account, listed, [40] * 5 + [80] * 5 + [None] * 10)
    async with tenant_session(account.tenant_id) as session:
        found = await estimate.estimate_campaign_cost(session, listed)
    assert found.unknown is None, found
    assert found.inr_per_min == Decimal("4.50") and found.voice_tier == "clear"
    assert (found.dials_sampled, found.answered_sampled, found.people) == (20, 10, 10)
    rate = found.inr_per_min
    tries = found.tries
    expected_low = (Decimal(10) * Decimal("0.5") * Decimal("1.0") * rate).quantize(Decimal("0.01"))
    answered = 1 - Decimal("0.5") ** tries
    expected_high = (Decimal(10) * answered * Decimal("1.5") * rate).quantize(Decimal("0.01"))
    assert (found.low_inr, found.high_inr) == (expected_low, expected_high)
    async with campaigns_client() as client:
        shown = await client.get(f"/v1/campaigns/{listed}/cost-estimate", headers=account.headers)
    assert shown.status_code == 200, shown.text
    assert shown.json()["low_inr"] == format(expected_low, "f")


# --- copy a script (W6.4) --------------------------------------------------------------


def _script(opening: str) -> CallScript:
    return CallScript(
        opening_line=opening,
        steps=[ScriptStep(instruction="Ask about {{village}} and greet {{lead_name}}.")],
        opening_notices=OpeningNotices(ai="I am an AI", recording="this call is recorded"),
    )


async def test_a_copied_script_is_a_draft_to_review_with_its_notices_dropped() -> None:
    account = await _account()
    source = await _campaign(account)
    target = await _campaign(account)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET script = CAST(:s AS jsonb) WHERE id = :c"),
            {"s": _script("Hello from the source").model_dump_json(), "c": source},
        )
        sources = await workspace.copy_sources(session, target)
        assert any(s.id == source and s.kind == "campaign" for s in sources)
    async with _app(workspace_router) as client:
        copied = await client.post(
            f"/v1/campaigns/{target}/script/copy",
            headers=account.headers,
            json={"kind": "campaign", "id": str(source)},
        )
        assert copied.status_code == 200, copied.text
        body = copied.json()
        assert body["script"] is None
        proposal = body["proposal"]
        assert proposal["status"] == "ready"
        assert proposal["script"]["opening_line"] == "Hello from the source"
        assert proposal["script"]["opening_notices"] == OpeningNotices().model_dump(mode="json")
        assert proposal["disclosure"].startswith("Copied from ")
        refused = await client.post(
            f"/v1/campaigns/{target}/script/paste",
            headers=account.headers,
            json={"text": "{not json"},
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("/script_paste_unreadable")
    async with tenant_session(account.tenant_id) as session:
        assert await workspace.offered_copy(session, target, uuid.UUID(proposal["id"]))
        live = (
            await session.execute(text("SELECT script FROM campaigns WHERE id = :c"), {"c": target})
        ).scalar()
    assert live is None


def test_the_script_s_details_are_its_list_columns() -> None:
    assert workspace.script_details(_script("Hi {{lead_name}}")) == ["name", "village"]
    assert workspace.script_details(None) == []


# --- calls at once, self-serve (W6.6) ---------------------------------------------------


def test_the_pool_refuses_at_eighty_percent_of_the_ceiling() -> None:
    assert call_lines.pool_has_room(committed_elsewhere=12, wanted=3, ceiling=20)
    assert not call_lines.pool_has_room(committed_elsewhere=13, wanted=3, ceiling=20)


@pytest.fixture
def roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_lines, "account_ceiling", lambda settings=None: 100_000)


async def test_an_owner_adds_a_line_at_once_while_the_pool_has_room(roomy: None) -> None:
    account = await _account()
    async with _app(call_lines_router) as client:
        before = await client.get("/v1/call-lines", headers=account.headers)
        assert before.status_code == 200, before.text
        assert before.json()["self_serve_blocked"] is None
        assert before.json()["extra_line_inr_per_month"] is None
        raised = await client.post(
            "/v1/call-lines/self-serve", headers=account.headers, json={"wanted": 3}
        )
        assert raised.status_code == 200, raised.text
        assert raised.json()["outcome"] == "raised" and raised.json()["call_lines"] == 3
        above = await client.post(
            "/v1/call-lines/self-serve", headers=account.headers, json={"wanted": 6}
        )
    assert above.status_code == 200, above.text
    assert above.json()["outcome"] == "queued"
    assert above.json()["request"]["status"] == "open"
    assert above.json()["call_lines"] == 3


async def test_a_busy_pool_sends_the_raise_to_our_team(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_lines, "account_ceiling", lambda settings=None: 1)
    account = await _account()
    async with tenant_session(account.tenant_id) as session:
        done = await call_lines.raise_call_lines_self_serve(
            session,
            tenant_id=account.tenant_id,
            user_id=uuid.UUID(account.headers["Authorization"].rsplit(":", 1)[1]),
            wanted=3,
            committed=await call_lines.committed_call_lines(),
        )
        lines = await call_lines.read_call_lines(session, tenant_id=account.tenant_id)
    assert done.outcome == "queued" and done.reason == call_lines.SELF_SERVE_REFUSALS["pool_busy"]
    assert lines.lines == 2


async def test_a_trial_cannot_add_a_line(roomy: None) -> None:
    account = await _account(funded=False)
    await _on_trial(account.tenant_id)
    async with _app(call_lines_router) as client:
        refused = await client.post(
            "/v1/call-lines/self-serve", headers=account.headers, json={"wanted": 2}
        )
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"].endswith("/call_lines_self_serve_on_trial"), refused.text


async def test_the_price_of_a_further_line_is_the_console_s(
    roomy: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "extra_call_line_inr_per_month", Decimal("649.00"))
    account = await _account()
    async with _app(call_lines_router) as client:
        shown = await client.get("/v1/call-lines", headers=account.headers)
    assert shown.json()["extra_line_inr_per_month"] == "649.00"


async def test_committed_lines_count_every_client_with_an_agent_and_leak_no_rows() -> None:
    account = await _account()
    before = await call_lines.committed_call_lines()
    other = await _account()
    async with tenant_session(other.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('bolna', :ref, :tid, :aid, true, "
                "now(), now())"
            ),
            {"ref": f"bolna:{uuid.uuid4()}", "tid": other.tenant_id, "aid": other.agent_id},
        )
        await session.execute(
            text("UPDATE organizations SET status = 'active' WHERE id = :t"),
            {"t": other.tenant_id},
        )
    after = await call_lines.committed_call_lines()
    assert after == before + call_lines.PAID_CALL_LINES_DEFAULT
    async with tenant_session(account.tenant_id) as session:
        room = await call_lines.self_serve_room(
            session, tenant_id=account.tenant_id, wanted=3, committed=after
        )
        # The scan leaves no tenant behind: this session still sees itself only.
        seen = (await session.execute(text("SELECT count(*) FROM organizations"))).scalar_one()
    assert room.lines == 2 and seen == 1
