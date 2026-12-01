"""A caller's erasure reaches the owner alerts the gate recorded (`notification_deliveries`).

A phone alert's title is the bell's sentence and names the caller ("A call from <name>
failed"), and an alert held for quiet hours is sent by `release_held_alerts` later. Before
the erasure reached this table, both survived the certificate: the name on file, and a held
alert that would still go out naming the person.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.compliance.deletion import request_erasure
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.workers.retention import REDACTED_MARK, execute_deletion_request
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

pytestmark = pytest.mark.anyio

NAME = "Venkata Ramana"


def _phone() -> str:
    return f"+9198763{uuid.uuid4().int % 100000:05d}"


async def _tenant() -> tuple[uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Alert Erasure Shop",
        slug=f"alerterase-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return created["id"], created["agent_id"]


async def _lead_and_call(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, phone: str
) -> tuple[uuid.UUID, uuid.UUID]:
    lead_id, call_id = uuid7(), uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status) "
                "VALUES (:i, :t, :a, :p, :n, 'inbound_call', 'hot')"
            ),
            {"i": lead_id, "t": tenant_id, "a": agent_id, "p": phone, "n": NAME},
        )
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, lead_id, created_at, updated_at) VALUES (:i, :t, :a, :e, 'inbound', "
                "'failed', :p, :l, now(), now())"
            ),
            {
                "i": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{call_id.hex}",
                "p": phone,
                "l": lead_id,
            },
        )
    return lead_id, call_id


async def _delivery(
    tenant_id: uuid.UUID,
    *,
    channel: str,
    key: str,
    state: str,
    title: str,
    href: str | None = None,
    ref: dict[str, object] | None = None,
) -> uuid.UUID:
    delivery_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO notification_deliveries (id, tenant_id, kind, channel, dedupe_key, "
                "state, title, href, ref, due_at, created_at, updated_at) VALUES (:i, :t, "
                "'hot_lead', :ch, :k, :s, :title, :href, CAST(:ref AS jsonb), :due, now(), now())"
            ),
            {
                "i": delivery_id,
                "t": tenant_id,
                "ch": channel,
                "k": key,
                "s": state,
                "title": title,
                "href": href,
                "ref": None if ref is None else json.dumps(ref),
                "due": datetime.now(UTC) - timedelta(minutes=1) if state == "held" else None,
            },
        )
    return delivery_id


async def _rows(tenant_id: uuid.UUID) -> dict[uuid.UUID, dict[str, object]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            (
                await session.execute(
                    text("SELECT id, state, title, detail, href, ref FROM notification_deliveries")
                )
            )
            .mappings()
            .all()
        )
    return {row["id"]: dict(row) for row in rows}


async def _erase(tenant_id: uuid.UUID, phone: str) -> None:
    async with tenant_session(tenant_id) as session:
        record = await request_erasure(session, tenant_id=tenant_id, phone_e164=phone)
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(record.id)})


async def test_the_erasure_removes_the_callers_name_and_their_waiting_alerts() -> None:
    tenant_id, agent_id = await _tenant()
    phone = _phone()
    lead_id, call_id = await _lead_and_call(tenant_id, agent_id, phone)
    other_lead, other_call = await _lead_and_call(tenant_id, agent_id, _phone())

    sent_phone = await _delivery(
        tenant_id,
        channel="phone",
        key=f"phone:call_failed:{call_id}",
        state="sent",
        title=f"A call from {NAME} failed",
        href=f"/calls/{call_id}",
    )
    held_phone = await _delivery(
        tenant_id,
        channel="phone",
        key=f"phone:lead_hot:{lead_id}",
        state="held",
        title=f"{NAME} reached your goal",
        href=f"/leads/{lead_id}",
    )
    held_whatsapp = await _delivery(
        tenant_id,
        channel="whatsapp",
        key=f"hot-lead-whatsapp:{lead_id}:{call_id}",
        state="held",
        title="New hot lead",
        ref={"lead_id": str(lead_id), "call_id": str(call_id), "triggers": ["hot"]},
    )
    neighbour = await _delivery(
        tenant_id,
        channel="phone",
        key=f"phone:lead_hot:{other_lead}",
        state="held",
        title="Someone else reached your goal",
        ref={"lead_id": str(other_lead), "call_id": str(other_call)},
    )

    await _erase(tenant_id, phone)

    rows = await _rows(tenant_id)
    assert NAME not in json.dumps(list(rows.values()), default=str)
    assert held_phone not in rows and held_whatsapp not in rows, (
        "a held alert would be sent naming the erased caller when quiet hours end"
    )
    sent = rows[sent_phone]
    assert sent["state"] == "sent", "the gate's record that it went stays"
    assert sent["title"] == REDACTED_MARK
    assert sent["href"] is None and sent["ref"] is None and sent["detail"] is None
    untouched = rows[neighbour]
    assert untouched["state"] == "held" and untouched["title"] == "Someone else reached your goal"
