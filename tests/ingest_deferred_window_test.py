"""A lead that arrives when it cannot be called is called when the next window opens (D-666).

Outside 09:00-21:00 IST, during a maintenance drain or under the platform halt, the gate
refuses the dial. The lead was always kept; now the call is booked as a call-back for the
next allowed time instead of being dropped:

* calling hours: the next 09:00 IST;
* a drain: the window's announced end, moved into calling hours;
* the halt: a re-check one `callbacks.service.RETRY_AFTER` later.

Nothing is bypassed: the call-back fires through `check_dispatch` like every other one, and
a refusal about the PERSON (DNC, consent) is still a plain refusal with no call-back.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.callbacks.service import RETRY_AFTER
from apps.api.compliance.service import (
    BIG_RED_SWITCH_RULE,
    CALLING_HOURS_RULE,
    MAINTENANCE_DRAIN_RULE,
    add_to_dnc,
)
from apps.api.core import loadshed
from apps.api.db.session import tenant_session
from apps.api.follow_ups.runner import CALLBACK_PREFIX
from apps.api.ingest import service as ingest_service
from apps.api.ingest.routes import SECRET_HEADER
from apps.api.ingest.service import next_allowed_dial
from calevate_shared.calling_window import IST
from sqlalchemy import text
from tests.lead_ingest_test import SECRET, _client, _tenant_with_ingest


def _utc_at_ist(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(UTC)


def _pin_gate_clock(monkeypatch: pytest.MonkeyPatch, utc: datetime) -> None:
    """The gate's clock, which ingest also computes the slot from."""
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: utc.astimezone(IST))


def _platform(monkeypatch: pytest.MonkeyPatch, status: loadshed.PlatformStatus) -> None:
    async def _status(*_a: object, **_k: object) -> loadshed.PlatformStatus:
        return status

    # The gate and the slot both read it; the HTTP middleware keeps the real one, so the
    # request itself is not shed.
    monkeypatch.setattr("apps.api.compliance.service.get_platform_status", _status)
    monkeypatch.setattr(ingest_service, "get_platform_status", _status)


async def _post(webhook_id: Any, phone: str) -> dict[str, Any]:
    async with _client() as http:
        response = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": phone, "full_name": "Night Lead"},
            headers={SECRET_HEADER: SECRET},
        )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def _callbacks(tenant_id: Any, e164: str) -> list[Any]:
    async with tenant_session(tenant_id) as session:
        return list(
            (
                await session.execute(
                    text(
                        "SELECT requested_at, status, source_execution_id, lead_id "
                        "FROM scheduled_callbacks WHERE phone_e164 = :p ORDER BY created_at"
                    ),
                    {"p": e164},
                )
            ).all()
        )


