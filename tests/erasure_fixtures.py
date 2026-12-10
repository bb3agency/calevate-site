"""Rows an erasure test starts from: an account with one finished call, and a subject's
deletion request."""

from __future__ import annotations

import uuid

from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist


async def _tenant_with_a_call() -> tuple[uuid.UUID, uuid.UUID, str, str]:
    """An account holding one completed outbound call with a recording, a summary and a
    transcript line: `(tenant_id, call_id, phone, engine_call_id)`."""
    created = await create_org_with_receptionist(
        name="Erasure subject",
        slug=f"tea-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    call_id = uuid.uuid4()
    phone = f"+9198{uuid.uuid4().int % 100000000:08d}"
    engine_call_id = f"out_{uuid.uuid4()}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, to_e164, started_at, ended_at, duration_s, recording_url, summary, "
                "engine_payload_ref, created_at, updated_at) VALUES (:id, :t, :a, :e, "
                "'outbound', 'completed', '+911140000000', :phone, now(), now(), 61, "
                "'recordings/call.wav', 'Asked for a price', NULL, now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": created["agent_id"],
                "e": engine_call_id,
                "phone": phone,
            },
        )
        await session.execute(
            text(
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                "text_redacted, created_at, updated_at) VALUES (:i, :t, :c, 0, 'caller', "
                "'naa peru Ravi', 'naa peru Ravi', now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": call_id},
        )
    return tenant_id, call_id, phone, engine_call_id


async def _request(tenant_id: uuid.UUID, phone: str) -> uuid.UUID:
    """A subject's deletion request for everything held about `phone`."""
    async with tenant_session(tenant_id) as session:
        return uuid.UUID(
            str(
                (
                    await session.execute(
                        text(
                            "INSERT INTO deletion_requests (id, tenant_id, phone_e164, "
                            "subject_ref, scope, requested_at, created_at) VALUES "
                            "(gen_random_uuid(), :t, :p, :r, 'all', now(), now()) RETURNING id"
                        ),
                        {"t": tenant_id, "p": phone, "r": uuid.uuid4().hex},
                    )
                ).scalar_one()
            )
        )
