"""A stopped client's rented numbers: held, resumed, released before the next renewal (D-860).

The release dates, the emails, and who sees a hold. The flow on an engine's own account is
`tests/engine_per_holder_test.py`'s.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing.plans import IST
from apps.api.campaigns import engine_numbers
from apps.api.campaigns import number_holds as holds
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import number_holds as jobs
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]


def _ist(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=IST)


# --- when a held number is released ------------------------------------------------------


def test_a_hold_ends_a_day_before_the_next_renewal_day_begins_in_ist() -> None:
    rented = datetime(2026, 10, 8, 7, 15, tzinfo=UTC)
    release = holds.release_instant(held_at=_ist(2026, 10, 20, 10), anchors=[rented])
    assert release == _ist(2026, 11, 7)


def test_a_rent_day_that_differs_between_utc_and_ist_releases_before_the_earlier() -> None:
    # 20:00 UTC on the 5th is 01:30 IST on the 6th: either could be the platform's day.
    rented = datetime(2026, 10, 5, 20, 0, tzinfo=UTC)
    release = holds.release_instant(held_at=_ist(2026, 10, 20, 10), anchors=[rented])
    assert release == _ist(2026, 11, 4)


def test_our_later_record_never_moves_the_release_past_the_platforms_rent_day() -> None:
    rented = datetime(2026, 10, 8, 7, 15, tzinfo=UTC)
    recorded = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
    release = holds.release_instant(held_at=_ist(2026, 10, 20), anchors=[recorded, rented])
    assert release == _ist(2026, 11, 7)


def test_a_number_rented_on_the_31st_renews_on_the_last_day_of_a_short_month() -> None:
    rented = _ist(2027, 1, 31, 12)
    release = holds.release_instant(held_at=_ist(2027, 2, 10, 12), anchors=[rented])
    assert release == _ist(2027, 2, 27)


def test_a_hold_that_starts_inside_the_margin_releases_at_once() -> None:
    rented = _ist(2026, 10, 8, 12)
    held = _ist(2026, 11, 7, 12)
    assert holds.release_instant(held_at=held, anchors=[rented]) == held


def test_a_renewal_day_already_begun_counts_as_charged_and_the_next_one_is_beaten() -> None:
    rented = _ist(2026, 10, 8, 12)
    release = holds.release_instant(held_at=_ist(2026, 11, 8, 3), anchors=[rented])
    assert release == _ist(2026, 12, 7)


def test_no_hold_is_longer_than_thirty_days_and_every_release_beats_its_renewal() -> None:
    rented = _ist(2026, 1, 31, 23, 50)
    held = _ist(2026, 2, 1)
    while held < _ist(2027, 2, 1):
        release = holds.release_instant(held_at=held, anchors=[rented])
        renewal = holds.next_renewal_start([rented], after=held)
        assert held <= release <= held + holds.MAX_HOLD
        assert release == held or release <= renewal - holds.RELEASE_MARGIN
        held += timedelta(hours=13)


def test_the_reminder_goes_three_days_before_at_nine_and_only_on_a_long_hold() -> None:
    held = _ist(2026, 10, 20, 10)
    release = _ist(2026, 11, 7)
    assert holds.reminder_instant(held_at=held, release_at=release) == _ist(2026, 11, 4, 9)
    assert holds.reminder_instant(held_at=_ist(2026, 11, 3), release_at=release) is None


# --- the emails --------------------------------------------------------------------------


def test_the_hold_email_names_the_agent_and_the_ist_day_and_no_number_or_provider() -> None:
    subject, body = jobs.compose(
        event=holds.NOTICE_HELD,
        business="Sri Clinic",
        slug="sri-clinic",
        rows=[("wallet_negative", datetime(2026, 11, 6, 18, 30, tzinfo=UTC), "Anjali")],
    )
    assert subject == "Calls to your phone number have stopped"
    assert "The number your agent Anjali answers: Saturday 7 November 2026." in body
    assert "/c/sri-clinic/credits" in body
    assert "below zero for 7 days" in body
    lowered = body.lower()
    assert "bolna" not in lowered and "+91" not in body


def test_the_closed_account_email_asks_for_a_reopening_not_a_top_up() -> None:
    _subject, body = jobs.compose(
        event=holds.NOTICE_REMINDER,
        business="Sri Clinic",
        slug="sri-clinic",
        rows=[
            ("account_closed", _ist(2026, 11, 7), None),
            ("account_closed", _ist(2026, 11, 9), "Ravi"),
        ],
    )
    assert body.startswith("This is a reminder.")
    assert "reopen your account" in body and "/credits" not in body
    assert "Your number with no agent on it: Saturday 7 November 2026." in body


# --- the flow, end to end ----------------------------------------------------------------


async def _tenant() -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Hold Clinic",
        slug=f"hold-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@example.com",
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"])), UUID(str(created["agent_id"]))


async def _rented(tenant_id: UUID, agent_id: UUID) -> UUID:
    """A number rented in our Bolna account for this tenant, answered by its live agent."""
    number = f"9180{secrets.randbelow(10**8):08d}"
    number_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET status = 'live', engine = 'bolna', engine_agent_ref = :ref, "
                "direction = 'inbound' WHERE id = :aid"
            ),
            {"ref": f"bolna:ag_{uuid.uuid4().hex[:8]}", "aid": agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, provider, "
                "engine_number_ref, engine_owned, client_inr_per_month, direction, created_at, "
                "updated_at) VALUES (:id, :tid, :aid, :e164, 'standard', 'bolna', :ref, true, "
                "500, 'both', now(), now())"
            ),
            {
                "id": number_id,
                "tid": tenant_id,
                "aid": agent_id,
                "e164": f"+{number}",
                "ref": f"bolna:{number}",
            },
        )
    return number_id


def test_a_held_number_answers_nothing() -> None:
    kwargs: dict[str, Any] = {
        "engine_number_ref": "bolna:918012345678",
        "agent_ref": "bolna:ag_1",
        "agent_status": "live",
        "agent_direction": "inbound",
        "agent_deleted": False,
    }
    assert engine_numbers.answers_calls(**kwargs) is True
    assert engine_numbers.answers_calls(**kwargs, held=True) is False


async def test_another_tenant_sees_none_of_a_tenants_holds() -> None:
    tenant_id, agent_id = await _tenant()
    other, _ = await _tenant()
    await _rented(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        assert await holds.place_holds(session, tenant_id=tenant_id, reason="account_closed")
    async with tenant_session(other) as session:
        seen = (await session.execute(text("SELECT count(*) FROM phone_number_holds"))).scalar()
    assert seen == 0
    async with untenanted_session() as session:
        seen = (await session.execute(text("SELECT count(*) FROM phone_number_holds"))).scalar()
    assert seen == 0


def test_release_dates_are_whole_ist_days() -> None:
    assert jobs.ist_day(datetime.combine(date(2026, 11, 6), time(18, 30), tzinfo=UTC)) == (
        "Saturday 7 November 2026"
    )
