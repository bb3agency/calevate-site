"""A read-widening GUC widens READS only: no DELETE through it (hard rule 1).

`user_session`, `invite_session`, `ingest_config_session`, `whatsapp_waba_session` and
`api_key_session` each set a GUC that lets a session with no tenant read one narrow set of
rows. A permissive `FOR ALL` policy applies its `USING` to DELETE as well as SELECT, and a
DELETE has no `WITH CHECK` to stop it, so a widening arm in a `FOR ALL` policy is also a
delete grant. Each test below opens the widened session and tries to delete the very row
it can read.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.db.session import (
    api_key_session,
    ingest_config_session,
    invite_session,
    tenant_session,
    untenanted_session,
    user_session,
    whatsapp_waba_session,
)
from sqlalchemy import text

pytestmark = [pytest.mark.rls]


async def _org() -> uuid.UUID:
    org_id = uuid.uuid4()
    async with tenant_session(org_id) as s:
        await s.execute(
            text(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (:id, 'Widening', :slug, 'active', now(), now())"
            ),
            {"id": org_id, "slug": f"w-{org_id.hex[:12]}"},
        )
    return org_id


async def _member(tenant_id: uuid.UUID) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with untenanted_session() as s:
        await s.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id.hex[:10]}@widening.test"},
        )
    async with tenant_session(tenant_id) as s:
        await s.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return user_id


async def _left(tenant_id: uuid.UUID, table: str, where: str, value: object) -> int:
    """How many rows of `table` match `where` (binding `:v`), read as the owning tenant."""
    async with tenant_session(tenant_id) as s:
        sql = f"SELECT count(*) FROM {table} WHERE {where}"
        return int((await s.execute(text(sql), {"v": value})).scalar_one())


async def test_the_user_guc_cannot_delete_its_own_memberships() -> None:
    org = await _org()
    user = await _member(org)

    async with user_session(user) as s:
        seen = (await s.execute(text("SELECT count(*) FROM memberships"))).scalar_one()
        await s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": user})

    assert seen == 1, "the read widening still works"
    assert await _left(org, "memberships", "user_id = :v", user) == 1


async def test_the_invite_guc_cannot_delete_the_invitation() -> None:
    org = await _org()
    token_hash = hashlib.sha256(secrets.token_bytes(16)).hexdigest()
    async with tenant_session(org) as s:
        await s.execute(
            text(
                "INSERT INTO invitations (id, tenant_id, email, role, token_hash, expires_at, "
                "created_at, updated_at) VALUES (:id, :tid, 'invitee@widening.test', 'staff', "
                ":hash, now() + interval '1 day', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": org, "hash": token_hash},
        )

    async with invite_session(token_hash) as s:
        seen = (await s.execute(text("SELECT count(*) FROM invitations"))).scalar_one()
        await s.execute(text("DELETE FROM invitations WHERE token_hash = :h"), {"h": token_hash})

    assert seen == 1
    assert await _left(org, "invitations", "token_hash = :v", token_hash) == 1


async def test_the_ingest_guc_cannot_delete_the_lead_source() -> None:
    org = await _org()
    webhook_id = uuid.uuid4()
    async with tenant_session(org) as s:
        await s.execute(
            text(
                "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, created_at, "
                "updated_at) VALUES (:id, :tid, 'website_form', 'ref:widening', now(), now())"
            ),
            {"id": webhook_id, "tid": org},
        )

    async with ingest_config_session(webhook_id) as s:
        seen = (await s.execute(text("SELECT count(*) FROM inbound_webhooks"))).scalar_one()
        await s.execute(text("DELETE FROM inbound_webhooks WHERE id = :id"), {"id": webhook_id})

    assert seen == 1
    assert await _left(org, "inbound_webhooks", "id = :v", webhook_id) == 1


async def test_the_waba_guc_cannot_delete_the_whatsapp_account() -> None:
    org = await _org()
    waba_id = str(secrets.randbelow(10**15) + 10**14)
    async with tenant_session(org) as s:
        await s.execute(
            text(
                "INSERT INTO whatsapp_accounts (id, tenant_id, waba_id, onboarding, created_at, "
                "updated_at) VALUES (:id, :tid, :waba, 'new', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": org, "waba": waba_id},
        )

    async with whatsapp_waba_session(waba_id) as s:
        seen = (await s.execute(text("SELECT count(*) FROM whatsapp_accounts"))).scalar_one()
        await s.execute(text("DELETE FROM whatsapp_accounts WHERE waba_id = :w"), {"w": waba_id})

    assert seen == 1
    assert await _left(org, "whatsapp_accounts", "waba_id = :v", waba_id) == 1


async def test_the_api_key_guc_cannot_delete_the_key() -> None:
    org = await _org()
    creator = await _member(org)
    digest = hashlib.sha256(secrets.token_bytes(16)).hexdigest()
    now = datetime.now(UTC)
    async with tenant_session(org) as s:
        await s.execute(
            text(
                "INSERT INTO api_keys (id, tenant_id, created_by, name, display_prefix, "
                "secret_sha256, scopes, api_version, expires_at, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'widening', 'cvk_live_wid', :digest, "
                "ARRAY['org:read'], '2026-12-01', :exp, :now, :now)"
            ),
            {
                "id": uuid.uuid4(),
                "tid": org,
                "uid": creator,
                "digest": digest,
                "exp": now + timedelta(days=1),
                "now": now,
            },
        )

    async with api_key_session(digest) as s:
        seen = (await s.execute(text("SELECT count(*) FROM api_keys"))).scalar_one()
        await s.execute(text("DELETE FROM api_keys WHERE secret_sha256 = :d"), {"d": digest})

    assert seen == 1
    assert await _left(org, "api_keys", "secret_sha256 = :v", digest) == 1
