"""`GET /v1/auth/client/accounts`: the accounts a signed-in person can open, so `/c` can offer
a choice to someone in more than one. Driven over ASGI with a real client session cookie.

Every case mints its own tenants and user and asserts only on what it made."""

from __future__ import annotations

import uuid
from uuid import UUID

from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.own_mobile_number_test import _client, _cookie, _member, _tenant

PATH = "/v1/auth/client/accounts"


async def _join(user_id: UUID, tenant: tuple[UUID, str], role: str = "staff") -> None:
    async with tenant_session(tenant[0]) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, :role, now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant[0], "uid": user_id, "role": role},
        )


async def test_a_person_in_two_accounts_sees_both_and_never_a_closed_or_foreign_one() -> None:
    member = await _member()
    second = await _tenant()
    closed = await _tenant()
    stranger = await _member()
    await _join(member.user_id, second)
    await _join(member.user_id, closed)
    async with tenant_session(closed[0]) as session:
        changed = await session.execute(
            text("UPDATE organizations SET status = 'churned' WHERE id = :id"), {"id": closed[0]}
        )
    assert changed.rowcount == 1  # type: ignore[attr-defined]

    async with _client(await _cookie(member.user_id)) as http:
        response = await http.get(PATH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [a["slug"] for a in body["accounts"]] == [member.slug, second[1]]
    assert [a["role"] for a in body["accounts"]] == ["owner", "staff"]
    assert body["more"] is False
    assert stranger.slug not in {a["slug"] for a in body["accounts"]}


async def test_no_client_session_is_refused() -> None:
    async with _client() as http:
        response = await http.get(PATH)
    assert response.status_code == 401
