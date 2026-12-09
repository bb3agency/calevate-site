"""A number the account has held with us never reaches every caller's calls.

A held number is the `to_e164` of every inbound call it answered and the `from_e164` of every
call placed from it, so matching it on either side reaches every caller at once. A current
one is refused at intake (D-1103); a released one may belong to a person now, so it is
accepted and matched only where it was the other party of the call: the calls that person
made to the business, or that the business placed to them. The re-file for late records
never files for the business's own line.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.compliance.deletion import refile_erasure_for_late_records, request_erasure
from apps.api.compliance.export import build_subject_export
from apps.api.db.session import tenant_session
from apps.workers.retention import REDACTED_MARK, execute_deletion_request
from sqlalchemy import text
from tests.deletion_request_test import _tenant
from tests.forwarding_fixtures import give_calevate_number, random_mobile

pytestmark = pytest.mark.rls


async def _released_number(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    number_id, e164 = await give_calevate_number(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET released_at = now(), agent_id = NULL WHERE id = :n"),
            {"n": number_id},
        )
    return e164


async def _call(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    direction: str,
    from_e164: str,
    to_e164: str,
    started: datetime | None = None,
) -> uuid.UUID:
    call_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, to_e164, started_at, summary, created_at, updated_at) VALUES "
                "(:id, :t, :a, :e, :d, 'completed', :f, :to, :s, 'Booked a visit', :s, now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{call_id.hex[:10]}",
                "d": direction,
                "f": from_e164,
                "to": to_e164,
                "s": started or datetime.now(UTC),
            },
        )
        await session.execute(
            text(
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                "text_redacted, created_at, updated_at) VALUES (:i, :t, :c, 0, 'caller', "
                "'I want a visit', 'I want a visit', now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": call_id},
        )
    return call_id


async def _erase(tenant_id: uuid.UUID, phone: str) -> None:
    async with tenant_session(tenant_id) as session:
        made = await request_erasure(session, tenant_id=tenant_id, phone_e164=phone)
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(made.id)})


async def _turn(tenant_id: uuid.UUID, call_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return str(
            (
                await session.execute(
                    text("SELECT text FROM transcript_turns WHERE call_id = :c"), {"c": call_id}
                )
            ).scalar_one()
        )


async def test_erasing_a_released_number_reaches_only_its_own_calls_not_every_caller() -> None:
    """FAILS IF: an erasure of a number the account once held empties the calls other callers
    made to it, or misses the calls where it was the person on the other end."""
    tenant_id, agent_id, _slug, _token = await _tenant()
    released = await _released_number(tenant_id, agent_id)
    caller = random_mobile()
    callers_call = await _call(
        tenant_id, agent_id, direction="inbound", from_e164=caller, to_e164=released
    )
    placed_from = await _call(
        tenant_id, agent_id, direction="outbound", from_e164=released, to_e164=caller
    )
    # The number's new holder calls the business, and the business calls them back.
    theirs_in = await _call(
        tenant_id, agent_id, direction="inbound", from_e164=released, to_e164="+911140000000"
    )
    theirs_out = await _call(
        tenant_id, agent_id, direction="outbound", from_e164="+911140000000", to_e164=released
    )

    await _erase(tenant_id, released)

    assert await _turn(tenant_id, callers_call) == "I want a visit"
    assert await _turn(tenant_id, placed_from) == "I want a visit"
    assert await _turn(tenant_id, theirs_in) == REDACTED_MARK
    assert await _turn(tenant_id, theirs_out) == REDACTED_MARK


async def test_an_export_of_a_released_number_holds_only_its_own_calls() -> None:
    tenant_id, agent_id, _slug, _token = await _tenant()
    released = await _released_number(tenant_id, agent_id)
    caller = random_mobile()
    await _call(tenant_id, agent_id, direction="inbound", from_e164=caller, to_e164=released)
    theirs = await _call(
        tenant_id, agent_id, direction="inbound", from_e164=released, to_e164="+911140000000"
    )
    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=released)
    assert [c["call_id"] for c in document["calls"]] == [str(theirs)]


async def test_a_late_call_never_refiles_an_erasure_of_the_business_line() -> None:
    """FAILS IF: an erasure of the account's own held number, completed while a call to it was
    under way (filed before such erasures were refused), is filed again for that call."""
    tenant_id, agent_id, _slug, _token = await _tenant()
    _number_id, held = await give_calevate_number(tenant_id, agent_id)
    caller = random_mobile()
    in_flight = await _call(
        tenant_id,
        agent_id,
        direction="inbound",
        from_e164=caller,
        to_e164=held,
        started=datetime.now(UTC) - timedelta(minutes=5),
    )
    await _erase(tenant_id, held)

    async with tenant_session(tenant_id) as session:
        refiled = await refile_erasure_for_late_records(
            session, tenant_id=tenant_id, call_id=in_flight, phones=(caller, held)
        )
        open_requests = (
            await session.execute(
                text("SELECT count(*) FROM deletion_requests WHERE completed_at IS NULL")
            )
        ).scalar_one()
    assert refiled is None
    assert open_requests == 0
