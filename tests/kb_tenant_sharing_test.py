"""A client's knowledge is shared by every one of its agents (D-689).

The founder's decision of 8 Oct 2026: uploaded documents and web pages belong to the CLIENT.
Every agent's T0 block carries the tenant's sources, an agent made after a publish catches up,
and a knowledge publish serializes with the agent movers on the tenant's knowledge lock.
"""

from __future__ import annotations

import asyncio
import importlib.util
import uuid
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents import lifecycle
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.fake import FakeEngine
from apps.api.kb import service as kb_service
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.kb_publish_fixtures import SCRIPT, _agent, _publish, _selected, _write
from tests.kb_workflow_test import _tenant_with_published_agent

PRICES = "A consultation costs 500 rupees, payable at reception before the appointment."


async def _more_agents(tenant_id: uuid.UUID, count: int) -> list[uuid.UUID]:
    made: list[uuid.UUID] = []
    for i in range(count):
        async with tenant_session(tenant_id) as session:
            made.append(
                await lifecycle.create_agent(
                    session,
                    tenant_id=tenant_id,
                    name=f"Desk {i}",
                    direction="inbound",
                    language_primary="te-IN",
                )
            )
        await _write(tenant_id, made[-1], SCRIPT)
    return made


async def _client_with_agents(engine: FakeEngine, extra: int = 2) -> tuple[uuid.UUID, list[Any]]:
    """A client with `1 + extra` agents, each published to `engine`."""
    tenant_id, first = await _agent(SCRIPT)
    agents = [first, *await _more_agents(tenant_id, extra)]
    refs = [await _publish(tenant_id, agent_id, engine) for agent_id in agents]
    return tenant_id, list(zip(agents, refs, strict=True))


async def _publish_text(
    tenant_id: uuid.UUID, engine: FakeEngine, name: str, body: str
) -> uuid.UUID:
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session, tenant_id=tenant_id, name=name, body=body, auto_approve=True
        )
    source_id = uuid.UUID(str(submitted["id"]))
    with _selected(engine):
        async with tenant_session(tenant_id) as session:
            await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)
    return source_id


async def _waiting_on_an_advisory_lock(timeout_s: float = 10.0) -> None:
    """Return once some backend is queued behind an advisory lock, or fail."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        async with untenanted_session() as probe:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    )
                )
            ).scalar_one()
        if waiting:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("nothing queued behind the tenant's knowledge lock")


async def test_archiving_takes_the_knowledge_lock_before_the_agent_row() -> None:
    """The lock order a knowledge publish relies on: tenant knowledge, then agent rows.

    While the knowledge lock is held, an archive must queue on it WITHOUT having locked
    its agent row — so the holder (standing in for a publish about to rewrite every agent
    row) can still take that row. With the old order the archive held the row first and
    the holder's NOWAIT fails, which is the deadlock with a timer instead of a cycle."""
    engine = FakeEngine()
    tenant_id, agents = await _client_with_agents(engine, extra=1)
    gone_agent, _ = agents[1]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'paused' WHERE id = :a"), {"a": gone_agent}
        )

    async def archive() -> None:
        async with tenant_session(tenant_id) as session:
            await lifecycle.archive_agent(session, tenant_id=tenant_id, agent_id=gone_agent)

    with _selected(engine):
        async with tenant_session(tenant_id) as holder:
            await kb_service.lock_tenant_knowledge(holder, tenant_id=tenant_id)
            archiving = asyncio.create_task(archive())
            await _waiting_on_an_advisory_lock()
            await holder.execute(
                text("SELECT 1 FROM agents WHERE id = :a FOR UPDATE NOWAIT"), {"a": gone_agent}
            )
        await asyncio.wait_for(archiving, timeout=10)

    async with tenant_session(tenant_id) as session:
        status = (
            await session.execute(
                text("SELECT status FROM agents WHERE id = :a"), {"a": gone_agent}
            )
        ).scalar_one()
    assert status == "archived"


async def test_a_publish_that_wrote_its_row_first_is_refused_while_knowledge_publishes() -> None:
    """A settings writer updates the agent row and then publishes. Meeting a knowledge
    publish in flight it must refuse, retryably, rather than wait for the lock while
    holding the row the knowledge publish is about to write."""
    from apps.api.agents.service import KNOWLEDGE_PUBLISH_IN_PROGRESS, publish_agent

    engine = FakeEngine()
    tenant_id, agents = await _client_with_agents(engine, extra=0)
    agent_id, _ = agents[0]
    with _selected(engine):
        async with tenant_session(tenant_id) as holder:
            await kb_service.lock_tenant_knowledge(holder, tenant_id=tenant_id)
            with pytest.raises(ProblemError) as refused:
                async with tenant_session(tenant_id) as session:
                    await session.execute(
                        text("UPDATE agents SET updated_at = now() WHERE id = :a"),
                        {"a": agent_id},
                    )
                    await asyncio.wait_for(
                        publish_agent(session, tenant_id=tenant_id, agent_id=agent_id),
                        timeout=10,
                    )
    assert refused.value.code == KNOWLEDGE_PUBLISH_IN_PROGRESS
    assert refused.value.status == 409


