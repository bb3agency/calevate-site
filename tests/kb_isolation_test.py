"""Tenant isolation of knowledge-base content (hard rule 1).

`rls_sweep_test` proves the generic property for every tenant table: tenant B's session
counts zero of tenant A's rows. That is READ isolation, and for `kb_sources` /
`kb_documents` it holds. This file is about the half a row-visibility policy cannot
reach.

A KB source is addressed by `(tenant_id, name, version)` since D-689 — knowledge belongs
to the client, not to one agent — and that triple is enforced by a UNIQUE INDEX, which
PostgreSQL evaluates across every row, visible or not. Keying it on the TENANT is what
closes the hole the agent-keyed index had: a slot can only ever be taken by the tenant
the session is scoped to (RLS's `WITH CHECK`), so another tenant cannot wedge it.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb import service
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.kb_workflow_test import _tenant_with_published_agent

FEES = "A consultation costs 500 rupees, payable at reception before the appointment."


async def _submit(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str, body: str = FEES
) -> dict[str, object]:
    del agent_id
    async with tenant_session(tenant_id) as session:
        return await service.submit_source(session, tenant_id=tenant_id, name=name, body=body)


# --------------------------------------------------------------------------------
# The unique index: one tenant cannot take another tenant's version slot
# --------------------------------------------------------------------------------


async def test_one_tenant_cannot_wedge_another_tenants_source_name() -> None:
    """The same name in two tenants is two independent version sequences."""
    tenant_a, agent_a = await _tenant_with_published_agent()
    tenant_b, agent_b = await _tenant_with_published_agent()

    theirs = await _submit(tenant_b, agent_b, "Fees")
    mine = await _submit(tenant_a, agent_a, "Fees")
    assert theirs["version"] == 1
    assert mine["version"] == 1
    assert mine["status"] == "pending_approval"


async def test_a_submission_cannot_be_filed_under_another_tenant() -> None:
    """`tenant_id` is an argument, and RLS's WITH CHECK is what refuses a mismatch: a
    session scoped to tenant B cannot write a row that names tenant A."""
    tenant_a, _ = await _tenant_with_published_agent()
    tenant_b, _ = await _tenant_with_published_agent()
    with pytest.raises(DBAPIError):
        async with tenant_session(tenant_b) as session:
            await service.submit_source(session, tenant_id=tenant_a, name="Fees", body=FEES)
    async with tenant_session(tenant_a) as session:
        assert await service.list_sources(session) == []


# --------------------------------------------------------------------------------
# The half that already holds — pinned so it keeps holding
# --------------------------------------------------------------------------------


async def test_tenant_b_reads_none_of_tenant_as_knowledge() -> None:
    """Read isolation through the SERVICE functions, not just the tables.

    `preview` and `list_sources` take no tenant argument at all — they are pure RLS
    plays. That is fine, and this is the test that says so, because a future refactor
    that adds an explicit filter to one and forgets the other would otherwise be
    invisible.
    """
    tenant_a, agent_a = await _tenant_with_published_agent()
    tenant_b, _ = await _tenant_with_published_agent()
    submitted = await _submit(
        tenant_a, agent_a, "Staff", "Dr Rao consults on Tuesdays and Thursdays after 4pm."
    )
    source_id = uuid.UUID(str(submitted["id"]))

    async with tenant_session(tenant_b) as session:
        # `preview` refuses rather than returning `[]` — the same 404-not-409 doctrine
        # the sibling test below states for approve/publish. An empty preview was
        # isolation-safe (RLS hid the chunks either way) and was indistinguishable from
        # a real source of your own with nothing in it, which is what
        # `tests/kb_review_routes_test.py::test_a_neighbours_source_is_not_found_rather_
        # than_empty` drives through the route.
        with pytest.raises(ProblemError):
            await service.preview(session, source_id)
        assert await service.list_sources(session) == []

    async with tenant_session(tenant_a) as session:
        assert len(await service.preview(session, source_id)) == 1


async def test_tenant_b_cannot_approve_or_publish_tenant_as_source() -> None:
    """Naming another tenant's source id is not authority over it.

    Both mutations are CAS UPDATEs whose WHERE clause runs under the caller's RLS, so
    the row is not merely un-updatable, it is not there. The observable result is the
    conflict/not-found ladder rather than a silent no-op, which is the difference
    between an operator seeing a refusal and an operator seeing "approved".

    The answer is 404, not 409: a conflict asserts that a row exists in some other
    state, and asserting that about a neighbour's id is an existence oracle as well as
    a false statement. `ProblemError.not_found` documents "absent" and "another
    tenant's" as deliberately the same answer.
    """
    tenant_a, agent_a = await _tenant_with_published_agent()
    tenant_b, _ = await _tenant_with_published_agent()
    submitted = await _submit(tenant_a, agent_a, "Fees")
    source_id = uuid.UUID(str(submitted["id"]))

    async with tenant_session(tenant_b) as session:
        with pytest.raises(ProblemError) as approve_failed:
            await service.approve_source(session, source_id=source_id, approved_by=None)
    assert approve_failed.value.code == "not_found"
    assert approve_failed.value.status == 404

    # And it really was not approved — A's own session still sees it pending.
    async with tenant_session(tenant_a) as session:
        status = (
            await session.execute(
                text("SELECT status, approved_at FROM kb_sources WHERE id = :s"), {"s": source_id}
            )
        ).first()
    assert status is not None and status[0] == "pending_approval" and status[1] is None

    async with tenant_session(tenant_a) as session:
        await service.approve_source(session, source_id=source_id, approved_by=None)

    with pytest.raises(ProblemError) as publish_failed:
        async with tenant_session(tenant_b) as session:
            await service.publish_source(session, tenant_id=tenant_b, source_id=source_id)
    assert publish_failed.value.code == "not_found"


# --------------------------------------------------------------------------------
# The layer RLS does not reach at all: the store the agent actually retrieves from
# --------------------------------------------------------------------------------


async def _publish(tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str, body: str) -> uuid.UUID:
    submitted = await _submit(tenant_id, agent_id, name, body)
    source_id = uuid.UUID(str(submitted["id"]))
    async with tenant_session(tenant_id) as session:
        await service.approve_source(session, source_id=source_id, approved_by=None)
        await service.publish_source(session, tenant_id=tenant_id, source_id=source_id)
    return source_id


async def _agent_ref(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return str(
            (
                await session.execute(
                    text("SELECT engine_agent_ref FROM agents WHERE id = :a"), {"a": agent_id}
                )
            ).scalar()
        )


async def test_a_tenant_cannot_point_its_agent_at_another_tenants_retrieval_namespace() -> None:
    """The one write that would defeat the test above, driven rather than assumed.

    Namespace isolation is only as good as the binding between `engine_agent_ref` and a
    tenant, and that binding lives in `engine_agent_routes` — the table the inbound
    webhook resolves a call's tenant from. If tenant B could claim tenant A's ref, B's
    calls would route into A's agent and retrieve from A's knowledge, with every
    `kb_sources` policy still perfectly enforced.

    `engine_agent_routes` is RLS-exempt for READS (the receiver has no tenant yet when
    it resolves one) and RLS'd for WRITES, so the claim is refused rather than silently
    re-tenanting the row — the behaviour migration `c4b70e928a1f` installed. Pinned from
    the KB side because this is the table the KB's isolation actually rests on, and
    nothing here would notice if the policy were dropped.
    """
    tenant_a, agent_a = await _tenant_with_published_agent()
    tenant_b, agent_b = await _tenant_with_published_agent()
    ref_a = await _agent_ref(tenant_a, agent_a)

    with pytest.raises(Exception) as claimed:
        async with tenant_session(tenant_b) as session:
            await session.execute(
                text(
                    "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, "
                    "agent_id, active, created_at, updated_at) VALUES ('fake', :r, :t, :a, "
                    "true, now(), now()) ON CONFLICT (engine, engine_agent_ref) DO UPDATE SET "
                    "tenant_id = EXCLUDED.tenant_id, agent_id = EXCLUDED.agent_id"
                ),
                {"r": ref_a, "t": tenant_b, "a": agent_b},
            )
    assert "row-level security" in str(claimed.value), claimed.value

    # A's route is untouched: the ref still resolves to A.
    async with untenanted_session() as session:
        owner = (
            await session.execute(
                text("SELECT tenant_id FROM engine_agent_routes WHERE engine_agent_ref = :r"),
                {"r": ref_a},
            )
        ).scalar()
    assert uuid.UUID(str(owner)) == tenant_a
