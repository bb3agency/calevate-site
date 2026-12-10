"""Rows several post-call and dispatch tests start from: an account with one routed agent, the
operator who attests a price, and the usage rows a call was metered with."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any
from uuid import UUID

from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from sqlalchemy import text


async def routed_tenant() -> tuple[UUID, UUID]:
    """An active account with one live agent routed on the fake engine."""
    tenant_id, agent_id = uuid7(), uuid7()
    ref = f"tlines-{uuid.uuid4().hex[:10]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (:id, 'Line Motors', :slug, 'active', now(), now())"
            ),
            {"id": tenant_id, "slug": ref},
        )
        await session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, name, direction, disclosure_line, "
                "ai_disclosure_line, recording_notice_line, caller_memory_notice_line, status, "
                "engine, engine_agent_ref, created_at, updated_at) VALUES (:id, :tid, 'Lines', "
                "'both', 'Idi AI assistant.', 'Idi AI assistant.', 'This call is being "
                "recorded.', 'I keep a short note of what you ask about.', 'live', 'fake', "
                ":ref, now(), now())"
            ),
            {"id": agent_id, "tid": tenant_id, "ref": ref},
        )
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('fake', :ref, :tid, :aid, true, "
                "now(), now())"
            ),
            {"ref": ref, "tid": tenant_id, "aid": agent_id},
        )
    return tenant_id, agent_id


async def operator() -> UUID:
    """A super admin, the actor an attestation names."""
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return admin_id


async def usage_rows(
    tenant_id: UUID, call_id: UUID
) -> dict[str, tuple[Decimal, Decimal | None, Any]]:
    """The call's usage rows by unit: quantity, our cost and meta."""
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT unit_type, qty, unit_cost_paid, meta FROM usage_events "
                    "WHERE call_id = :c"
                ),
                {"c": call_id},
            )
        ).all()
    return {
        str(r[0]): (Decimal(str(r[1])), None if r[2] is None else Decimal(str(r[2])), r[3])
        for r in rows
    }
