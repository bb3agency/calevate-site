"""D-944: weekly reply speed, rupees per result and the owner's daily summary.

Fixture instants are IST wall clock stored as the UTC instant, so a test that bucketed by
the UTC date would put a late-Sunday call in the wrong week.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from apps.api.analytics import proof
from apps.api.crm import lead_definition
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, tenant_session
from apps.api.main import app
from apps.api.notifications import daily_summary
from apps.api.notifications.daily_summary import DailySummary, HotLead
from apps.workers import owner_digest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.api_security_test import _make_tenant

_IST = timedelta(hours=5, minutes=30)


def _ist(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC) - _IST


def _today_ist() -> date:
    return (datetime.now(UTC) + _IST).date()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _speed(
    at: datetime,
    *,
    language: str = "te-IN",
    status: str = "completed",
    duration_s: int | None = 60,
    median: float | None = 1000.0,
    p90: float | None = 1500.0,
) -> proof.SpeedCall:
    return proof.SpeedCall(
        started_at=at,
        language=language,
        status=status,
        duration_s=duration_s,
        answer_median=median,
        answer_p90=p90,
    )


# --- the roll-up, pure ------------------------------------------------------------------


def test_weeks_are_ist_monday_to_sunday() -> None:
    monday = date(2026, 10, 26)
    late_sunday = _ist(monday - timedelta(days=1), 23, 50)  # 18:20 UTC Sunday
    early_monday = _ist(monday, 0, 10)  # 18:40 UTC Sunday: the UTC date says Sunday
    weeks = proof.week_starts(date(2026, 10, 30), 2)
    assert weeks == [date(2026, 10, 19), date(2026, 10, 26)]
    rows = proof.rollup([_speed(late_sunday), _speed(early_monday)], weeks)
    totals = {r.week_start: r for r in rows if r.language == proof.ALL_LANGUAGES}
    assert totals[date(2026, 10, 19)].calls == 1
    assert totals[date(2026, 10, 26)].calls == 1


def test_typical_is_the_median_of_call_medians_and_slow_needs_ten_calls() -> None:
    at = _ist(date(2026, 10, 27), 11)
    nine = [_speed(at, median=float(m), p90=float(m) * 2) for m in range(100, 1000, 100)]
    week = [date(2026, 10, 26)]
    row = proof.rollup(nine, week)[0]
    assert row.calls_measured == 9
    assert row.reply_typical_ms == 500.0
    assert row.reply_slow_ms is None
    ten = [*nine, _speed(at, median=1000.0, p90=2000.0)]
    row = proof.rollup(ten, week)[0]
    # p90 of 200..2000 step 200, linear interpolation: 1820.
    assert row.reply_slow_ms == pytest.approx(1820.0)


def test_an_unmeasured_call_is_not_a_zero_and_answered_share_uses_every_call() -> None:
    at = _ist(date(2026, 10, 27), 11)
    calls = [
        _speed(at, median=None, p90=None, duration_s=30),
        _speed(at, median=2000.0, p90=3000.0, duration_s=90),
        _speed(at, status="no_answer", duration_s=0, median=None, p90=None),
        _speed(at, status="busy", duration_s=None, median=None, p90=None, language="hi-IN"),
    ]
    rows = proof.rollup(calls, [date(2026, 10, 26)])
    total = rows[0]
    assert total.language == proof.ALL_LANGUAGES
    assert (total.calls, total.answered, total.calls_measured) == (4, 2, 1)
    assert total.answered_share == 0.5
    assert total.average_call_s == 60.0
    assert total.reply_typical_ms == 2000.0
    by_language = {r.language: r for r in rows[1:]}
    assert by_language["te-IN"].calls == 3
    assert by_language["hi-IN"].answered == 0


def test_an_empty_week_is_zero_filled_with_null_rates() -> None:
    row = proof.rollup([], [date(2026, 10, 26)])
    assert len(row) == 1
    assert row[0].calls == 0 and row[0].answered_share is None and row[0].reply_typical_ms is None


def test_language_keys_are_bcp47_or_unknown() -> None:
    assert proof.language_key("te-IN") == "te-IN"
    assert proof.language_key(None) == proof.UNKNOWN_LANGUAGE
    assert proof.language_key("xx-ZZ") == proof.UNKNOWN_LANGUAGE


# --- money, pure ------------------------------------------------------------------------


def test_rupees_per_result_are_decimal_paise_and_null_with_nothing_to_divide() -> None:
    value = proof.per_unit(Decimal("100.00"), 3)
    assert isinstance(value, Decimal)
    assert value == Decimal("33.33")
    assert proof.per_unit(Decimal("100.00"), 0) is None


_INSTALLED = {
    "key": "app_installed",
    "label": "App installed successfully",
    "meaning": "x",
    "lead_status": "hot",
}
_ASKED = {
    "key": "asked_price",
    "label": "Asked the price",
    "meaning": "x",
    "lead_status": "interested",
}


def test_a_goal_is_an_outcome_the_agents_own_list_makes_hot() -> None:
    # The starting set names no trade, so nothing in it is anybody's goal.
    assert not proof.reaches_goal(None, "wants_to_buy")
    assert proof.reaches_goal([_INSTALLED, _ASKED], "app_installed")
    assert not proof.reaches_goal([_INSTALLED, _ASKED], "asked_price")
    assert not proof.reaches_goal([_INSTALLED], None)


def test_goal_labels_are_the_owners_hot_outcome_names_each_once() -> None:
    assert proof.goal_labels([None, [_ASKED]]) == []
    shouted = {**_INSTALLED, "key": "installed_2", "label": "APP  installed successfully"}
    visit = {**_INSTALLED, "key": "visit", "label": "Visit booked"}
    assert proof.goal_labels([[_INSTALLED, _ASKED], [shouted, visit]]) == [
        "App installed successfully",
        "Visit booked",
    ]


# --- the summary's content, pure ---------------------------------------------------------


def _summary(**overrides: Any) -> DailySummary:
    base: dict[str, Any] = {
        "day": date(2026, 10, 30),
        "business_name": "Ravi Dental",
        "slug": "ravi-dental",
        "answered": 12,
        "missed": 2,
        "leads": 4,
        "hot_leads": 2,
        "top_hot": (
            HotLead(name="Sita Rao", phone_masked="[phone ••21]"),
            HotLead(name=None, phone_masked="[phone ••09]"),
        ),
        "spent_inr": Decimal("123.40"),
        "per_lead_inr": Decimal("30.85"),
        "follow_ups_waiting": 3,
    }
    return DailySummary(**(base | overrides))


def test_the_email_names_hot_leads_with_masked_numbers_and_one_button() -> None:
    email = owner_digest.compose_email(_summary())
    assert "Sita Rao ([phone ••21])" in email.text
    assert "Name not captured ([phone ••09])" in email.text
    assert "https://app." in email.text and "/c/ravi-dental" in email.text
    assert email.html is not None and email.html.count("Open your dashboard") >= 1
    assert "₹123.4" in email.text


def test_the_whatsapp_template_carries_counts_and_rupees_only() -> None:
    variables = daily_summary.whatsapp_variables(_summary())
    assert variables == ("Ravi Dental", "12", "2", "4", "2", "₹123.4", "3")
    joined = " ".join(variables)
    assert "Sita" not in joined and "phone" not in joined


def test_a_hot_lead_number_is_masked_by_the_redactor() -> None:
    from apps.workers.redaction import redact

    assert redact("+919876543221").text == "[phone ••21]"


# --- against the database ----------------------------------------------------------------


async def _agent(session: AsyncSession) -> uuid.UUID:
    return uuid.UUID(str((await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar()))


async def _call(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    at: datetime,
    status: str = "completed",
    duration_s: int | None = 60,
    language: str | None = "te-IN",
    quality: dict[str, float] | None = None,
    outcome: str | None = None,
    direction: str = "inbound",
    trial: bool = False,
    not_placed: str | None = None,
    connected: bool = True,
) -> None:
    await session.execute(
        text(
            "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
            "started_at, duration_s, summary_language, engine_quality, business_outcome, "
            "business_outcome_label, trial_call, not_placed_reason, created_at, updated_at) "
            "VALUES (:id, :tid, "
            ":aid, :ecid, :dir, :status, CASE WHEN :connected THEN CAST(:at AS timestamptz) END, "
            ":dur, :lang, CAST(:q AS jsonb), :outcome, "
            ":outcome, :trial, :not_placed, :at, now())"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "aid": agent_id,
            "ecid": f"pr-{uuid.uuid4().hex}",
            "dir": direction,
            "status": status,
            "at": at,
            "dur": duration_s,
            "lang": language,
            "q": json.dumps(quality) if quality is not None else None,
            "outcome": outcome,
            "trial": trial,
            "not_placed": not_placed,
            "connected": connected,
        },
    )


async def _lead(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    at: datetime,
    status: str = "new",
    name: str | None = None,
    phone: str = "+919876543210",
) -> None:
    await session.execute(
        text(
            "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
            "status_set_at, created_at, updated_at) VALUES (:id, :tid, :aid, :phone, :name, "
            "'inbound_call', :status, :at, :at, now())"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "aid": agent_id,
            "phone": phone,
            "name": name,
            "status": status,
            "at": at,
        },
    )


async def _debit(session: AsyncSession, tenant_id: uuid.UUID, amount: str, at: datetime) -> None:
    await session.execute(
        text(
            "INSERT INTO credit_ledger (id, tenant_id, delta, reason, ref, balance_after, "
            "occurred_at, created_at) VALUES (gen_random_uuid(), :t, :d, 'usage', NULL, 0, "
            ":at, now())"
        ),
        {"t": tenant_id, "d": -Decimal(amount), "at": at},
    )


async def test_the_client_sees_its_own_weekly_reply_speed_without_test_calls() -> None:
    tenant_id, _slug, token = await _make_tenant()
    today = _today_ist()
    at = _ist(today, 0, 5)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        q = {"answer_ms_median": 1200.0, "answer_ms_p90": 1800.0}
        await _call(session, tenant_id, agent_id, at=at, quality=q)
        await _call(session, tenant_id, agent_id, at=at, language="hi-IN", quality=q)
        await _call(session, tenant_id, agent_id, at=at, quality=q, trial=True)
        # Our account was refused: nobody was rung, so nobody failed to answer.
        await _call(
            session,
            tenant_id,
            agent_id,
            at=at,
            status="failed",
            duration_s=None,
            direction="outbound",
            not_placed="refused",
        )
    async with _client() as client:
        response = await client.get(
            "/v1/analytics/reply-speed?weeks=2", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    body = response.json()
    current = [w for w in body["weeks"] if w["week_start"] == proof.week_start(today).isoformat()]
    total = next(w for w in current if w["language"] == "all")
    assert total["calls"] == 2
    assert total["answered_share"] == 1.0
    assert total["reply_typical_ms"] == 1200.0
    assert {w["language"] for w in current} == {"all", "te-IN", "hi-IN"}
    assert body["current_week_partial"] is (today.weekday() != 6)


async def test_cost_per_result_divides_wallet_spend_by_each_result() -> None:
    tenant_id, _slug, token = await _make_tenant()
    yesterday = _today_ist() - timedelta(days=1)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        await session.execute(
            text("UPDATE agents SET business_outcomes = CAST(:o AS jsonb) WHERE id = :a"),
            {"o": json.dumps([_INSTALLED, _ASKED]), "a": agent_id},
        )
        await _call(session, tenant_id, agent_id, at=_ist(yesterday, 10), outcome="app_installed")
        await _call(session, tenant_id, agent_id, at=_ist(yesterday, 11), outcome="asked_price")
        await _call(
            session, tenant_id, agent_id, at=_ist(yesterday, 12), status="no_answer", duration_s=0
        )
        # The owner ringing their own agent is neither an answered call nor a goal reached.
        await _call(
            session,
            tenant_id,
            agent_id,
            at=_ist(yesterday, 13),
            outcome="app_installed",
            trial=True,
        )
        # Four people on record (the fixture's own and three more); two became a lead.
        at = _ist(yesterday, 10)
        await _lead(session, tenant_id, agent_id, at=at, phone="+919876543201")
        await _lead(session, tenant_id, agent_id, at=at, status="interested", phone="+919876543202")
        await _lead(session, tenant_id, agent_id, at=at, status="hot", phone="+919876543203")
        await _debit(session, tenant_id, "10.00", _ist(yesterday, 10, 30))
    async with _client() as client:
        response = await client.get(
            "/v1/analytics/cost-per-result", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["billing_step_seconds"] == 30
    # The goal is named by the owner's own outcome, never by a word the product chose.
    assert body["goal_labels"] == ["App installed successfully"]
    week = next(w for w in body["windows"] if w["days"] == 7)
    assert (week["answered_calls"], week["leads"], week["goals_reached"]) == (2, 2, 1)
    # Money crosses the wire as a decimal string, never a float.
    assert week["spent_inr"] == "10.00"
    assert week["per_answered_call_inr"] == "5.00"
    assert week["per_lead_inr"] == "5.00"
    assert week["per_goal_inr"] == "10.00"


async def test_an_account_with_no_goal_outcome_has_no_goal_labels() -> None:
    _tenant_id, _slug, token = await _make_tenant()
    async with _client() as client:
        response = await client.get(
            "/v1/analytics/cost-per-result", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["goal_labels"] == []
    assert all(w["per_goal_inr"] is None for w in body["windows"])


async def _status_event(
    session: AsyncSession, tenant_id: uuid.UUID, lead_id: uuid.UUID, status: str, at: datetime
) -> None:
    await session.execute(
        text(
            "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, created_at, "
            "updated_at) VALUES (:id, :t, :l, 'status_change', jsonb_build_object('status', "
            "CAST(:s AS text)), 'system', :at, :at)"
        ),
        {"id": uuid7(), "t": tenant_id, "l": lead_id, "s": status, "at": at},
    )


async def test_a_person_becomes_a_lead_once_on_the_day_they_first_showed_interest() -> None:
    """Dated by the first move into interested, hot or won on the lead's timeline: a lead
    that moved on to hot this week became a lead weeks ago, and one marked lost after
    showing interest this week is still this week's lead."""
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    long_ago = _ist(today - timedelta(days=40), 10)
    this_week = _ist(today - timedelta(days=2), 10)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        old = uuid7()
        lost = uuid7()
        for lead_id, phone, status in (
            (old, "+919876543211", "hot"),
            (lost, "+919876543212", "lost"),
        ):
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                    "status_set_at, created_at, updated_at) VALUES (:id, :t, :a, :p, "
                    "'inbound_call', :s, :at, :created, now())"
                ),
                {
                    "id": lead_id,
                    "t": tenant_id,
                    "a": agent_id,
                    "p": phone,
                    "s": status,
                    "at": this_week,
                    "created": long_ago,
                },
            )
        await _status_event(session, tenant_id, old, "interested", long_ago)
        await _status_event(session, tenant_id, old, "hot", this_week)
        await _status_event(session, tenant_id, lost, "interested", this_week)
        await _status_event(session, tenant_id, lost, "lost", this_week + timedelta(hours=1))
        counts = await proof.result_counts(session, start=today - timedelta(days=6), end=today)
        older = await proof.result_counts(
            session, start=today - timedelta(days=45), end=today - timedelta(days=30)
        )
    assert counts.leads == 1
    assert older.leads == 1


