"""`scripts/reredact_transcripts`: stored lines shown as today's redaction writes them."""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.workers.retention import REDACTED_MARK
from scripts import reredact_transcripts
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

SAID = "నా నంబర్ తొమ్మిది ఎనిమిది ఏడు ఆరు ఐదు నాలుగు మూడు రెండు ఒకటి సున్నా"
ENGLISH = "My number is nine eight seven six five four three two one zero"


async def _a_call(lines: list[tuple[str, str, str | None]]) -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Old Calls",
        slug=f"redact-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant, agent, call = UUID(str(created["id"])), UUID(str(created["agent_id"])), uuid7()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "created_at, updated_at) VALUES (:c, :t, :a, :e, 'inbound', 'completed', now(), "
                "now())"
            ),
            {"c": call, "t": tenant, "a": agent, "e": f"exec_{uuid.uuid4().hex}"},
        )
        for index, (said, shown, english) in enumerate(lines):
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                    "text_redacted, text_en, created_at, updated_at) VALUES (:i, :t, :c, :n, "
                    "'caller', :said, :shown, :en, now(), now())"
                ),
                {
                    "i": uuid7(),
                    "t": tenant,
                    "c": call,
                    "n": index,
                    "said": said,
                    "shown": shown,
                    "en": english,
                },
            )
    return tenant, call


async def _lines(tenant: UUID, call: UUID) -> list[tuple[str, str, str | None]]:
    async with tenant_session(tenant) as session:
        rows = await session.execute(
            text(
                "SELECT text, text_redacted, text_en FROM transcript_turns WHERE call_id = :c "
                "ORDER BY idx"
            ),
            {"c": call},
        )
        return [(row[0], row[1], row[2]) for row in rows]


async def test_a_number_shown_in_an_old_transcript_is_hidden_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ordinary = ("సరే అండి", "సరే అండి", None)
    emptied = (REDACTED_MARK, REDACTED_MARK, None)
    tenant, call = await _a_call([(SAID, SAID, ENGLISH), ordinary, emptied])
    monkeypatch.setattr(reredact_transcripts, "BATCH", 1)
    assert await reredact_transcripts.run(apply=False, only_tenant=tenant) == 1
    assert (await _lines(tenant, call))[0] == (SAID, SAID, ENGLISH)
    assert await reredact_transcripts.run(apply=True, only_tenant=tenant) == 1
    assert await reredact_transcripts.run(apply=True, only_tenant=tenant) == 0
    first, *rest = await _lines(tenant, call)
    assert first == (SAID, "నా నంబర్ [phone ••10]", "My number is [phone ••10]")
    assert rest == [ordinary, emptied]


def test_the_command_reads_only_unless_told() -> None:
    assert reredact_transcripts.build_parser().parse_args([]).apply is False
