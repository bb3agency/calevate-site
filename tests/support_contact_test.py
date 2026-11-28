"""The Help menu's support contact (W12.3): "Talk to us" only once the console holds both
the number and the hours."""

from __future__ import annotations

import uuid

import pytest
from apps.api.core.errors import install_error_handlers
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.tenancy import routes as tenancy_routes
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist


async def _org(name: str) -> tuple[uuid.UUID, str]:
    created = await create_org_with_receptionist(
        name=name,
        slug=f"biz-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return created["id"], str(created["slug"])


async def _join(user_id: uuid.UUID, tenant_id: uuid.UUID, role: str) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, :role, now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id, "role": role},
        )


async def _person() -> uuid.UUID:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    return user_id


def _client() -> AsyncClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(tenancy_routes.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _headers(user_id: uuid.UUID, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer dev:client:{user_id}", "X-Org-Slug": slug}


@pytest.mark.parametrize(
    ("phone", "hours", "available"),
    [
        (None, None, False),
        ("+919000012345", None, False),
        ("+919000012345", "Mon-Sat, 10am-6pm IST", True),
    ],
)
async def test_talk_to_us_is_offered_only_once_number_and_hours_are_set(
    monkeypatch: pytest.MonkeyPatch, phone: str | None, hours: str | None, available: bool
) -> None:
    settings = tenancy_routes.get_settings().model_copy(
        update={"support_contact_phone": phone, "support_contact_hours": hours}
    )
    monkeypatch.setattr(tenancy_routes, "get_settings", lambda: settings)
    person = await _person()
    org, slug = await _org("Ganga Grocers")
    await _join(person, org, "staff")
    async with _client() as http:
        body = (await http.get("/v1/help/contact", headers=_headers(person, slug))).json()
    assert body["available"] is available
    assert body["phone"] == (phone if available else None)