async def test_a_test_call_never_makes_a_lead() -> None:
    """L3-02: a lead the after-call rules moved on a test call is not a lead until a real
    call moves it; a person's own move counts whatever calls came before it."""
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    at = _ist(today - timedelta(days=1), 10)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        test_only, real_after, person = uuid7(), uuid7(), uuid7()
        for lead_id, phone in (
            (test_only, "+919876543221"),
            (real_after, "+919876543222"),
            (person, "+919876543223"),
        ):
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                    "status_set_at, created_at, updated_at) VALUES (:id, :t, :a, :p, "
                    "'test_call', 'interested', :at, :at, now())"
                ),
                {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone, "at": at},
            )
        for lead_id, trial, minutes in (
            (test_only, True, 0),
            (real_after, True, 0),
            (real_after, False, 30),
            (person, True, 0),
        ):
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, lead_id, engine_call_id, "
                    "direction, status, started_at, trial_call, created_at, updated_at) VALUES "
                    "(:id, :t, :a, :l, :e, 'inbound', 'completed', :at, :trial, :at, now())"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "a": agent_id,
                    "l": lead_id,
                    "e": f"tc-{uuid.uuid4().hex}",
                    "trial": trial,
                    "at": at + timedelta(minutes=minutes),
                },
            )

        async def rules_move(lead_id: uuid.UUID, status: str, when: datetime) -> None:
            await session.execute(
                text(
                    "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
                    "created_at, updated_at) VALUES (:id, :t, :l, 'status_change', "
                    "jsonb_build_object('status', CAST(:s AS text), 'by', 'after_call_rules'), "
                    "'system', :at, :at)"
                ),
                {"id": uuid7(), "t": tenant_id, "l": lead_id, "s": status, "at": when},
            )

        await rules_move(test_only, "interested", at + timedelta(minutes=2))
        await rules_move(real_after, "interested", at + timedelta(minutes=2))
        await rules_move(real_after, "hot", at + timedelta(minutes=32))
        await _status_event(session, tenant_id, person, "interested", at + timedelta(minutes=5))
        ids = {
            row[0]
            for row in (
                await session.execute(
                    text(f"SELECT bl.id FROM {lead_definition.BECAME_LEADS_SQL} AS bl")
                )
            ).all()
        }
        counts = await proof.result_counts(session, start=today - timedelta(days=6), end=today)
    assert test_only not in ids
    assert {real_after, person} <= ids
    assert counts.leads == 2


