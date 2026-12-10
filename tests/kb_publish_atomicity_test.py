"""What a knowledge publish leaves when two run at once or the source vanishes under it.

Every publish runs under the tenant's knowledge lock (`kb/service.lock_tenant_knowledge`),
so two publishes of one named source leave exactly one version live, two publishes of
different sources both land in the agents' prompts, and a version the retention sweep
deleted mid-publish is refused rather than reported live (D-380). And nothing a client typed
reaches a log line (hard rule 6).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.kb import service as kb_service
from sqlalchemy import text
from tests.kb_workflow_test import _tenant_with_published_agent


async def _submit_and_approve(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str, body: str
) -> uuid.UUID:
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session, tenant_id=tenant_id, name=name, body=body
        )
        await kb_service.approve_source(session, source_id=submitted["id"], approved_by=None)
    return uuid.UUID(str(submitted["id"]))


async def _publish(tenant_id: uuid.UUID, source_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)


async def _publish_new_version(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str, body: str
) -> uuid.UUID:
    source_id = await _submit_and_approve(tenant_id, agent_id, name, body)
    await _publish(tenant_id, source_id)
    return source_id


# --------------------------------------------------------------------------------
# 1. Nothing about KB CONTENT reaches a log line (hard rule 6)
# --------------------------------------------------------------------------------


async def test_no_publish_log_line_carries_knowledge_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """KB documents are the one place a client's own staff names and phone numbers are
    typed in deliberately, so the publish path is the likeliest accidental exit. Every
    log line it emits must be ids and counts.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    secret = "Dr Rao on 9876543210 handles the emergency line after 8pm."
    source_id = await _submit_and_approve(tenant_id, agent_id, "Escalation", secret)

    with caplog.at_level("DEBUG", logger="apps.api.kb.service"):
        await _publish(tenant_id, source_id)
        # And a new version superseding it, then its withdrawal.
        v2 = await _submit_and_approve(tenant_id, agent_id, "Escalation", secret + " Updated.")
        await _publish(tenant_id, v2)
        async with tenant_session(tenant_id) as session:
            await kb_service.withdraw_source(session, tenant_id=tenant_id, source_id=v2)

    assert caplog.records, "premise: the publish path logs something"
    for record in caplog.records:
        rendered = record.getMessage() + repr(getattr(record, "__dict__", {}))
        assert "9876543210" not in rendered, f"a phone number reached {record.message!r}"
        assert "Dr Rao" not in rendered, f"a staff name reached {record.message!r}"
        assert "emergency line" not in rendered, f"KB content reached {record.message!r}"


# --------------------------------------------------------------------------------
# 2. Two publishers: exactly one version ends live
# --------------------------------------------------------------------------------


async def _live_versions(tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str) -> list[int]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT version FROM kb_sources WHERE tenant_id = "
                    "(SELECT tenant_id FROM agents WHERE id = :a) AND name = :n "
                    "AND is_active = true ORDER BY version"
                ),
                {"a": agent_id, "n": name},
            )
        ).scalars()
        return [int(v) for v in rows]


