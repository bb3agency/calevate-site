"""What the number tests share: an attested monthly price, a client's and an operator's
headers, the app's HTTP client, and a wallet read."""

from __future__ import annotations

import uuid
from decimal import Decimal
from uuid import UUID

from apps.api.billing.service import get_balance
from apps.api.campaigns.number_pricing import record_attested_price_inr
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.number_provisioning_flow_test import _member


async def attested_price() -> Decimal:
    """Attest a client monthly number price (OPERATIONS §2 gate 26) and answer it."""
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
        price = await record_attested_price_inr(
            session, inr_per_month=Decimal("499.00"), source="number test", attested_by=admin_id
        )
    return price.inr_per_month


async def balance(tenant_id: UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        return (await get_balance(session, tenant_id=tenant_id)).amount_inr


async def client_headers(tenant_id: UUID) -> dict[str, str]:
    user_id = await _member(tenant_id)
    async with tenant_session(tenant_id) as session:
        slug = (
            await session.execute(
                text("SELECT slug FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).scalar_one()
    return {"Authorization": f"Bearer dev:client:{user_id}", "X-Org-Slug": str(slug)}


def buy_headers(headers: dict[str, str]) -> dict[str, str]:
    """The Buy button's confirmation; a dev token stands in for the emailed code."""
    return {**headers, "X-Confirm-Action": f"buy_number:{headers['X-Org-Slug']}"}


async def admin_headers() -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


def http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
