"""An erasure that completed while a forwarded call was in flight (D-310 with D-746).

A forward that showed the business's own published number carries that number in
`calls.from_e164`; the caller is named only by the call-back number the pipeline files as
the call's lead (`execute_deletion_request` reaches the call through `lead_id` for exactly
this reason). If that caller's erasure completes mid-call, the lead the pipeline then writes
under their number must re-file the erasure, as a late record for any other call does.
"""

from __future__ import annotations

import uuid

from apps.api.compliance.deletion import refile_erasure_for_late_records, request_erasure
from apps.api.compliance.export import subject_ref
from apps.api.db.session import tenant_session
from apps.workers.retention import execute_deletion_request
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

BUSINESS = "+914040000000"


def _phone() -> str:
    return f"+9198123{uuid.uuid4().int % 100000:05d}"


async def _tenant() -> tuple[uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Sri Clinic Front Desk",
        slug=f"fwd-erase-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return created["id"], created["agent_id"]


async def _forwarded_call_in_flight(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID:
    call_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, to_e164, caller_id_hidden, started_at, created_at, updated_at) "
                "VALUES (:id, :t, :a, :e, 'inbound', 'in_progress', :biz, '+911140000000', "
                "true, now(), now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"x_{call_id.hex}",
                "biz": BUSINESS,
            },
        )
    return call_id


async def _erase(tenant_id: uuid.UUID, phone: str) -> None:
    async with tenant_session(tenant_id) as session:
        made = await request_erasure(session, tenant_id=tenant_id, phone_e164=phone)
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(made.id)})


async def _file_lead(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, call_id: uuid.UUID, phone: str
) -> None:
    """What the pipeline's lead step writes once the call has ended."""
    lead_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
                "data, schema_version, call_count, created_at, updated_at) VALUES "
                "(:id, :t, :a, :p, 'Ravi', 'inbound_call', 'new', '{}'::jsonb, 1, 1, now(), now())"
            ),
            {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone},
        )
        await session.execute(
            text("UPDATE calls SET lead_id = :l WHERE id = :c"), {"l": lead_id, "c": call_id}
        )


async def _open_subjects(tenant_id: uuid.UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        return [
            str(row[0])
            for row in (
                await session.execute(
                    text("SELECT subject_ref FROM deletion_requests WHERE completed_at IS NULL")
                )
            ).all()
        ]


async def test_the_lead_a_forwarded_call_files_late_re_files_its_callers_erasure() -> None:
    tenant_id, agent_id = await _tenant()
    caller = _phone()
    call_id = await _forwarded_call_in_flight(tenant_id, agent_id)
    await _erase(tenant_id, caller)
    await _file_lead(tenant_id, agent_id, call_id, caller)

    async with tenant_session(tenant_id) as session:
        refiled = await refile_erasure_for_late_records(
            session, tenant_id=tenant_id, call_id=call_id, phones=(BUSINESS, "+911140000000")
        )

    assert refiled is not None
    assert await _open_subjects(tenant_id) == [subject_ref(caller)]


async def test_a_forwarded_call_whose_caller_was_never_erased_files_nothing() -> None:
    tenant_id, agent_id = await _tenant()
    call_id = await _forwarded_call_in_flight(tenant_id, agent_id)
    await _file_lead(tenant_id, agent_id, call_id, _phone())

    async with tenant_session(tenant_id) as session:
        refiled = await refile_erasure_for_late_records(
            session, tenant_id=tenant_id, call_id=call_id, phones=(BUSINESS, "+911140000000")
        )

    assert refiled is None
    assert await _open_subjects(tenant_id) == []


async def test_erasing_the_business_number_leaves_the_forwarded_callers_conversation() -> None:
    tenant_id, agent_id = await _tenant()
    call_id = await _forwarded_call_in_flight(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                "text_redacted, created_at, updated_at) VALUES (:i, :t, :c, 0, 'caller', "
                "'naaku delivery kavali', 'naaku delivery kavali', now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": call_id},
        )

    await _erase(tenant_id, BUSINESS)

    async with tenant_session(tenant_id) as session:
        said = (
            await session.execute(
                text("SELECT text FROM transcript_turns WHERE call_id = :c"), {"c": call_id}
            )
        ).scalar()
    assert said == "naaku delivery kavali"
