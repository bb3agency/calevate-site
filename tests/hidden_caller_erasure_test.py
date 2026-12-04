"""Erasing a person finds what they said on a forwarded call that showed the business's own
number in place of theirs (D-746), whatever number the searchable copy was filed under."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.compliance.deletion import subject_ref
from apps.api.compliance.export import build_subject_export
from apps.api.crm.lead_chunks import discover_lead_chunks
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.insights.service_test import _tenant
from apps.api.retrieval import call_chunks
from apps.api.retrieval.caller_projections import store_chunks
from apps.workers import pipeline, retention
from apps.workers.retention import execute_deletion_request
from sqlalchemy import text
from tests.caller_chunk_erasure_test import CALLER_WORDS, QUESTION, _project, _seed_call
from tests.pipeline_audit_test import _completed_call, _run_pipeline, _stub_storage

_stub_storage = _stub_storage

#: The business's own line, which every one of its forwarded callers shows.
BUSINESS = "+919900011122"


async def _hidden_call(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, *, given: str, lead: bool = True
) -> uuid.UUID:
    call_id = await _seed_call(tenant_id, agent_id, ended_at=datetime.now(UTC))
    async with tenant_session(tenant_id) as session:
        lead_id = uuid7() if lead else None
        if lead:
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                    "data, created_at, updated_at) VALUES (:i, :t, :a, :p, 'inbound_call', "
                    "'new', '{}'::jsonb, now(), now())"
                ),
                {"i": lead_id, "t": tenant_id, "a": agent_id, "p": given},
            )
        await session.execute(
            text(
                "UPDATE calls SET from_e164 = :b, caller_id_hidden = true, lead_id = :l "
                "WHERE id = :c"
            ),
            {"b": BUSINESS, "l": lead_id, "c": call_id},
        )
        await session.execute(
            text(
                "INSERT INTO call_extractions (id, tenant_id, call_id, schema_version, data, "
                "valid, created_at, updated_at) VALUES (:i, :t, :c, 1, CAST(:d AS jsonb), true, "
                "now(), now())"
            ),
            {
                "i": uuid7(),
                "t": tenant_id,
                "c": call_id,
                "d": json.dumps({"other_number": f"0{given[3:8]} {given[8:]}"}),
            },
        )
    return call_id


async def _request(tenant_id: uuid.UUID, phone: str) -> uuid.UUID:
    request_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO deletion_requests (id, tenant_id, phone_e164, scope, requested_at, "
                "created_at) VALUES (:i, :t, :p, 'all', now(), now())"
            ),
            {"i": request_id, "t": tenant_id, "p": phone},
        )
    return request_id


async def _erase(tenant_id: uuid.UUID, phone: str) -> None:
    request_id = await _request(tenant_id, phone)
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(request_id)})


async def _findable(tenant_id: uuid.UUID) -> set[uuid.UUID]:
    """The calls a search for the sentence still reaches."""
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT DISTINCT call_id FROM caller_chunks "
                "WHERE tsv @@ plainto_tsquery('english', :q)"
            ),
            {"q": QUESTION},
        )
        return {uuid.UUID(str(r[0])) for r in rows.all()}


async def _said(tenant_id: uuid.UUID, call_id: uuid.UUID) -> bool:
    async with tenant_session(tenant_id) as session:
        return bool(
            (
                await session.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM transcript_turns WHERE call_id = :c "
                        "AND text = :words)"
                    ),
                    {"c": call_id, "words": CALLER_WORDS},
                )
            ).scalar()
        )


@pytest.mark.parametrize("held_by", ["lead", "lead_expired", "no_lead"])
async def test_erasing_the_person_reaches_the_call_filed_under_the_business(held_by: str) -> None:
    tenant_id, agent_id = await _tenant()
    person, other = "+919876540001", "+919876540002"
    theirs = await _hidden_call(tenant_id, agent_id, given=person, lead=held_by != "no_lead")
    neighbour = await _hidden_call(tenant_id, agent_id, given=other)
    await _project(tenant_id)
    assert await _findable(tenant_id) == {theirs, neighbour}
    if held_by == "lead_expired":
        # The lead's own retention removed its number while the transcript is still held.
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE leads SET phone_e164 = :anon WHERE phone_e164 = :p"),
                {"anon": f"{retention.ANONYMIZED_PHONE[:9]}aa11bb22cc33", "p": person},
            )

    async with tenant_session(tenant_id) as session:
        export = await build_subject_export(session, tenant_id=tenant_id, phone_e164=person)
    assert [c["call_id"] for c in export["calls"]] == [str(theirs)]

    await _erase(tenant_id, person)

    assert await _findable(tenant_id) == {neighbour}, "only this person's words are gone"
    assert not await _said(tenant_id, theirs)
    assert await _said(tenant_id, neighbour)


async def test_words_read_just_before_an_erasure_are_not_indexed_just_after_it() -> None:
    """The index is written from text read a moment earlier. An erasure finishing in between
    left a searchable copy with nothing that would ever take it away."""
    tenant_id, agent_id = await _tenant()
    person = "+919876540003"
    await _hidden_call(tenant_id, agent_id, given=person)
    request_id = await _request(tenant_id, person)
    async with tenant_session(tenant_id) as session:
        chunks = await call_chunks.discover_turns(session, 10)
        assert chunks
        erasing = asyncio.create_task(
            execute_deletion_request(
                {}, {"tenant_id": str(tenant_id), "request_id": str(request_id)}
            )
        )
        await asyncio.sleep(2)
        await store_chunks(
            session, tenant_id=tenant_id, projection=call_chunks.TURN_PROJECTION, chunks=chunks
        )
    await erasing
    assert await _findable(tenant_id) == set()


async def test_a_lead_read_just_before_an_erasure_is_held_too() -> None:
    tenant_id, agent_id = await _tenant()
    lead_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
                "created_at, updated_at) VALUES (:i, :t, :a, '+919876540004', 'inbound_call', "
                """'new', '{"preferred_time": "weekend mornings"}'::jsonb, now(), now())"""
            ),
            {"i": lead_id, "t": tenant_id, "a": agent_id},
        )
    async with tenant_session(tenant_id) as session:
        found = await discover_lead_chunks(session, 10)
        assert [c.subject_id for c in found] == [lead_id], (
            "a lead a form sent names no capture list version, and is still indexed"
        )
        async with tenant_session(tenant_id) as erasure:
            await erasure.execute(text("SET LOCAL lock_timeout = '300ms'"))
            with pytest.raises(Exception, match="lock timeout"):
                await erasure.execute(
                    text("UPDATE leads SET data = '{}'::jsonb WHERE id = :l"), {"l": lead_id}
                )


async def test_a_replaced_transcript_takes_its_old_windows_out_of_the_search() -> None:
    tenant_id, agent_id = await _tenant()
    call_id = await _seed_call(tenant_id, agent_id, ended_at=datetime.now(UTC))
    await _project(tenant_id)
    async with tenant_session(tenant_id) as session:
        # The first line of the fuller transcript is wordless, so every window starts later.
        await session.execute(
            text(
                "UPDATE transcript_turns SET idx = idx + 10, text = 'Tell me about parking', "
                "text_redacted = 'Tell me about parking', updated_at = now() WHERE call_id = :c"
            ),
            {"c": call_id},
        )
        await session.execute(
            text("UPDATE calls SET summary = NULL, updated_at = clock_timestamp() WHERE id = :c"),
            {"c": call_id},
        )
    await _project(tenant_id)
    async with tenant_session(tenant_id) as session:
        waiting = (
            await session.execute(
                text(
                    "SELECT count(*) FROM caller_chunks WHERE call_id = :c "
                    "AND subject_kind = 'call_turn' AND embed_state = 'pending'"
                ),
                {"c": call_id},
            )
        ).scalar_one()
    assert waiting == 1, "the old window would be claimed for a vector on every tick"


async def test_a_hidden_callers_late_records_are_erased_again() -> None:
    """The person was erased while their forwarded call was under way."""
    person = "+919876540005"
    tenant_id, execution_id, call_id = await _completed_call("hiddenlate", caller=BUSINESS)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO forwarded_lines (id, tenant_id, e164, line_kind, carrier, mode, "
                "ring_seconds, attested_at) VALUES (:i, :t, :e, 'mobile', 'airtel', "
                "'conditional', 20, now())"
            ),
            {"i": uuid7(), "t": tenant_id, "e": BUSINESS},
        )
        await session.execute(
            text(
                "INSERT INTO deletion_requests (id, tenant_id, phone_e164, subject_ref, scope, "
                "requested_at, completed_at, created_at) VALUES (:i, :t, NULL, :r, 'all', now(), "
                ":done, now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "r": subject_ref(person),
                "done": datetime.now(UTC) + timedelta(minutes=1),
            },
        )
    with pytest.MonkeyPatch.context() as patch:

        async def _gives_number(*_a: object, **_kw: object) -> object:
            return pipeline.ExtractionOutput(
                data={"other_number": person}, summary="They asked about parking."
            )

        patch.setattr(pipeline, "extract_call", _gives_number)
        await _run_pipeline(tenant_id, call_id, execution_id)
    async with tenant_session(tenant_id) as session:
        refiled = (
            await session.execute(
                text("SELECT phone_e164 FROM deletion_requests WHERE completed_at IS NULL")
            )
        ).scalars()
        assert list(refiled) == [person]