def _no_dial(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    dialled: list[object] = []

    async def _dial(*args: object, **kwargs: object) -> str:
        dialled.append(kwargs)
        return "should-not-dial"

    monkeypatch.setattr(ingest_service, "dispatch_call", _dial)
    return dialled


# ------------------------------------------------------------------ the slot, on its own


async def test_outside_calling_hours_the_slot_is_the_next_nine_am_ist() -> None:
    late = _utc_at_ist(2026, 10, 3, 22, 15)
    early = _utc_at_ist(2026, 10, 4, 6, 40)
    assert await next_allowed_dial(CALLING_HOURS_RULE, now=late) == _utc_at_ist(2026, 10, 4, 9)
    assert await next_allowed_dial(CALLING_HOURS_RULE, now=early) == _utc_at_ist(2026, 10, 4, 9)


async def test_a_drain_waits_for_the_windows_end_inside_calling_hours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _utc_at_ist(2026, 10, 3, 14)
    ends = _utc_at_ist(2026, 10, 3, 15, 30)
    _platform(
        monkeypatch,
        loadshed.PlatformStatus(
            mode="normal", outbound_halted=False, maintenance="draining", maintenance_ends_at=ends
        ),
    )
    assert await next_allowed_dial(MAINTENANCE_DRAIN_RULE, now=now) == ends

    # A window that ends at night does not make the night a lawful time to ring anybody.
    late_end = _utc_at_ist(2026, 10, 3, 23, 30)
    _platform(
        monkeypatch,
        loadshed.PlatformStatus(
            mode="normal",
            outbound_halted=False,
            maintenance="draining",
            maintenance_ends_at=late_end,
        ),
    )
    assert await next_allowed_dial(MAINTENANCE_DRAIN_RULE, now=now) == _utc_at_ist(2026, 10, 4, 9)


async def test_a_drain_with_no_future_end_is_rechecked_shortly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _utc_at_ist(2026, 10, 3, 14)
    _platform(
        monkeypatch,
        loadshed.PlatformStatus(
            mode="normal",
            outbound_halted=False,
            maintenance="draining",
            maintenance_ends_at=now - timedelta(minutes=1),
        ),
    )
    assert await next_allowed_dial(MAINTENANCE_DRAIN_RULE, now=now) == now + RETRY_AFTER


async def test_a_halt_is_rechecked_after_the_retry_interval_inside_calling_hours() -> None:
    now = _utc_at_ist(2026, 10, 3, 14)
    assert await next_allowed_dial(BIG_RED_SWITCH_RULE, now=now) == now + RETRY_AFTER
    near_close = _utc_at_ist(2026, 10, 3, 20, 58)
    assert await next_allowed_dial(BIG_RED_SWITCH_RULE, now=near_close) == _utc_at_ist(
        2026, 10, 4, 9
    )


# ----------------------------------------------------------------- through the route


async def test_a_night_lead_is_kept_and_booked_for_nine_am(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 3, 23, 10))
    dialled = _no_dial(monkeypatch)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()

    body = await _post(webhook_id, "9876507711")

    assert body["dispatched"] is False
    assert body["blocked"] == CALLING_HOURS_RULE
    assert body["callback_at"] is not None
    assert dialled == [], "nothing may ring at night"
    rows = await _callbacks(tenant_id, "+919876507711")
    assert len(rows) == 1
    requested_at, status, execution_id, lead_id = rows[0]
    assert requested_at == _utc_at_ist(2026, 10, 4, 9)
    assert status == "scheduled"
    assert str(execution_id).startswith(CALLBACK_PREFIX)
    assert lead_id is not None


async def test_the_same_person_twice_overnight_is_one_call_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 3, 23, 10))
    _no_dial(monkeypatch)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()

    await _post(webhook_id, "9876507712")
    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 4, 1, 45))
    await _post(webhook_id, "9876507712")

    assert len(await _callbacks(tenant_id, "+919876507712")) == 1


async def test_a_lead_during_a_drain_is_booked_for_the_windows_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _utc_at_ist(2026, 10, 3, 14)
    ends = _utc_at_ist(2026, 10, 3, 15, 30)
    _pin_gate_clock(monkeypatch, now)
    _platform(
        monkeypatch,
        loadshed.PlatformStatus(
            mode="normal", outbound_halted=False, maintenance="draining", maintenance_ends_at=ends
        ),
    )
    dialled = _no_dial(monkeypatch)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()

    body = await _post(webhook_id, "9876507713")

    assert body["blocked"] == MAINTENANCE_DRAIN_RULE
    assert dialled == []
    rows = await _callbacks(tenant_id, "+919876507713")
    assert [row[0] for row in rows] == [ends]


async def test_a_lead_under_the_halt_is_booked_for_a_recheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _utc_at_ist(2026, 10, 3, 14)
    _pin_gate_clock(monkeypatch, now)
    _platform(monkeypatch, loadshed.PlatformStatus(mode="normal", outbound_halted=True))
    dialled = _no_dial(monkeypatch)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()

    body = await _post(webhook_id, "9876507714")

    assert body["blocked"] == BIG_RED_SWITCH_RULE
    assert dialled == []
    rows = await _callbacks(tenant_id, "+919876507714")
    assert [row[0] for row in rows] == [now + RETRY_AFTER]


