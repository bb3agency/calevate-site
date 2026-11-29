"""Outbound and compliance defects found in the 0.7.2 bug hunt.

1. A DPDP erasure that runs while a dial is between its intent row and the vendor's answer
   finds the dial as a `local:` placeholder, and its recall asks only about stamped dials,
   so the dial was never called off. `dispatch_call` now reads the call row once the handle
   is stamped and hands an erased dial to the erasure's recall.
2. The erasure quoted every call's `engine_call_id` to the voice platform's processor task,
   including the `local:` placeholder a refused or unconfirmed dial keeps, which the task
   refuses as not id-shaped. The erasure of anyone with such a call failed every time.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.agents import service as agents_service
from apps.api.compliance.dnc_recall import DNC_RECALL_JOB
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from apps.api.engine.vendor_http import EngineRejectedError
from apps.workers import dnc_recall, retention
from sqlalchemy import text
from tests.audit_2026_11_10_z2_test import _dial_that_meanwhile

# Settles the `queued` rows these dials leave, as in the file the fixture comes from.
from tests.dial_intent_confirm_test import (
    _TENANTS,
    _dialable_tenant,
    _settle_what_this_module_started,  # noqa: F401
)
from tests.erasure_recall_test import _Vendor
from tests.thinnest_erasure_test import _request


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = datetime(2026, 8, 11, 5, 30, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)


async def _erasure_recalls(tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'tenant_id' = :tid AND payload ? 'erasure'"
                ),
                {"job": DNC_RECALL_JOB, "tid": str(tenant_id)},
            )
        ).all()
    return [dict(r[0]) for r in rows]


async def test_a_dial_erased_while_it_was_in_flight_is_recalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The erasure runs, and asks for its recall, during the `POST /calls` round trip: the
    row is still `local:`, so that recall names nothing. Once the dial has its handle it must
    reach the erasure's recall and be called off."""
    tenant_id, agent_id = await _dialable_tenant()
    phone = "+919876772001"
    handle = f"fakecall_bh5erase_{uuid.uuid4().hex[:12]}"

    async def erase() -> None:
        request_id = await _request(tenant_id, phone)
        await retention.execute_deletion_request(
            {}, {"tenant_id": str(tenant_id), "request_id": str(request_id)}
        )

    monkeypatch.setattr(FakeEngine, "start_outbound_call", _dial_that_meanwhile(erase, handle))
    async with tenant_session(tenant_id) as session:
        returned = await agents_service.dispatch_call(
            session, tenant_id=tenant_id, agent_id=agent_id, lead_id=None, phone_e164=phone
        )
    assert returned == handle

    recalls = await _erasure_recalls(tenant_id)
    assert len(recalls) == 1, "a dial erased while it was in flight was never recalled"

    engine = _Vendor()
    monkeypatch.setattr(dnc_recall, "get_engine", lambda: engine)
    monkeypatch.setattr(dnc_recall, "alert", lambda *a, **kw: None)
    await dnc_recall.recall_dials_for_dnc({}, recalls[0])
    assert engine.stopped == [handle], "the dial to an erased person was left to ring"


async def test_a_person_whose_dial_the_platform_refused_can_still_be_erased(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dial the platform refused before ringing keeps its `local:` placeholder for good
    (`_close_unplaced_dial`). The erasure quoted that placeholder to the voice platform's
    processor task as a vendor id, `assert_vendor_refs_are_id_shaped` refused it, and the
    whole erasure rolled back on every retry: the person could never be erased."""
    tenant_id, agent_id = await _dialable_tenant()
    phone = "+919876772003"

    async def refuse(self: FakeEngine, ref: str, to: str, ctx: Any) -> str:
        raise EngineRejectedError(status=400)

    monkeypatch.setattr(FakeEngine, "start_outbound_call", refuse)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(EngineRejectedError):
            await agents_service.dispatch_call(
                session, tenant_id=tenant_id, agent_id=agent_id, lead_id=None, phone_e164=phone
            )
    async with tenant_session(tenant_id) as session:
        refused = (
            await session.execute(
                text("SELECT id, engine_call_id FROM calls WHERE to_e164 = :p"), {"p": phone}
            )
        ).one()
    assert str(refused[1]).startswith(agents_service.UNCONFIRMED_ENGINE_CALL_PREFIX)

    request_id = await _request(tenant_id, phone)
    outcome = await retention.execute_deletion_request(
        {}, {"tenant_id": str(tenant_id), "request_id": str(request_id)}
    )
    assert outcome != "already_completed"
    async with tenant_session(tenant_id) as session:
        done = (
            await session.execute(
                text("SELECT completed_at FROM deletion_requests WHERE id = :r"),
                {"r": request_id},
            )
        ).scalar_one()
        left = (
            await session.execute(
                text("SELECT to_e164 FROM calls WHERE id = :c"), {"c": refused[0]}
            )
        ).scalar_one()
    assert done is not None, "the erasure did not complete"
    assert left is None


async def test_an_ordinary_dial_asks_for_no_erasure_recall() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    async with tenant_session(tenant_id) as session:
        await agents_service.dispatch_call(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            lead_id=None,
            phone_e164="+919876772002",
        )
    assert await _erasure_recalls(tenant_id) == []


__all__ = ["_TENANTS"]
