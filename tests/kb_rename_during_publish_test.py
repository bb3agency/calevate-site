"""A rename that lands while a publish is under way leaves one live version.

`publish_source` reads the source's name before it takes the knowledge lock, and
`store.rename_source` does not wait for that lock. The archive of the previous version must
match the name the rows carry when it runs, or the old version stays live beside the new one
and both answer calls.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.db.session import tenant_session
from apps.api.kb import service as kb_service
from apps.api.kb import store as kb_store
from sqlalchemy import text
from tests.kb_publish_atomicity_test import _publish_new_version, _submit_and_approve
from tests.kb_workflow_test import _tenant_with_published_agent


@pytest.mark.asyncio
async def test_rename_during_publish_archives_the_previous_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _tenant_with_published_agent()
    tenant_id = uuid.UUID(str(tenant_id))
    first = await _publish_new_version(tenant_id, agent_id, "Room tariff", "Rooms are 2000.")
    second = await _submit_and_approve(tenant_id, agent_id, "Room tariff", "Rooms are 2500.")

    real_lock = kb_service.lock_tenant_knowledge
    renamed: list[bool] = []

    async def lock_then_rename(session: Any, *, tenant_id: uuid.UUID) -> None:
        await real_lock(session, tenant_id=tenant_id)
        if not renamed:
            renamed.append(True)
            async with tenant_session(tenant_id) as other:
                await kb_store.rename_source(
                    other, tenant_id=tenant_id, source_id=first, name="Tariffs"
                )

    monkeypatch.setattr(kb_service, "lock_tenant_knowledge", lock_then_rename)
    async with tenant_session(tenant_id) as session:
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=second)
    assert renamed

    async with tenant_session(tenant_id) as session:
        live = (
            await session.execute(
                text("SELECT id, name FROM kb_sources WHERE is_active ORDER BY version")
            )
        ).all()
        chunks = (
            await session.execute(
                text("SELECT DISTINCT source_id FROM kb_chunks WHERE is_active"),
            )
        ).scalars()
        live_chunk_sources = set(chunks)
    assert [(row.id, row.name) for row in live] == [(second, "Tariffs")]
    assert first not in live_chunk_sources
