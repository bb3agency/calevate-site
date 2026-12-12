"""A closed account is given nothing new: no number, no sub-account at the phone company, no
papers sent there, and no trial. Each spends money or sends a client's documents away for an
account that nobody can sign in to and that pays for nothing."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.admin.holds import held_tenants
from apps.api.agents import service as agents_service
from apps.api.billing.trial_routes import start_trial_confirmation
from apps.api.billing.trials import read_trial
from apps.api.campaigns import carrier_accounts, new_number_papers, number_supply
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.main import app
from apps.api.tenancy import closure
from apps.workers import carrier_accounts as carrier_jobs
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]


async def _closed_account() -> UUID:
    made = await create_org_with_receptionist(
        name="Gone Traders",
        slug=f"gone-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@example.com",
        language="te-IN",
        created_by=None,
        plan_tier="self_serve",
    )
    tenant_id = UUID(str(made["id"]))
    async with tenant_session(tenant_id) as session:
        await closure.close_account(session, tenant_id=tenant_id, reason="left", closed_by=None)
    return tenant_id


async def _numbers(tenant_id: UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return int(await session.scalar(text("SELECT count(*) FROM phone_numbers")) or 0)


async def test_no_number_is_bought_or_recorded_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(number_supply, "assert_number_supply_authorized", lambda: None)
    tenant_id = await _closed_account()
    engine = get_engine()

    async def _never(*_: Any, **__: Any) -> Any:
        raise AssertionError("nothing is bought for a closed account")

    monkeypatch.setattr(type(engine), "provision_number", _never)
    with pytest.raises(ProblemError) as buying:
        async with tenant_session(tenant_id) as session:
            await number_supply.buy_number(
                session,
                engine,
                tenant_id=tenant_id,
                e164="+918000000177",
                country="IN",
                provider="plivo",
                monthly_rental_usd=Decimal("3"),
                agent_id=None,
                purpose=None,
            )
    with pytest.raises(ProblemError) as recording:
        async with tenant_session(tenant_id) as session:
            await agents_service.provision_number(
                session,
                tenant_id=tenant_id,
                e164="+918000000178",
                series="standard",
                agent_id=None,
                provider=None,
                purpose=None,
            )
    assert (buying.value.code, recording.value.code) == ("account_closed", "account_closed")
    assert await _numbers(tenant_id) == 0


async def test_no_sub_account_is_made_and_no_papers_are_sent_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A payment captured after the closure still owes the sub-account job."""
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    monkeypatch.setattr(get_settings(), "carrier", "plivo")
    tenant_id = await _closed_account()

    class _NoPlivo:
        async def named(self, _name: str) -> Any:
            raise AssertionError("the phone company is never asked")

    monkeypatch.setattr(carrier_accounts, "_plivo", _NoPlivo)
    job = await carrier_jobs.create_carrier_account({}, {"tenant_id": str(tenant_id)})
    assert job == "account_closed"

    async def _audit(*_: Any) -> None:
        raise AssertionError("nothing was sent")

    with pytest.raises(ProblemError) as sending:
        await new_number_papers.send_papers(tenant_id, engine="pipecat", audit=_audit)
    assert sending.value.code == "account_closed"


async def test_no_trial_is_opened_for_it() -> None:
    tenant_id = await _closed_account()
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, email, role, created_at, updated_at) "
                "VALUES (:id, :e, 'operator', now(), now())"
            ),
            {"id": admin_id, "e": f"{admin_id}@example.com"},
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/trial",
            headers={
                "Authorization": f"Bearer dev:admin:{admin_id}",
                "X-Confirm-Action": start_trial_confirmation(tenant_id, 7),
            },
            json={"days": 7, "reason": "they came back", "free_minutes": 15},
        )
    assert answer.status_code == 409, answer.text
    assert answer.json()["type"].endswith("account_closed")
    async with tenant_session(tenant_id) as session:
        assert await read_trial(session, tenant_id=tenant_id) is None


async def test_it_leaves_the_list_of_accounts_waiting_on_us() -> None:
    tenant_id = await _closed_account()
    async with admin_session() as directory:
        assert tenant_id not in {row.tenant_id for row in await held_tenants(directory)}
    async with tenant_session(tenant_id) as session:
        await closure.restore_account(session, tenant_id=tenant_id)
    async with admin_session() as directory:
        assert tenant_id in {row.tenant_id for row in await held_tenants(directory)}
