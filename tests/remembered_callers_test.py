"""What your agents remember (W7.3): the callers listed from our own calls, and Forget
filing the ordinary DPDP erasure by a call id, with the engine's own memory never claimed
cleared (ThinnestAI Q6 unanswered).

Every number is randomised; `audit_log` and `outbox_messages` are shared with other suites.
"""

from __future__ import annotations

import uuid

from apps.api.compliance.caller_memory import CALLER_MEMORY_ATTESTATION_VERSION
from apps.api.compliance.caller_memory_routes import router
from apps.api.compliance.export import subject_ref
from apps.api.core.errors import install_error_handlers
from apps.api.db.session import tenant_session
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.deletion_request_test import _member

BASE = "/v1/compliance/remembered-callers"


def _phone() -> str:
    return f"+9197654{uuid.uuid4().int % 100000:05d}"


async def _tenant(*, memory_on: bool = True) -> tuple[uuid.UUID, uuid.UUID, str]:
    created = await create_org_with_receptionist(
        name="Rytu Seeds",
        slug=f"rem-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = created["id"], created["agent_id"]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET caller_memory_enabled = :on WHERE id = :a"),
            {"on": memory_on, "a": agent_id},
        )
        await session.execute(
            text("UPDATE organizations SET caller_memory_attestation_version = :v WHERE id = :t"),
            {"v": CALLER_MEMORY_ATTESTATION_VERSION, "t": tenant_id},
        )
    return tenant_id, agent_id, str(created["slug"])


async def _call(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, *, phone: str, direction: str = "inbound"
) -> uuid.UUID:
    call_id = uuid.uuid4()
    inbound = direction == "inbound"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, to_e164, started_at, outcome_tag, created_at, updated_at) VALUES "
                "(:id, :t, :a, :e, :d, 'completed', :f, :to, now(), 'answered', now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{call_id.hex[:10]}",
                "d": direction,
                "f": phone if inbound else "+911140000000",
                "to": "+911140000000" if inbound else phone,
            },
        )
    return call_id


def _client() -> AsyncClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _headers(token: str, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}


async def test_each_caller_is_listed_once_per_agent_by_the_last_four_digits() -> None:
    tenant_id, agent_id, slug = await _tenant()
    phone = _phone()
    await _call(tenant_id, agent_id, phone=phone)
    latest = await _call(tenant_id, agent_id, phone=phone, direction="outbound")
    token = await _member(tenant_id, "staff")
    async with _client() as http:
        response = await http.get(BASE, headers=_headers(token, slug))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["memory_on"] is True
    assert body["engine_memory_clearable"] is False
    [row] = body["callers"]
    assert row["last4"] == phone[-4:]
    assert row["calls"] == 2
    assert row["call_id"] == str(latest)
    assert row["last_outcome"] == "answered"
    assert phone not in response.text


async def test_another_account_sees_none_of_them() -> None:
    tenant_id, agent_id, _ = await _tenant()
    await _call(tenant_id, agent_id, phone=_phone())
    other, _, other_slug = await _tenant()
    token = await _member(other, "owner")
    async with _client() as http:
        response = await http.get(BASE, headers=_headers(token, other_slug))
    assert response.status_code == 200
    assert response.json()["callers"] == []


async def test_with_memory_off_nobody_is_listed() -> None:
    tenant_id, agent_id, slug = await _tenant(memory_on=False)
    await _call(tenant_id, agent_id, phone=_phone())
    token = await _member(tenant_id, "owner")
    async with _client() as http:
        body = (await http.get(BASE, headers=_headers(token, slug))).json()
    assert body["memory_on"] is False
    assert body["callers"] == []


async def test_forget_files_the_erasure_for_that_caller_and_claims_nothing_of_the_engine() -> None:
    tenant_id, agent_id, slug = await _tenant()
    phone = _phone()
    call_id = await _call(tenant_id, agent_id, phone=phone)
    token = await _member(tenant_id, "owner")
    async with _client() as http:
        first = await http.post(f"{BASE}/{call_id}/forget", headers=_headers(token, slug))
        again = await http.post(f"{BASE}/{call_id}/forget", headers=_headers(token, slug))
    assert first.status_code == 201, first.text
    assert first.json()["engine_memory_cleared"] is False
    assert again.status_code == 200
    assert again.json()["already_open"] is True
    assert phone not in first.text
    async with tenant_session(tenant_id) as session:
        refs = (
            (await session.execute(text("SELECT subject_ref FROM deletion_requests")))
            .scalars()
            .all()
        )
    assert refs == [subject_ref(phone)]


async def test_staff_cannot_forget_and_an_unknown_call_is_not_found() -> None:
    tenant_id, agent_id, slug = await _tenant()
    call_id = await _call(tenant_id, agent_id, phone=_phone())
    staff = await _member(tenant_id, "staff")
    owner = await _member(tenant_id, "owner")
    async with _client() as http:
        refused = await http.post(f"{BASE}/{call_id}/forget", headers=_headers(staff, slug))
        missing = await http.post(f"{BASE}/{uuid.uuid4()}/forget", headers=_headers(owner, slug))
    assert refused.status_code == 403
    assert missing.status_code == 404