# --- every agent's T0 carries the tenant's sources ----------------------------------------


async def test_every_agent_compiles_the_tenants_knowledge() -> None:
    tenant_id, first = await _tenant_with_published_agent()
    (second,) = await _more_agents(tenant_id, 1)
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session, tenant_id=tenant_id, name="Prices", body=PRICES, auto_approve=True
        )
        await kb_service.publish_source(
            session, tenant_id=tenant_id, source_id=uuid.UUID(str(submitted["id"]))
        )

    async with tenant_session(tenant_id) as session:
        for agent_id in (first, second):
            compiled = (
                await session.execute(
                    text(
                        "SELECT pv.compiled_t0_context FROM agents a JOIN prompt_versions pv "
                        "ON pv.id = a.system_prompt_id WHERE a.id = :a"
                    ),
                    {"a": agent_id},
                )
            ).scalar()
            assert "- Prices: " in str(compiled), "an agent's T0 lacks the tenant's knowledge"
        knowledge = await kb_service.active_knowledge(session, tenant_id=tenant_id)
    assert [k.name for k in knowledge] == ["Prices"]


async def test_the_sweep_compiles_for_an_agent_created_after_the_publish(
    s3: FakeS3,
) -> None:
    tenant_id, _ = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session, tenant_id=tenant_id, name="Prices", body=PRICES, auto_approve=True
        )
        await kb_service.publish_source(
            session, tenant_id=tenant_id, source_id=uuid.UUID(str(submitted["id"]))
        )
    (late,) = await _more_agents(tenant_id, 1)

    async with tenant_session(tenant_id) as session:
        done = await kb_service.catch_up_agent(session, tenant_id=tenant_id, agent_id=late)
    assert done is not None
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT pv.compiled_t0_context FROM agents a "
                    "JOIN prompt_versions pv ON pv.id = a.system_prompt_id WHERE a.id = :a"
                ),
                {"a": late},
            )
        ).one()
    assert "- Prices: " in str(row[0])


async def test_the_catch_up_steps_over_a_tenant_mid_publish() -> None:
    tenant_id, agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as holder:
        await kb_service.lock_tenant_knowledge(holder, tenant_id=tenant_id)
        async with tenant_session(tenant_id) as session:
            assert (
                await kb_service.catch_up_agent(session, tenant_id=tenant_id, agent_id=agent_id)
                is None
            )


async def test_the_catch_up_of_a_retired_agent_is_a_no_op() -> None:
    tenant_id, agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a"),
            {"a": agent_id},
        )
        done = await kb_service.catch_up_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    assert done is False


# --- tenancy ------------------------------------------------------------------------------


async def test_another_tenant_sees_zero_rows_of_the_shared_knowledge() -> None:
    """Hard rule 1's cross-tenant zero-rows test, for the tenant-level source."""
    engine = FakeEngine()
    tenant_a, _ = await _client_with_agents(engine, extra=1)
    await _publish_text(tenant_a, engine, "Prices", PRICES)
    tenant_b, _ = await _tenant_with_published_agent()

    async with tenant_session(tenant_b) as session:
        assert await kb_service.list_sources(session) == []
        # Naming tenant A's id on B's session reaches nothing: RLS, not the argument.
        assert await kb_service.active_knowledge(session, tenant_id=tenant_a) == []
        for table in ("kb_sources", "kb_documents", "kb_chunks"):
            count = (
                await session.execute(
                    text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"),
                    {"t": tenant_a},
                )
            ).scalar()
            assert count == 0, f"tenant B can see tenant A's {table}"
        assert await kb_service.knowledge_agents(session, tenant_id=tenant_a) == []


# --- the migration ---------------------------------------------------------------------


def test_a_colliding_name_is_disambiguated_by_agent_and_then_by_counter() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "e6b2d9f4a1c3_kb_sources_belong_to_the_tenant.py"
    )
    spec = importlib.util.spec_from_file_location("d689_revision", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration._free_name(set(), "Prices", "Desk") == "Prices (Desk)"
    assert migration._free_name({"Prices (Desk)"}, "Prices", "Desk") == "Prices (Desk) 2"
    long = migration._free_name(set(), "P" * 200, "Desk")
    assert len(long) == 120


async def test_past_the_cap_every_tenant_is_caught_up_in_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.workers import kb_gloss, kb_ingest

    tenants = [uuid.uuid4() for _ in range(3)]
    reached: list[uuid.UUID] = []

    async def holding() -> list[uuid.UUID]:
        return tenants

    async def one_agent(_session: Any, *, tenant_id: uuid.UUID) -> list[uuid.UUID]:
        return [tenant_id]

    async def record(_session: Any, *, tenant_id: uuid.UUID, agent_id: uuid.UUID) -> None:
        reached.append(tenant_id)

    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", holding)
    monkeypatch.setattr(kb_service, "knowledge_agents", one_agent)
    monkeypatch.setattr(kb_service, "catch_up_agent", record)
    monkeypatch.setattr(kb_ingest, "MAX_CATCH_UP_AGENTS_PER_TICK", 1)
    for _ in tenants:
        await kb_ingest._catch_up_agents([])
    assert sorted(reached) == sorted(tenants)
