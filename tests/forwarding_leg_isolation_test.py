"""Forwarding-test legs: counted across clients, never read across clients (hard rule 1).

The shared trial line must count every client's live legs (`forwarding_legs_in_use`), but a
count is all a tenant session needs. Reading another client's leg rows (its tenant id,
the voice platform's call id, when it rang) from a tenant session is a cross-tenant read.
"""

import uuid

import pytest
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.forwarding.testing import forwarding_legs_in_use
from calevate_shared.config import Settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = [pytest.mark.rls]


async def _org() -> uuid.UUID:
    org_id = uuid.uuid4()
    async with tenant_session(org_id) as s:
        await s.execute(
            text(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (:id, 'Legs', :slug, 'active', now(), now())"
            ),
            {"id": org_id, "slug": f"l-{org_id.hex[:12]}"},
        )
    return org_id


async def _live_leg(tenant_id: uuid.UUID) -> uuid.UUID:
    leg_id = uuid.uuid4()
    async with tenant_session(tenant_id) as s:
        await s.execute(
            text(
                "INSERT INTO forwarding_test_legs (id, test_id, tenant_id, leg, status) "
                "VALUES (:id, :test, :tid, 1, 'live')"
            ),
            {"id": leg_id, "test": uuid.uuid4(), "tid": tenant_id},
        )
    return leg_id


async def _end(leg_id: uuid.UUID) -> None:
    # As the owner: a leg is written only from its own tenant's session, and this cleanup
    # must not leave the platform's one trial line looking busy for the next test.
    owner = create_async_engine(Settings().alembic_database_url or "")
    try:
        async with owner.begin() as conn:
            await conn.execute(
                text("UPDATE forwarding_test_legs SET status = 'ended' WHERE id = :id"),
                {"id": leg_id},
            )
    finally:
        await owner.dispose()


async def test_a_tenant_session_reads_only_its_own_legs() -> None:
    owner, neighbour = await _org(), await _org()
    leg = await _live_leg(owner)
    try:
        async with tenant_session(neighbour) as s:
            seen = (
                await s.execute(
                    text("SELECT count(*) FROM forwarding_test_legs WHERE id = :id"), {"id": leg}
                )
            ).scalar_one()
        async with tenant_session(owner) as s:
            own = (
                await s.execute(
                    text("SELECT count(*) FROM forwarding_test_legs WHERE id = :id"), {"id": leg}
                )
            ).scalar_one()
        async with untenanted_session() as s:
            platform = (
                await s.execute(
                    text("SELECT count(*) FROM forwarding_test_legs WHERE id = :id"), {"id": leg}
                )
            ).scalar_one()
    finally:
        await _end(leg)
    assert seen == 0, "a neighbour's tenant session read another client's forwarding leg"
    assert own == 1
    assert platform == 1, "the untenanted platform read (settling, the receiver) still works"


async def test_the_shared_line_still_counts_every_clients_live_legs() -> None:
    owner, neighbour = await _org(), await _org()
    leg = await _live_leg(owner)
    try:
        async with tenant_session(neighbour) as s:
            in_use = await forwarding_legs_in_use(s)
            guc = (await s.execute(text("SELECT current_setting('app.tenant_id', true)"))).scalar()
    finally:
        await _end(leg)
    assert in_use >= 1, "a trial call on one account must see a forwarding test on another"
    assert guc == str(neighbour), "the count restores the caller's tenant"
