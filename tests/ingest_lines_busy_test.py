"""Lead ingest when no outbound line is free or the calling number is spent for the day.

The property: the lead lands and the call is not lost. `dispatch_call` refuses before any
row exists (`ingest.service.LINE_REFUSALS`), and ingest books a call-back due now
for the dispatch tick to dial when a line frees, instead of rolling the enquiry back.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.agents.service import CLIENT_NUMBER_UNAVAILABLE_RULE
from apps.api.compliance.pacing import PERSON_ON_A_CALL_RULE
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine.dial_lines import lines_busy
from apps.api.engine.vendor_http import number_daily_limit_error
from apps.api.follow_ups.runner import CALLBACK_PREFIX
from apps.api.ingest import service as ingest_service
from apps.api.ingest.routes import SECRET_HEADER
from apps.api.tenancy.call_lines import CALL_LINES_BUSY_RULE
from sqlalchemy import text
from tests.lead_ingest_test import SECRET, _client, _tenant_with_ingest


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    """11:00 IST, so the gate's calling-hours rule is not what this file measures."""
    fixed = datetime(2026, 8, 11, 5, 30, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)


def _number_not_lent() -> ProblemError:
    """What `dispatch_call` raises when the client's number could not be lent to the agent."""
    return ProblemError.business_rule(
        CLIENT_NUMBER_UNAVAILABLE_RULE,
        "The calling number could not be made ready for this agent just now.",
        remediation="Try again in a few minutes.",
    )


@pytest.mark.parametrize(
    ("refusal", "phone"),
    [
        (lines_busy, "9876507701"),
        (number_daily_limit_error, "9876507702"),
        (_number_not_lent, "9876507706"),
        (lambda: ProblemError.conflict(CALL_LINES_BUSY_RULE, "Busy."), "9876507707"),
        (lambda: ProblemError.conflict(PERSON_ON_A_CALL_RULE, "On a call."), "9876507708"),
    ],
)
async def test_a_busy_account_books_the_call_back_and_keeps_the_lead(
    monkeypatch: pytest.MonkeyPatch, refusal: Any, phone: str
) -> None:
    tenant_id, agent_id, webhook_id = await _tenant_with_ingest()

    async def _refuse(*_args: object, **_kwargs: object) -> str:
        raise refusal()

    monkeypatch.setattr(ingest_service, "dispatch_call", _refuse)
    async with _client() as http:
        response = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": phone, "full_name": "Line Busy"},
            headers={SECRET_HEADER: SECRET},
        )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["dispatched"] is False
    assert body["blocked"] == refusal().code

    e164 = f"+91{phone}"
    async with tenant_session(tenant_id) as session:
        leads = (
            await session.execute(text("SELECT id FROM leads WHERE phone_e164 = :p"), {"p": e164})
        ).all()
        booked = (
            await session.execute(
                text(
                    "SELECT agent_id, lead_id, status, source_execution_id, "
                    "requested_at <= now() FROM scheduled_callbacks WHERE phone_e164 = :p"
                ),
                {"p": e164},
            )
        ).all()
    assert len(leads) == 1, "the enquiry survives a busy account"
    assert len(booked) == 1, "one call-back, due now"
    row = booked[0]
    assert row[0] == agent_id
    assert row[1] == leads[0][0]
    assert row[2] == "scheduled"
    assert str(row[3]).startswith(CALLBACK_PREFIX)
    assert row[4] is True


async def _leads_and_callbacks(tenant_id: Any, e164: str) -> tuple[int, int]:
    async with tenant_session(tenant_id) as session:
        leads = (
            await session.execute(
                text("SELECT count(*) FROM leads WHERE phone_e164 = :p"), {"p": e164}
            )
        ).scalar_one()
        booked = (
            await session.execute(
                text("SELECT count(*) FROM scheduled_callbacks WHERE phone_e164 = :p"),
                {"p": e164},
            )
        ).scalar_one()
    return int(leads), int(booked)


async def test_a_dial_the_platform_refuses_keeps_the_lead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dial the voice platform refused outright (its balance spent, the agent's setup
    refused) rang nobody. It used to re-raise and roll back the lead this delivery wrote;
    the push and Meta receivers then acked the refusal, so the enquiry was lost for good."""

    async def _refuse(*_args: object, **_kwargs: object) -> str:
        raise ProblemError(
            kind="dependency",
            code="engine_rejected",
            title="Refused",
            detail="Refused.",
            remediation="Try later.",
        )

    monkeypatch.setattr(ingest_service, "dispatch_call", _refuse)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()
    async with _client() as http:
        response = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": "9876507703", "full_name": "Not Deferred"},
            headers={SECRET_HEADER: SECRET},
        )
    assert response.status_code == 202, response.text
    assert response.json()["blocked"] == "engine_rejected"
    assert await _leads_and_callbacks(tenant_id, "+919876507703") == (1, 0)


async def test_a_throttled_dial_keeps_the_lead_and_books_the_call_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.engine.dial_lines import engine_backoff_refusal

    async def _refuse(*_args: object, **_kwargs: object) -> str:
        raise engine_backoff_refusal()

    monkeypatch.setattr(ingest_service, "dispatch_call", _refuse)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()
    async with _client() as http:
        response = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": "9876507705", "full_name": "Throttled"},
            headers={SECRET_HEADER: SECRET},
        )
    assert response.status_code == 202, response.text
    assert response.json()["blocked"] == "engine_rate_limited"
    assert await _leads_and_callbacks(tenant_id, "+919876507705") == (1, 1)


@pytest.mark.parametrize(
    ("refusal", "phone"),
    [("opted_out", "9876507704"), ("platform_dnc", "9876507714")],
)
async def test_a_platform_opt_out_keeps_the_lead_and_books_no_call_back(
    refusal: str, phone: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The voice platform refusing the person settles the delivery: nothing rang, the lead
    is kept, no call-back is booked, and the sender gets a 2xx so it does not retry. The
    same for the refusal that only the platform's shared list makes (D-691)."""
    from apps.api.compliance.platform_dnc import platform_dnc_block_error
    from apps.api.engine.vendor_http import recipient_opted_out_error

    error = recipient_opted_out_error() if refusal == "opted_out" else platform_dnc_block_error()

    async def _refuse(*_args: object, **_kwargs: object) -> str:
        raise error

    monkeypatch.setattr(ingest_service, "dispatch_call", _refuse)
    tenant_id, _agent_id, webhook_id = await _tenant_with_ingest()
    async with _client() as http:
        response = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": phone, "full_name": "Opted Out"},
            headers={SECRET_HEADER: SECRET},
        )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["dispatched"] is False
    assert body["blocked"] == error.code

    e164 = f"+91{phone}"
    async with tenant_session(tenant_id) as session:
        leads = (
            await session.execute(text("SELECT id FROM leads WHERE phone_e164 = :p"), {"p": e164})
        ).all()
        booked = (
            await session.execute(
                text("SELECT count(*) FROM scheduled_callbacks WHERE phone_e164 = :p"),
                {"p": e164},
            )
        ).scalar_one()
    assert len(leads) == 1
    assert booked == 0
