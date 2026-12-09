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
from tests.pipeline_audit_test import _stub_storage as _stub_storage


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
        # Visible once every older transaction has ended (`feed.VISIBLE_SQL`).
        everything: list[Any] = []
        for _ in range(600):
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


async def test_a_paying_owners_test_call_makes_a_test_lead_and_no_repeat_caller() -> None:
    """A paid test call (D-859) is a test call everywhere else (`REAL_CALL_SQL`); the lead
    it files is a test-call lead, and the first real call after it is not a return."""
    from apps.api.engine import get_engine
    from apps.workers.pipeline import ingest_engine_event
    from tests.pipeline_audit_test import _run_pipeline
    from tests.smoke_pipeline_test import _seed_tenant

    agent_ref = f"fakeagent_paidtest_{uuid.uuid4().hex[:8]}"
    tenant_id, _agent_id = await _seed_tenant(agent_ref)
    caller = f"+9196{uuid.uuid4().int % 100000000:08d}"

    async def _call(paid_test: bool) -> tuple[str, uuid.UUID]:
        execution_id = f"exec_{uuid.uuid4().hex[:12]}"
        get_engine().seed_inbound_call(  # type: ignore[attr-defined]
            call_id=execution_id, agent_ref=agent_ref, from_e164=caller, to_e164="+911140000000"
        )
        await ingest_engine_event(
            {}, {"engine": "fake", "execution_id": execution_id, "engine_agent_ref": agent_ref}
        )
        async with tenant_session(tenant_id) as session:
            call_id = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "UPDATE calls SET paid_test_call = :paid "
                                "WHERE engine_call_id = :e RETURNING id"
                            ),
                            {"e": execution_id, "paid": paid_test},
                        )
                    ).scalar()
                )
            )
        await _run_pipeline(tenant_id, call_id, execution_id)
        return execution_id, call_id

    async def _lead() -> tuple[str, bool]:
        async with tenant_session(tenant_id) as session:
            row = (
                await session.execute(
                    text("SELECT source, is_repeat_caller FROM leads WHERE phone_e164 = :p"),
                    {"p": caller},
                )
            ).one()
        return str(row[0]), bool(row[1])

    await _call(paid_test=True)
    assert await _lead() == ("test_call", False)
    await _call(paid_test=False)
    assert await _lead() == ("inbound_call", False)


async def test_a_follow_ups_status_and_owner_steps_tell_the_clients_systems() -> None:
    """`lead.updated` for a lead a Follow-up's "Set stage" and "Assign" steps moved, as the
    lead page's own edit sends it; nothing for a step that changed nothing."""
    from apps.api.follow_ups import runner
    from tests.callback_dispatch_test import _dialable_tenant
    from tests.follow_ups_runs_test import _lead as _run_lead
    from tests.follow_ups_runs_test import _owner, _start
    from tests.follow_ups_support import publish

    tenant_id, agent_id = await _dialable_tenant()
    owner = await _owner(tenant_id)
    follow_up_id = await publish(
        tenant_id,
        steps=[
            {"id": "s1", "kind": "set_status", "status": "contacted", "next": "s2"},
            {"id": "s2", "kind": "assign", "user_id": str(owner), "next": "s3"},
            {"id": "s3", "kind": "set_status", "status": "contacted", "next": "s4"},
            {"id": "s4", "kind": "end"},
        ],
    )
    lead_id, _phone = await _run_lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    await runner.drive(tenant_id, run_id)
    async with tenant_session(tenant_id) as session:
        told = (
            (
                await session.execute(
                    text(
                        "SELECT data->>'status' FROM integration_events WHERE lead_id = :l "
                        "AND event_type = 'lead.updated' ORDER BY created_at, id"
                    ),
                    {"l": lead_id},
                )
            )
            .scalars()
            .all()
        )
    assert told == ["contacted", "contacted"]


async def test_a_call_that_only_fills_a_lead_tells_the_clients_systems_once() -> None:
    """A repeat caller whose stage the owner set (so no status move) and whose lead had no
    name: the call fills it, and `lead.updated` goes out once, not again on a re-run."""
    from apps.api.engine import get_engine
    from apps.workers.pipeline import ingest_engine_event
    from tests.pipeline_audit_test import _run_pipeline
    from tests.smoke_pipeline_test import _seed_tenant

    agent_ref = f"fakeagent_fill_{uuid.uuid4().hex[:8]}"
    tenant_id, agent_id = await _seed_tenant(agent_ref)
    caller = f"+9195{uuid.uuid4().int % 100000000:08d}"
    lead_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                "status_set_by, data, created_at, updated_at) VALUES (:id, :t, :a, :p, "
                "'webhook', 'interested', 'person', '{}'::jsonb, now(), now())"
            ),
            {"id": lead_id, "t": tenant_id, "a": agent_id, "p": caller},
        )
    execution_id = f"exec_{uuid.uuid4().hex[:12]}"
    get_engine().seed_inbound_call(  # type: ignore[attr-defined]
        call_id=execution_id, agent_ref=agent_ref, from_e164=caller, to_e164="+911140000000"
    )
    await ingest_engine_event(
        {}, {"engine": "fake", "execution_id": execution_id, "engine_agent_ref": agent_ref}
    )
    async with tenant_session(tenant_id) as session:
        call_id = uuid.UUID(
            str(
                (
                    await session.execute(
                        text("SELECT id FROM calls WHERE engine_call_id = :e"),
                        {"e": execution_id},
                    )
                ).scalar()
            )
        )

    async def _told() -> tuple[list[str], Any]:
        async with tenant_session(tenant_id) as session:
            events_ = (
                (
                    await session.execute(
                        text(
                            "SELECT event_type FROM integration_events WHERE lead_id = :l "
                            "AND event_type LIKE 'lead.%' "
                            "ORDER BY created_at, id"
                        ),
                        {"l": lead_id},
                    )
                )
                .scalars()
                .all()
            )
            lead = (
                await session.execute(
                    text("SELECT name, data, status FROM leads WHERE id = :l"), {"l": lead_id}
                )
            ).one()
        return [str(e) for e in events_], lead

    await _run_pipeline(tenant_id, call_id, execution_id)
    told, lead = await _told()
    assert lead[2] == "interested", "the owner's stage stood, so no status move told anyone"
    assert lead[0] is not None or lead[1], "the call filled something on the lead"
    assert told == ["lead.updated"]
    await _run_pipeline(tenant_id, call_id, execution_id)
    assert (await _told())[0] == ["lead.updated"]
