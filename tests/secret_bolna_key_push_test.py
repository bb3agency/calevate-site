"""Saving a key Bolna's account holds puts ours there, once per stored version (D-1097).

`ops/secret_routes.set_secret_route` enqueues `push_bolna_keys` through the outbox, in the
transaction that stores the version, for each of `BOLNA_HELD_SECRETS`; nothing else is pushed.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.db.session import admin_session, untenanted_session
from apps.api.main import app
from apps.api.ops import secret_routes
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text


@pytest.mark.parametrize("key", sorted(secret_routes.BOLNA_HELD_SECRETS))
async def test_saving_a_key_bolna_holds_enqueues_one_push_per_version(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    from apps.api.ops.secret_service import SecretRecord

    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    version = 900_000 + uuid.uuid4().int % 99_999

    async def _stored(session: Any, *, key: str, value: str, actor_id: Any) -> SecretRecord:
        # Not the real store: a stored key would reach every later test's settings.
        return SecretRecord(
            key=key,
            env_var=key.upper(),
            version=version,
            last_four="abcd",
            kek_id=1,
            created_at="2026-10-08T00:00:00Z",
            created_by=None,
            shadowed_by_env=False,
            versions=version,
            applies="live",
            caveat=None,
            installed=True,
        )

    async def _quiet() -> int:
        return 0

    monkeypatch.setattr(secret_routes, "set_secret", _stored)
    monkeypatch.setattr(secret_routes, "propagate", _quiet)
    monkeypatch.setattr(secret_routes, "alert", lambda *a, **k: None)
    headers = {
        "Authorization": f"Bearer dev:admin:{admin_id}",
        "X-Confirm-Action": f"set_secret:{key}",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        response = await http.put(
            f"/v1/ops/secrets/{key}",
            headers=headers,
            json={"value": f"test_{uuid.uuid4().hex}", "reason": "rotation test"},
        )
    assert response.status_code == 200, response.text
    async with admin_session() as session:
        jobs = (
            await session.execute(
                text(
                    "DELETE FROM outbox_messages WHERE dedupe_key LIKE :k RETURNING dedupe_key, job"
                ),
                {"k": f"%:{version}"},
            )
        ).all()
    assert [(row[0], row[1]) for row in jobs] == [
        (f"bolna-keys:{key}:{version}", secret_routes.PUSH_BOLNA_KEYS_JOB)
    ]
