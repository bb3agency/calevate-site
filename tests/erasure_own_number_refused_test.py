"""A data-subject erasure of the account's own number is refused at every intake.

A forward that showed the business's own published number (D-746) names its caller only
through the lead, and the erasure never matches that call by the number it showed, so an
erasure of the business's line would certify erasing a person while every forwarded
caller's record stays. The Data rights erase, the rights desk's erasure log and Remembered
callers' forget each refuse one of the account's own numbers (published, or held with us)
with a problem saying why, and audit the refusal; a caller's own number is still erased.
A subject export of one of those numbers is refused too: a held number is the `to_e164` of
every inbound call, so its "subject" document would hold every caller's calls.
"""

from __future__ import annotations

import uuid
from typing import Any

from apps.api.compliance.caller_memory_routes import router as caller_memory_router
from apps.api.compliance.deletion import OWN_LINE_CODE
from apps.api.compliance.deletion_routes import router as deletion_router
from apps.api.compliance.export import subject_ref
from apps.api.compliance.export_routes import router as export_router
from apps.api.compliance.rights_desk_routes import router as rights_desk_router
from apps.api.core.errors import install_error_handlers
from apps.api.db.session import tenant_session
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.deletion_request_test import _tenant
from tests.forwarding_fixtures import give_calevate_number
from tests.remembered_callers_test import _call


def _mobile() -> str:
    return f"+9196{uuid.uuid4().int % 10**8:08d}"


def _client() -> AsyncClient:
    app = FastAPI()
    install_error_handlers(app)
    for router in (deletion_router, rights_desk_router, caller_memory_router, export_router):
        app.include_router(router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _business(role: str = "owner") -> tuple[uuid.UUID, uuid.UUID, dict[str, str], str, str]:
    """A client whose own mobile is published (forwarded to its agent) and who holds one
    Calevate number: (tenant, agent, headers, published, held)."""
    tenant_id, agent_id, slug, token = await _tenant(role)
    published = _mobile()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO forwarded_lines (id, tenant_id, e164, line_kind, carrier, mode, "
                "ring_seconds, attested_at) VALUES (:i, :t, :e, 'mobile', 'airtel', "
                "'all_calls', 0, now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "e": published},
        )
    _number_id, held = await give_calevate_number(tenant_id, agent_id)
    headers = {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}
    return tenant_id, agent_id, headers, published, held


async def _scalar(tenant_id: uuid.UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).scalar()


async def _refusals(tenant_id: uuid.UUID, phone: str) -> int:
    return int(
        await _scalar(
            tenant_id,
            "SELECT count(*) FROM audit_log WHERE tenant_id = :t "
            "AND action = 'dpdp.deletion_refused' AND object_id = :o",
            t=tenant_id,
            o=subject_ref(phone),
        )
    )


def _assert_refused(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert str(body["type"]).rsplit("/", 1)[-1] == OWN_LINE_CODE, body
    assert "own number" in body["detail"]
    assert "close the account" in body["remediation"]


async def test_the_data_rights_erasure_refuses_the_business_numbers_and_erases_a_caller() -> None:
    tenant_id, _agent, headers, published, held = await _business()
    caller = _mobile()
    async with _client() as http:
        of_published = await http.post(
            "/v1/compliance/deletion-requests", json={"phone": published}, headers=headers
        )
        of_held = await http.post(
            "/v1/compliance/deletion-requests", json={"phone": held}, headers=headers
        )
        of_caller = await http.post(
            "/v1/compliance/deletion-requests", json={"phone": caller}, headers=headers
        )
    _assert_refused(of_published)
    _assert_refused(of_held)
    assert of_caller.status_code == 201, of_caller.text
    assert published not in of_published.text
    filed = await _scalar(tenant_id, "SELECT array_agg(subject_ref) FROM deletion_requests")
    assert filed == [subject_ref(caller)]
    assert await _refusals(tenant_id, published) == 1
    assert await _refusals(tenant_id, held) == 1


async def test_the_rights_desk_refuses_to_log_an_erasure_of_the_business_number() -> None:
    tenant_id, _agent, headers, published, _held = await _business()
    caller = _mobile()
    base = "/v1/compliance/rights-requests"
    async with _client() as http:
        refused = await http.post(
            base, json={"kind": "erasure", "channel": "phone", "phone": published}, headers=headers
        )
        logged = await http.post(
            base, json={"kind": "erasure", "channel": "phone", "phone": caller}, headers=headers
        )
    _assert_refused(refused)
    assert logged.status_code == 201, logged.text
    refs = await _scalar(tenant_id, "SELECT array_agg(subject_ref) FROM data_rights_requests")
    assert refs == [subject_ref(caller)]
    assert await _refusals(tenant_id, published) == 1


async def test_forgetting_a_call_from_the_business_number_is_refused() -> None:
    tenant_id, agent_id, headers, published, _held = await _business()
    own_call = await _call(tenant_id, agent_id, phone=published)
    caller = _mobile()
    callers_call = await _call(tenant_id, agent_id, phone=caller)
    base = "/v1/compliance/remembered-callers"
    async with _client() as http:
        refused = await http.post(f"{base}/{own_call}/forget", headers=headers)
        forgot = await http.post(f"{base}/{callers_call}/forget", headers=headers)
    _assert_refused(refused)
    assert forgot.status_code == 201, forgot.text
    filed = await _scalar(tenant_id, "SELECT array_agg(subject_ref) FROM deletion_requests")
    assert filed == [subject_ref(caller)]
    assert await _refusals(tenant_id, published) == 1


async def test_a_subject_export_of_the_business_numbers_is_refused() -> None:
    tenant_id, agent_id, headers, published, held = await _business()
    caller = _mobile()
    callers_call = await _call(tenant_id, agent_id, phone=caller)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET to_e164 = :held WHERE id = :c"),
            {"held": held, "c": callers_call},
        )
    base = "/v1/compliance/subject-export"
    async with _client() as http:
        of_held = await http.post(base, json={"phone": held}, headers=headers)
        of_published = await http.post(base, json={"phone": published}, headers=headers)
        of_caller = await http.post(base, json={"phone": caller}, headers=headers)
    for refused in (of_held, of_published):
        assert refused.status_code == 422, refused.text
        body = refused.json()
        assert str(body["type"]).rsplit("/", 1)[-1] == "export_of_own_business_number", body
        assert str(callers_call) not in refused.text
    assert of_caller.status_code == 200, of_caller.text
    assert [c["call_id"] for c in of_caller.json()["calls"]] == [str(callers_call)]
    exports = await _scalar(
        tenant_id,
        "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'dpdp.subject_export'",
        t=tenant_id,
    )
    assert exports == 1