async def test_two_publishers_of_one_named_source_leave_exactly_one_version_live() -> None:
    """Two approved versions of ONE name with nothing live yet, published at once.

    Without the lock each publisher reads `is_active` before either COMMITs, each sees no
    predecessor, and each writes `is_active = true` on a row the other's
    `WHERE ... AND id <> :sid` never names: two live versions, both on the client's screen
    and both in the agents' prompts. Both publishes succeed here, because publishing is
    "make this the live one", not a compare-and-swap; what must hold is one live version.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    first = await _submit_and_approve(tenant_id, agent_id, "Fees", "A consultation costs 500.")
    second = await _submit_and_approve(tenant_id, agent_id, "Fees", "A consultation costs 900.")

    # Both callers inside `publish_source` before either reaches its first statement —
    # the same instrument, for the same reason, as the concurrent-approval twin.
    both_ready = asyncio.Barrier(2)

    async def publish(source_id: uuid.UUID) -> None:
        async with tenant_session(tenant_id) as session:
            await both_ready.wait()
            await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)

    await asyncio.gather(publish(first), publish(second))

    # ONE live version — not a particular one. The lock serializes; it does not order,
    # and it must not pretend to: two requests arriving together are decided by which
    # acquires second, exactly as any last-write-wins mutation is. Asserting `[2]` would
    # be asserting the scheduler. What a client is owed is that their agent answers from
    # one approved version, and that our tables and the engine name the same one.
    live = await _live_versions(tenant_id, agent_id, "Fees")
    assert len(live) == 1, f"{len(live)} versions of one source are live at once: {live}"


async def test_two_publishers_of_different_sources_on_one_agent_both_succeed() -> None:
    """Two publishes of DIFFERENT names on one tenant, at once.

    Every publish ends in `recompile_t0`, and `prompt_versions` is numbered per AGENT under
    `UNIQUE (agent_id, version)`: unserialized, both read `max(version)`, both insert
    `max + 1`, and the loser takes `prompt_version_conflict`. Both publishes complete, both
    sources end live, and the agent's prompt carries both sets of facts — which is also the
    assertion that the second recompile read the FIRST one's committed state.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    fees = await _submit_and_approve(tenant_id, agent_id, "Fees", "A consultation costs 500.")
    parking = await _submit_and_approve(tenant_id, agent_id, "Parking", "Parking is free.")

    both_ready = asyncio.Barrier(2)

    async def publish(source_id: uuid.UUID) -> None:
        async with tenant_session(tenant_id) as session:
            await both_ready.wait()
            await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)

    await asyncio.gather(publish(fees), publish(parking))

    assert await _live_versions(tenant_id, agent_id, "Fees") == [1]
    assert await _live_versions(tenant_id, agent_id, "Parking") == [1]

    async with tenant_session(tenant_id) as session:
        body = (
            await session.execute(
                text(
                    "SELECT pv.body FROM agents a JOIN prompt_versions pv "
                    "ON pv.id = a.system_prompt_id WHERE a.id = :a"
                ),
                {"a": agent_id},
            )
        ).scalar()
    assert body is not None
    assert "costs 500" in body and "Parking is free" in body, (
        "the second recompile did not see the first publish's facts"
    )


# --------------------------------------------------------------------------------
# 3. The source deleted underneath a publish in flight (D-380)
# --------------------------------------------------------------------------------


async def test_a_source_deleted_mid_publish_is_refused_and_the_live_version_stays() -> None:
    """The nightly retention sweep and FLOWS §7's rollback want the same rows.

    `workers/retention._KB_EXPIRE_SQL` DELETEs archived and rejected versions past the
    tenant's `kb` TTL from its own transaction, outside the knowledge lock, and FLOWS §7's
    rollback is `publish_source` on an ARCHIVED row — the same population. Before D-380 the
    activation UPDATE matched zero rows and the function returned the version number: a
    reported success for a publish that changed nothing.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_new_version(tenant_id, agent_id, "Fees", "A consultation costs 500.")
    doomed = await _submit_and_approve(tenant_id, agent_id, "Fees", "It costs 400.")
    real_lock = kb_service.lock_tenant_knowledge

    async def lock_then_delete(session: Any, *, tenant_id: uuid.UUID) -> None:
        """The sweep's transaction commits between the publish's read and its activation.

        A separate session is what makes this the real race rather than a self-delete:
        under READ COMMITTED the publisher's next statement sees the committed DELETE.
        """
        await real_lock(session, tenant_id=tenant_id)
        async with tenant_session(tenant_id) as sweeper:
            await sweeper.execute(text("DELETE FROM kb_sources WHERE id = :sid"), {"sid": doomed})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(kb_service, "lock_tenant_knowledge", lock_then_delete)
        with pytest.raises(ProblemError) as raised:
            await _publish(tenant_id, doomed)
    assert raised.value.code == "kb_source_vanished"
    assert await _live_versions(tenant_id, agent_id, "Fees") == [1]