async def test_a_test_call_after_a_real_one_still_makes_no_lead() -> None:
    """A move names the call that caused it, so a test call to a number that once had a real
    call does not move it to Goal reached; a move named by a real call counts."""
    tenant_id, _slug, _token = await _make_tenant()
    at = _ist(_today_ist() - timedelta(days=1), 10)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        by_test, by_real = uuid7(), uuid7()
        moved_by: dict[uuid.UUID, uuid.UUID] = {}
        for lead_id, phone in ((by_test, "+919876543231"), (by_real, "+919876543232")):
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                    "status_set_at, created_at, updated_at) VALUES (:id, :t, :a, :p, "
                    "'campaign', 'hot', :at, :at, now())"
                ),
                {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone, "at": at},
            )
            for trial, minutes in ((False, 0), (lead_id == by_test, 40)):
                call_id = uuid7()
                await session.execute(
                    text(
                        "INSERT INTO calls (id, tenant_id, agent_id, lead_id, engine_call_id, "
                        "direction, status, started_at, trial_call, created_at, updated_at) "
                        "VALUES (:id, :t, :a, :l, :e, 'outbound', 'completed', :at, :trial, "
                        ":at, now())"
                    ),
                    {
                        "id": call_id,
                        "t": tenant_id,
                        "a": agent_id,
                        "l": lead_id,
                        "e": f"tc-{uuid.uuid4().hex}",
                        "trial": trial,
                        "at": at + timedelta(minutes=minutes),
                    },
                )
                moved_by[lead_id] = call_id
            await session.execute(
                text(
                    "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
                    "created_at, updated_at) VALUES (:id, :t, :l, 'status_change', "
                    "jsonb_build_object('status', 'hot', 'by', 'after_call_rules', "
                    "'call_id', CAST(:c AS text)), 'system', :at, :at)"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "l": lead_id,
                    "c": str(moved_by[lead_id]),
                    "at": at + timedelta(minutes=42),
                },
            )
        ids = {
            row[0]
            for row in (
                await session.execute(
                    text(f"SELECT bl.id FROM {lead_definition.BECAME_LEADS_SQL} AS bl")
                )
            ).all()
        }
    assert by_test not in ids
    assert by_real in ids


