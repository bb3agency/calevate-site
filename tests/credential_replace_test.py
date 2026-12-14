"""A saved key replaced in place: what uses it carries on with the new one (D-700)."""

from __future__ import annotations

import uuid

import pytest
from apps.api.actions import credentials as creds
from apps.api.db.session import tenant_session
from tests.calendar_oauth_state_test import _client, _owner


async def _saved(
    tenant_id: uuid.UUID, kind: str, non_secret: dict[str, str] | None = None
) -> creds.CredentialRecord:
    async with tenant_session(tenant_id) as session:
        return await creds.create_credential(
            session,
            tenant_id=tenant_id,
            kind=kind,
            label="Main",
            secret="old-secret-1111",
            non_secret=non_secret,
        )


async def _held(tenant_id: uuid.UUID, credential_id: uuid.UUID) -> creds.ResolvedCredential:
    async with tenant_session(tenant_id) as session:
        held = await creds.resolve_credential(
            session, tenant_id=tenant_id, credential_id=credential_id
        )
    assert held is not None
    return held


def _asking(headers: dict[str, str], credential_id: uuid.UUID) -> dict[str, str]:
    return {**headers, "X-Confirm-Action": f"rotate_credential:{credential_id}"}


async def test_a_new_key_takes_the_old_ones_place_once_per_version() -> None:
    tenant_id, _, headers = await _owner()
    saved = await _saved(tenant_id, "aisensy")
    path = f"/v1/integrations/credentials/{saved.id}/rotate"
    body = {"secret": "new-secret-2222", "expected_version": saved.version}
    async with _client() as client:
        replaced = await client.post(path, json=body, headers=_asking(headers, saved.id))
        again = await client.post(path, json=body, headers=_asking(headers, saved.id))
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["last_four"] == "2222"
    assert again.status_code == 409  # somebody replaced it since this screen read it
    held = await _held(tenant_id, saved.id)
    assert (held.secret, held.version) == ("new-secret-2222", saved.version + 1)


@pytest.mark.parametrize("key_id", [None, " "])
async def test_a_razorpay_secret_is_not_replaced_without_its_key_id(key_id: str | None) -> None:
    """Razorpay makes the two together: the new secret under the old id never signs in."""
    tenant_id, _, headers = await _owner()
    saved = await _saved(tenant_id, "razorpay", {"key_id": "rzp_test_old"})
    async with _client() as client:
        refused = await client.post(
            f"/v1/integrations/credentials/{saved.id}/rotate",
            json={"secret": "new-secret-2222", "expected_version": 1, "key_id": key_id},
            headers=_asking(headers, saved.id),
        )
    assert refused.json()["type"].endswith("/razorpay_key_id_required"), refused.text
    assert (await _held(tenant_id, saved.id)).secret == "old-secret-1111"


async def test_a_razorpay_pair_is_replaced_together() -> None:
    tenant_id, _, headers = await _owner()
    saved = await _saved(tenant_id, "razorpay", {"key_id": "rzp_test_old"})
    async with _client() as client:
        replaced = await client.post(
            f"/v1/integrations/credentials/{saved.id}/rotate",
            json={"secret": "new-secret-2222", "expected_version": 1, "key_id": "rzp_test_new"},
            headers=_asking(headers, saved.id),
        )
    assert replaced.json()["non_secret"] == {"key_id": "rzp_test_new"}, replaced.text
    assert (await _held(tenant_id, saved.id)).non_secret == {"key_id": "rzp_test_new"}


async def test_another_accounts_key_is_not_there_to_replace() -> None:
    theirs, _, _ = await _owner()
    saved = await _saved(theirs, "aisensy")
    _, _, headers = await _owner()
    async with _client() as client:
        refused = await client.post(
            f"/v1/integrations/credentials/{saved.id}/rotate",
            json={"secret": "new-secret-2222", "expected_version": 1},
            headers=_asking(headers, saved.id),
        )
    assert refused.status_code == 404
    assert (await _held(theirs, saved.id)).secret == "old-secret-1111"
