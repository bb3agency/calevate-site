"""After-call audit, 9 Dec 2026."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.integrations import events, feed
from sqlalchemy import text
from tests.api_security_test import _make_tenant


async def _agent(session: Any, tenant_id: uuid.UUID, name: str) -> uuid.UUID:
    agent_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO agents (id, tenant_id, name, direction, disclosure_line, "
            "ai_disclosure_line, recording_notice_line, caller_memory_notice_line, status, "
            "engine, created_at, updated_at) VALUES (:id, :tid, :name, 'outbound', "
            "'Idi AI assistant.', 'Idi AI assistant.', 'This call is being recorded.', 'I "
            "keep a short note of what you ask about.', 'live', 'fake', now(), now())"
        ),
        {"id": agent_id, "tid": tenant_id, "name": name},
    )
    return agent_id


async def _lead(
    session: Any, tenant_id: uuid.UUID, agent_id: uuid.UUID, phone: str, age: str
) -> uuid.UUID:
    lead_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
            "created_at, updated_at) VALUES (:id, :tid, :aid, :phone, 'campaign', "
            "'new', now(), now() - CAST(:age AS interval))"
        ),
        {"id": lead_id, "tid": tenant_id, "aid": agent_id, "phone": phone, "age": age},
    )
    return lead_id


async def _refused_dial(
    *, campaign_agent_has_lead: bool
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, list[Any], list[Any], list[Any]]:
    """The same person is a lead of agent B; agent A's campaign is refused a dial to them."""
    tenant_id, _, _ = await _make_tenant()
    phone = f"+9197{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        agent_a = await _agent(session, tenant_id, "Sales")
        agent_b = await _agent(session, tenant_id, "Support")
        lead_a = (
            await _lead(session, tenant_id, agent_a, phone, "2 days")
            if campaign_agent_has_lead
            else None
        )
        await _lead(session, tenant_id, agent_b, phone, "1 hour")
        campaign_id, contact_id = uuid7(), uuid7()
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status) "
                "VALUES (:id, :t, :a, 'Renewals', 'service', 'running')"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_a},
        )
        await session.execute(
            text(
                "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164) "
                "VALUES (:id, :t, :c, :phone)"
            ),
            {"id": contact_id, "t": tenant_id, "c": campaign_id, "phone": phone},
        )
        await events.emit_dial_refused(
            session, contact_id=contact_id, rule="dnc", deferred=False, opens_at=None
        )
    async with tenant_session(tenant_id) as session:
        everything: list[Any] = []
        for _ in range(100):
            everything = await feed.list_events(session)
            if everything:
                break
            await asyncio.sleep(0.1)
        bound_a = await feed.list_events(session, agents=[agent_a])
        bound_b = await feed.list_events(session, agents=[agent_b])
    refused = [e for e in everything if e.event == events.CALL_NOT_CONNECTED_EVENT]
    return agent_a, agent_b, lead_a, refused, bound_a, bound_b


async def test_a_refused_campaign_dial_names_the_campaign_agents_lead() -> None:
    _a, _b, lead_a, refused, bound_a, bound_b = await _refused_dial(campaign_agent_has_lead=True)
    assert len(refused) == 1
    assert refused[0].data["lead_id"] == str(lead_a)
    assert [e.id for e in bound_a] == [refused[0].id]
    assert bound_b == []


async def test_a_key_bound_to_another_agent_never_reads_a_campaigns_refused_dial() -> None:
    """Agent A has no lead for the person, so the event names B's; it is still A's
    campaign's event, for A's keys only."""
    _a, _b, _lead_a, refused, bound_a, bound_b = await _refused_dial(campaign_agent_has_lead=False)
    assert len(refused) == 1
    assert [e.id for e in bound_a] == [refused[0].id]
    assert bound_b == []