async def test_the_fleet_view_groups_every_client_by_language() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        await _call(
            session,
            tenant_id,
            agent_id,
            at=_ist(today, 0, 1),
            language="en-IN",
            quality={"answer_ms_median": 900.0, "answer_ms_p90": 1100.0},
        )
    async with admin_session() as session:
        out = await proof.fleet_reply_speed(session, weeks=1)
    assert out.public_page_enabled is False
    assert out.clients >= 1
    assert any(w.language == "en-IN" and w.calls >= 1 for w in out.weeks)


async def test_the_daily_summary_is_off_until_the_owner_turns_it_on() -> None:
    tenant_id, _slug, token = await _make_tenant()
    headers = {"Authorization": f"Bearer {token}"}
    async with _client() as client:
        first = await client.get("/v1/notifications/daily-summary", headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["enabled"] is False
        turned = await client.put(
            "/v1/notifications/daily-summary", headers=headers, json={"enabled": True}
        )
    assert turned.status_code == 200, turned.text
    assert turned.json()["enabled"] is True
    async with tenant_session(tenant_id) as session:
        assert await daily_summary.read_switch(session) is True
        audited = (
            await session.execute(
                text("SELECT count(*) FROM audit_log WHERE action = :a"),
                {"a": "organization.daily_summary_set"},
            )
        ).scalar_one()
    assert audited >= 1


async def test_staff_cannot_turn_the_daily_summary_on() -> None:
    _tenant_id, _slug, token = await _make_tenant(role="staff")
    async with _client() as client:
        response = await client.put(
            "/v1/notifications/daily-summary",
            headers={"Authorization": f"Bearer {token}"},
            json={"enabled": True},
        )
    assert response.status_code == 403


class _Sent:
    def __init__(self) -> None:
        self.mails: list[dict[str, Any]] = []

    def send(self, **kwargs: Any) -> bool:
        self.mails.append(kwargs)
        return True


async def test_one_summary_per_ist_day_with_masked_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        await session.execute(
            text("UPDATE organizations SET owner_digest_enabled = true, billing_email = :e"),
            {"e": f"{tenant_id.hex[:8]}@example.com"},
        )
        await _call(session, tenant_id, agent_id, at=_ist(today, 0, 2))
        await _lead(
            session,
            tenant_id,
            agent_id,
            at=_ist(today, 0, 3),
            status="hot",
            name="Sita Rao",
            phone="+919876543221",
        )
    sent = _Sent()
    monkeypatch.setattr(owner_digest, "get_transport", lambda _purpose: sent)
    assert await owner_digest.send_one(tenant_id, day=today) == "sent"
    first_run = len(sent.mails)  # the billing address and the owner
    assert first_run == 2
    assert await owner_digest.send_one(tenant_id, day=today) == "not_claimed"
    assert len(sent.mails) == first_run
    for mail in sent.mails:
        assert "Sita Rao ([phone ••21])" in mail["body"]
        assert "9876543221" not in mail["body"] and "9876543221" not in (mail["html"] or "")


async def test_the_summary_counts_missed_calls_as_the_call_log_does() -> None:
    """A caller on the line while the evening summary is written is not a missed one, and one
    the network never connected has no start time and is."""
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    at = _ist(today, 0, 2)
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        await _call(session, tenant_id, agent_id, at=at)
        await _call(session, tenant_id, agent_id, at=at, status="in_progress", duration_s=None)
        for connected in (True, False, False):
            await _call(
                session,
                tenant_id,
                agent_id,
                at=at,
                status="no_answer",
                duration_s=0,
                connected=connected,
            )
        summary = await daily_summary.build_summary(session, tenant_id=tenant_id, day=today)
    assert (summary.answered, summary.missed) == (1, 3)


async def test_an_address_the_mailer_chokes_on_loses_nobody_the_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    today = _today_ist()
    bad = f"{tenant_id.hex[:8]}@example.com"
    async with tenant_session(tenant_id) as session:
        agent_id = await _agent(session)
        await session.execute(
            text("UPDATE organizations SET owner_digest_enabled = true, billing_email = :e"),
            {"e": bad},
        )
        await _call(session, tenant_id, agent_id, at=_ist(today, 0, 2))

    class _Chokes(_Sent):
        every = True

        def send(self, **kwargs: Any) -> bool:
            if self.every or kwargs["to"] == bad:
                raise ValueError("unwritable header")
            return super().send(**kwargs)

    sent = _Chokes()
    monkeypatch.setattr(owner_digest, "get_transport", lambda _purpose: sent)
    assert await owner_digest.send_one(tenant_id, day=today) == "undelivered"
    sent.every = False
    assert await owner_digest.send_one(tenant_id, day=today) == "sent", "the day was let go"
    assert len(sent.mails) == 1


async def test_a_quiet_day_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE organizations SET owner_digest_enabled = true"))
    sent = _Sent()
    monkeypatch.setattr(owner_digest, "get_transport", lambda _purpose: sent)
    # Two days ago: the fixture's own lead was created today.
    quiet_day = _today_ist() - timedelta(days=2)
    assert await owner_digest.send_one(tenant_id, day=quiet_day) == "quiet"
    assert sent.mails == []


async def test_an_account_that_did_not_opt_in_is_never_claimed() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    assert await owner_digest.send_one(tenant_id, day=_today_ist()) == "not_claimed"
    async with tenant_session(tenant_id) as session:
        stamped = (
            await session.execute(text("SELECT owner_digest_sent_on FROM organizations"))
        ).scalar()
    assert stamped is None


async def test_the_public_rate_card_names_the_number_fee_field() -> None:
    async with _client() as client:
        response = await client.get("/v1/public/rate-card")
    assert response.status_code == 200, response.text
    assert "number_inr_per_month" in response.json()
