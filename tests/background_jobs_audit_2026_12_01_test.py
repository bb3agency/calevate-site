"""Background job reliability (audit wave 2, lane 8, 1 Dec 2026).

Each test fails on the tree before its fix.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb.reading import READ_KB_UPLOAD_JOB, queue_read
from apps.workers import interrupted_work
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.kb_read_copy_test import PRICE_PAGE, _pdf, _pdf_upload, _upload_row
from tests.kb_workflow_test import _tenant_with_published_agent

# --- 1. a queued reading is not settled before its job runs -----------------------------


async def _age_reading(tenant_id: UUID, upload_id: object, age: timedelta) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE kb_uploads SET updated_at = :at WHERE id = :id"),
            {"at": datetime.now(UTC) - age, "id": upload_id},
        )


async def _set_message(source_id: object, *, status: str, consumed: bool) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE outbox_messages SET status = :status, "
                "consumed_at = CASE WHEN :consumed THEN now() END "
                "WHERE job = :job AND payload ->> 'source_id' = :sid"
            ),
            {
                "status": status,
                "consumed": consumed,
                "job": READ_KB_UPLOAD_JOB,
                "sid": str(source_id),
            },
        )


async def test_a_reading_still_owed_by_the_outbox_is_not_settled_as_failed(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`read_kb_upload` is a bulk job: queued behind a backfill, it starts past the sweep's
    cutoff. Settled `failed` first, the unforced run then answered `already_failed`."""
    tenant_id, _agent = await _tenant_with_published_agent()
    waiting = await _pdf_upload(tenant_id, _pdf(PRICE_PAGE), name="Queued menu")
    async with tenant_session(tenant_id) as session:
        await queue_read(session, tenant_id=tenant_id, source_id=waiting["source_id"], force=False)
    await _age_reading(tenant_id, waiting["id"], timedelta(hours=1))

    async def _only(_now: datetime) -> list[UUID]:
        return [tenant_id]

    monkeypatch.setattr(interrupted_work, "tenants_with_recent_work", _only)

    # Pending, then published with no successful run: the outbox still owes the read.
    for status in ("pending", "published"):
        await _set_message(waiting["source_id"], status=status, consumed=False)
        outcome = await interrupted_work.end_interrupted_work({})
        assert outcome.endswith("readings=0"), status
        assert (await _upload_row(tenant_id, waiting["id"]))["read_state"] == "reading"

    # Dead-lettered: nothing will run it, so the row is settled.
    await _set_message(waiting["source_id"], status="failed", consumed=False)
    outcome = await interrupted_work.end_interrupted_work({})
    assert outcome.endswith("readings=1")
    assert (await _upload_row(tenant_id, waiting["id"]))["read_state"] in ("ready", "failed")