async def test_a_refusal_about_the_person_books_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNC is a fact about the person, not the clock: no call-back, ever."""
    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 3, 11))
    _no_dial(monkeypatch)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()
    async with tenant_session(tenant_id) as session:
        await add_to_dnc(session, tenant_id=tenant_id, phone_e164="+919876507715", source="request")

    body = await _post(webhook_id, "9876507715")

    assert body["blocked"] == "dnc"
    assert body["callback_at"] is None
    assert await _callbacks(tenant_id, "+919876507715") == []


# ------------------------------------------- the phone system refusing the hours we sent


def test_a_refusal_of_our_hours_is_retried_at_the_next_opening() -> None:
    """D-872. Outside the window by our clock: the next 09:00. Inside it by our clock the
    clocks disagree by seconds: near the close the vendor is past it (next morning), near
    the opening it has not reached it (now)."""
    night = _utc_at_ist(2026, 10, 3, 21, 0)
    late = _utc_at_ist(2026, 10, 3, 20, 59)
    early = _utc_at_ist(2026, 10, 4, 9, 0)
    tomorrow_nine = _utc_at_ist(2026, 10, 4, 9)
    assert ingest_service.retry_after_engine_hours_refusal(night) == tomorrow_nine
    assert ingest_service.retry_after_engine_hours_refusal(late) == tomorrow_nine
    assert ingest_service.retry_after_engine_hours_refusal(early) == early


async def test_a_lead_whose_dial_crossed_nine_pm_is_booked_for_nine_am(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Our gate allowed it at 20:59; the phone system refused it against the hours we sent.
    The lead is kept and booked for the morning exactly as a night lead is."""
    from apps.api.engine.thinnest import _dial_refusal
    from apps.api.engine.vendor_http import EngineRejectedError

    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 3, 20, 59))

    async def _past_hours(*_args: object, **_kwargs: object) -> str:
        raise _dial_refusal(
            EngineRejectedError(
                status=409, refused_statuses=frozenset({409}), vendor_code="outside_calling_hours"
            )
        )

    monkeypatch.setattr(ingest_service, "dispatch_call", _past_hours)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()

    body = await _post(webhook_id, "9876507716")

    assert body["dispatched"] is False
    assert body["blocked"] == CALLING_HOURS_RULE
    rows = await _callbacks(tenant_id, "+919876507716")
    assert [(row[0], row[1]) for row in rows] == [(_utc_at_ist(2026, 10, 4, 9), "scheduled")]


async def test_a_person_called_too_often_today_is_booked_for_when_the_cap_lifts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-1046's per-person cap is transient: it lifts when the oldest of the counted calls
    is 24 hours old. A new lead from someone already rung that often waits until then, as a
    campaign contact does, rather than having their Follow-up ended for good."""
    from apps.api.compliance.pacing import PERSON_PACING_WINDOW
    from apps.api.compliance.service import PERSON_CONTACT_PACING_RULE
    from apps.api.core.settings import get_settings
    from apps.api.db.base import uuid7
    from apps.api.ingest.lead_policy import align, load_plan
    from calevate_shared.calling_window import ist_wall_clock, next_window_opening

    _pin_gate_clock(monkeypatch, _utc_at_ist(2026, 10, 3, 11))
    dialled = _no_dial(monkeypatch)
    tenant_id, agent_id, webhook_id = await _tenant_with_ingest()
    phone = "+919876507717"
    cap = get_settings().person_daily_call_cap
    async with tenant_session(tenant_id) as session:
        for hours_ago in range(cap, 0, -1):
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "to_e164, status, created_at, updated_at) VALUES (:id, :tid, :aid, :ecid, "
                    "'outbound', :to, 'completed', now() - make_interval(hours => :ago), now())"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "aid": agent_id,
                    "ecid": f"paced-{uuid7()}",
                    "to": phone,
                    "ago": hours_ago,
                },
            )
        oldest = (
            await session.execute(
                text("SELECT min(created_at) FROM calls WHERE to_e164 = :p"), {"p": phone}
            )
        ).scalar_one()
        plan = await load_plan(session)

    body = await _post(webhook_id, "9876507717")

    assert body["blocked"] == PERSON_CONTACT_PACING_RULE
    assert dialled == []
    lifts = next_window_opening(ist_wall_clock(oldest + PERSON_PACING_WINDOW)).astimezone(UTC)
    rows = await _callbacks(tenant_id, phone)
    assert [(row[0], row[1]) for row in rows] == [(align(plan, lifts) or lifts, "scheduled")]
