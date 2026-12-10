"""A number an engine holds is presented, and answered, only on that engine (D-678, D-1097).

Each engine dials on its own account, so `phone_numbers.provider` records which one holds a
number (`calevate_shared.carrier.ENGINE_NUMBER_PROVIDER`); the dial gate and the campaign
number picker present a number only when it is recorded under the engine in use, and the admin
record route takes an engine-held provider only while that engine can be reached.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.agents.service import (
    CAMPAIGN_NUMBER_UNAVAILABLE_CODE,
    NUMBER_INBOUND_ONLY_REASON,
    NUMBER_INBOUND_ONLY_RULE,
    NUMBER_NOT_ON_CARRIER_REASON,
    NUMBER_NOT_ON_CARRIER_RULE,
    agent_outbound_numbers,
    resolve_caller_id,
)
from apps.api.campaigns.service import LaunchBlocker, number_dial_refusal
from apps.api.compliance.service import check_dispatch
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.conftest import arm_agent_for_outbound
from tests.dlt_admin_routes_test import NUMBERS, _client, _e164, _make_admin, _tenant
from tests.outbound_registration_gate_test import _daytime, _tenant_agent  # noqa: F401

pytestmark = [pytest.mark.rls]


async def _number(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    provider: str | None,
    direction: str = "both",
    dlt_status: str = "registered",
) -> str:
    e164 = f"+9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, dlt_status, "
                "provider, direction, created_at, updated_at) VALUES (:id, :tid, :aid, :e, "
                "'140', :dlt, :prov, :dir, now(), now())"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": agent_id,
                "e": e164,
                "prov": provider,
                "dir": direction,
                "dlt": dlt_status,
            },
        )
    return e164


async def _number_id(tenant_id: uuid.UUID, e164: str) -> uuid.UUID:
    async with tenant_session(tenant_id) as session:
        return uuid.UUID(
            str(
                (
                    await session.execute(
                        text("SELECT id FROM phone_numbers WHERE e164 = :e"), {"e": e164}
                    )
                ).scalar_one()
            )
        )


@pytest.fixture
def on_bolna(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "engine", "bolna")


# --- the column ------------------------------------------------------------------


async def test_the_column_admits_an_engine_and_still_refuses_a_free_text_provider() -> None:
    tenant_id, agent_id = await _tenant_agent()
    await _number(tenant_id, agent_id, provider="bolna")
    with pytest.raises(IntegrityError):
        await _number(tenant_id, agent_id, provider="exotel")


# --- the dial gate ----------------------------------------------------------------


async def test_on_bolna_a_registered_bolna_number_is_presented(on_bolna: None) -> None:
    tenant_id, agent_id = await _tenant_agent()
    e164 = await _number(tenant_id, agent_id, provider="bolna")
    async with tenant_session(tenant_id) as session:
        assert await resolve_caller_id(session, agent_id=agent_id) == e164


async def test_on_bolna_a_number_not_recorded_there_is_refused(on_bolna: None) -> None:
    tenant_id, agent_id = await _tenant_agent()
    await _number(tenant_id, agent_id, provider="plivo")
    await _number(tenant_id, agent_id, provider=None)
    async with tenant_session(tenant_id) as session:
        assert await agent_outbound_numbers(session, agent_id=agent_id) == []
        assert await resolve_caller_id(session, agent_id=agent_id) is None


async def test_on_bolna_a_number_never_registered_on_dlt_is_presented(
    on_bolna: None,
) -> None:
    """D-793: every number is inserted `pending` and no client registers on DLT (D-692), so
    the caller id cannot depend on `dlt_status`."""
    tenant_id, agent_id = await _tenant_agent()
    e164 = await _number(tenant_id, agent_id, provider="bolna", dlt_status="pending")
    async with tenant_session(tenant_id) as session:
        assert await resolve_caller_id(session, agent_id=agent_id) == e164


async def test_on_bolna_only_an_outgoing_number_held_there_is_presented(
    on_bolna: None,
) -> None:
    tenant_id, agent_id = await _tenant_agent()
    await _number(tenant_id, agent_id, provider="bolna", direction="inbound")
    await _number(tenant_id, agent_id, provider="plivo", dlt_status="pending")
    await _number(tenant_id, agent_id, provider=None, dlt_status="pending")
    outgoing = await _number(
        tenant_id, agent_id, provider="bolna", direction="outbound", dlt_status="pending"
    )
    async with tenant_session(tenant_id) as session:
        assert await resolve_caller_id(session, agent_id=agent_id) == outgoing


async def test_on_bolna_a_campaign_number_set_up_for_incoming_calls_is_refused(
    on_bolna: None,
) -> None:
    tenant_id, agent_id = await _tenant_agent()
    await _number(tenant_id, agent_id, provider="bolna", dlt_status="pending")
    inbound = await _number(tenant_id, agent_id, provider="bolna", direction="inbound")
    number_id = await _number_id(tenant_id, inbound)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await resolve_caller_id(session, agent_id=agent_id, number_id=number_id)
    assert refused.value.code == CAMPAIGN_NUMBER_UNAVAILABLE_CODE


async def test_on_bolna_a_number_bought_for_incoming_calls_is_refused(
    on_bolna: None,
) -> None:
    tenant_id, agent_id = await _tenant_agent()
    await _number(tenant_id, agent_id, provider="bolna", direction="inbound")
    async with tenant_session(tenant_id) as session:
        assert await agent_outbound_numbers(session, agent_id=agent_id) == []
        assert await resolve_caller_id(session, agent_id=agent_id) is None


def test_the_campaign_gate_names_why_a_number_cannot_dial_on_bolna(on_bolna: None) -> None:
    """`number_dial_refusal` backs the campaign launch gate and the number picker."""
    assert number_dial_refusal("bolna", "both") is None
    assert number_dial_refusal("bolna", "outbound") is None
    assert number_dial_refusal("plivo", "both") == LaunchBlocker(
        NUMBER_NOT_ON_CARRIER_RULE, NUMBER_NOT_ON_CARRIER_REASON
    )
    assert number_dial_refusal(None, "both") == LaunchBlocker(
        NUMBER_NOT_ON_CARRIER_RULE, NUMBER_NOT_ON_CARRIER_REASON
    )
    assert number_dial_refusal("bolna", "inbound") == LaunchBlocker(
        NUMBER_INBOUND_ONLY_RULE, NUMBER_INBOUND_ONLY_REASON
    )


def test_the_campaign_gate_admits_any_number_on_an_engine_without_a_carrier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "fake")
    assert number_dial_refusal("plivo", "inbound") is None


async def test_check_dispatch_admits_an_armed_agent_on_bolna(on_bolna: None) -> None:
    tenant_id, agent_id = await _tenant_agent()
    await arm_agent_for_outbound(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        decision = await check_dispatch(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164="+919000012345"
        )
        provider = (
            await session.execute(
                text("SELECT provider FROM phone_numbers WHERE agent_id = :a"), {"a": agent_id}
            )
        ).scalar_one()
    assert provider == "bolna"
    assert decision.allowed, decision.rule


async def test_another_tenants_bolna_number_is_zero_rows(on_bolna: None) -> None:
    a_tenant, a_agent = await _tenant_agent()
    await _number(a_tenant, a_agent, provider="bolna")
    b_tenant, _b_agent = await _tenant_agent()
    async with tenant_session(b_tenant) as session:
        seen = (
            await session.execute(
                text("SELECT count(*) FROM phone_numbers WHERE agent_id = :a"), {"a": a_agent}
            )
        ).scalar_one()
        candidates = await agent_outbound_numbers(session, agent_id=a_agent)
    assert seen == 0
    assert candidates == []


# --- the admin record route -----------------------------------------------------------


async def test_the_record_route_refuses_a_provider_whose_engine_cannot_be_reached() -> None:
    tenant_id, _slug = await _tenant()
    token = await _make_admin()
    # The record route is step-up confirmed (D-731), bound to the client.
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Confirm-Action": f"provision_number:{tenant_id}",
    }
    body = {"e164": _e164("140"), "series": "140", "provider": "bolna", "direction": "both"}
    async with _client() as http:
        refused = await http.post(NUMBERS.format(tenant_id=tenant_id), json=body, headers=headers)
    assert refused.status_code == 422
    assert refused.json()["type"].endswith("/number_provider_not_on_this_engine")
