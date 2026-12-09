"""A KEK rotation must move clients' saved integration credentials, not only ours.

`integration_credentials` is sealed under the same PLATFORM_KEK as `platform_secrets`, and
the rewrap used to move only the second. The console's `pending` then read 0 while a
client's credential was still wrapped under the outgoing key, and removing
`PLATFORM_KEK_RETIRED` on the strength of that 0 makes the credential unreadable for good.

Every test walks ONLY the tenants it created (`tenant_ids=`): the walk re-wraps under the
ring it is handed, and re-wrapping a sibling suite's rows under a test key would break them.
Needs a migrated database.
"""

from __future__ import annotations

import base64
import json
import uuid
from uuid import UUID

import pytest
from apps.api.actions import credentials as creds
from apps.api.actions.credentials import credential_context
from apps.api.agents import voice_consent
from apps.api.core.envelope import (
    Envelope,
    KekRing,
    build_ring,
    seal,
    seal_bytes,
    unseal,
    unseal_bytes,
)
from apps.api.db.session import tenant_session
from apps.api.ingest import sealed_secret
from apps.api.ingest.sealed_secret import source_secret_context
from apps.api.ops.secret_service import (
    count_tenant_credential_keks,
    rewrap_tenant_credentials,
    rewrap_voice_consents,
)
from apps.api.reliability.engine_actions import action_secret_context
from apps.api.reliability.engine_lookups import call_start_secret_context
from apps.workers import storage
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

SECRET = "aisensy-test-value-7f3a"

Row = tuple[bytes, bytes, bytes, bytes, int]


def _kek(seed: bytes) -> str:
    return base64.b64encode(seed * 32).decode()


def _ring(active: bytes, retired: bytes | None = None) -> KekRing:
    return build_ring(kek=_kek(active), retired=_kek(retired) if retired else None, app_env="prod")


async def _tenant() -> UUID:
    created = await create_org_with_receptionist(
        name="KEK Co",
        slug=f"kek-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"]))


async def _credential_under(tenant: UUID, ring: KekRing) -> UUID:
    """A credential row whose DEK is wrapped under a NAMED ring, not the process's own."""
    async with tenant_session(tenant) as session:
        record = await creds.create_credential(
            session, tenant_id=tenant, kind="aisensy", label="Main key", secret="placeholder"
        )
        envelope = seal(SECRET, context=credential_context(tenant, record.id), ring=ring)
        await session.execute(
            text(
                "UPDATE integration_credentials SET ciphertext = :ct, nonce = :n, "
                "dek_wrapped = :dw, dek_nonce = :dn, kek_version = :kek WHERE id = :id"
            ),
            {
                "ct": envelope.ciphertext,
                "n": envelope.nonce,
                "dw": envelope.dek_wrapped,
                "dn": envelope.dek_nonce,
                "kek": envelope.kek_id,
                "id": record.id,
            },
        )
    return record.id


async def _row(tenant: UUID, credential_id: UUID) -> Row:
    async with tenant_session(tenant) as session:
        row = (
            await session.execute(
                text(
                    "SELECT ciphertext, nonce, dek_wrapped, dek_nonce, kek_version "
                    "FROM integration_credentials WHERE id = :id"
                ),
                {"id": credential_id},
            )
        ).first()
    assert row is not None
    return bytes(row[0]), bytes(row[1]), bytes(row[2]), bytes(row[3]), int(row[4])


async def _opens_under(tenant: UUID, credential_id: UUID, ring: KekRing) -> str:
    ciphertext, nonce, dek_wrapped, dek_nonce, kek_id = await _row(tenant, credential_id)
    envelope = Envelope(
        ciphertext=ciphertext,
        nonce=nonce,
        dek_wrapped=dek_wrapped,
        dek_nonce=dek_nonce,
        kek_id=kek_id,
    )
    return unseal(envelope, context=credential_context(tenant, credential_id), ring=ring)


@pytest.mark.asyncio
async def test_a_rotation_moves_a_client_credential_and_it_opens_under_the_new_key() -> None:
    tenant = await _tenant()
    credential_id = await _credential_under(tenant, _ring(b"\x61"))
    before = await _row(tenant, credential_id)

    rotating = _ring(b"\x62", retired=b"\x61")
    counted = await count_tenant_credential_keks(ring=rotating, tenant_ids=[tenant])
    assert counted.total == 1 and counted.pending == 1 and counted.complete

    result = await rewrap_tenant_credentials(ring=rotating, tenant_ids=[tenant])
    assert result.examined == 1 and result.rewrapped == 1
    assert result.unreadable == () and result.complete

    after = await _row(tenant, credential_id)
    assert after[0] == before[0] and after[1] == before[1], "the payload was re-encrypted"
    assert after[2] != before[2], "the DEK wrapping did not move"
    assert after[4] == rotating.active.kek_id

    # Opens under the NEW key with no retired key at all: what makes removing it safe.
    only_new = _ring(b"\x62")
    assert await _opens_under(tenant, credential_id, only_new) == SECRET
    settled = await count_tenant_credential_keks(ring=only_new, tenant_ids=[tenant])
    assert settled.pending == 0


@pytest.mark.asyncio
async def test_a_mislabelled_client_credential_is_still_rewrapped() -> None:
    """D-96: the rewrap never trusts `kek_version`. A row wrapped under the old key but
    labelled with the new one must still be moved, or the next rotation loses it."""
    tenant = await _tenant()
    credential_id = await _credential_under(tenant, _ring(b"\x63"))
    rotating = _ring(b"\x64", retired=b"\x63")
    async with tenant_session(tenant) as session:
        await session.execute(
            text("UPDATE integration_credentials SET kek_version = :kek WHERE id = :id"),
            {"kek": rotating.active.kek_id, "id": credential_id},
        )

    result = await rewrap_tenant_credentials(ring=rotating, tenant_ids=[tenant])
    assert result.rewrapped == 1
    assert await _opens_under(tenant, credential_id, _ring(b"\x64")) == SECRET


@pytest.mark.asyncio
async def test_a_client_credential_no_key_opens_is_named_and_left_untouched() -> None:
    tenant = await _tenant()
    credential_id = await _credential_under(tenant, _ring(b"\x65"))
    before = await _row(tenant, credential_id)

    result = await rewrap_tenant_credentials(ring=_ring(b"\x66"), tenant_ids=[tenant])

    assert result.rewrapped == 0
    assert result.unreadable == (f"{tenant}:{credential_id}",)
    assert await _row(tenant, credential_id) == before
    assert SECRET not in repr(result)


@pytest.mark.asyncio
async def test_an_exhausted_walk_says_so_instead_of_reporting_a_subset() -> None:
    tenant = await _tenant()
    ring = _ring(b"\x67")
    await _credential_under(tenant, ring)

    counted = await count_tenant_credential_keks(ring=ring, tenant_ids=[tenant], budget_s=-1.0)
    rewrapped = await rewrap_tenant_credentials(ring=ring, tenant_ids=[tenant], budget_s=-1.0)

    assert counted.complete is False
    assert rewrapped.complete is False and rewrapped.examined == 0


@pytest.mark.asyncio
async def test_a_rotation_moves_lead_source_and_agent_secrets_and_waits_for_live_calls() -> None:
    """Each of these is sealed under the same key. While the walk left them out the console said
    the rotation was finished, and removing the old key then cut off every lead source and every
    agent's own actions."""
    tenant = await _tenant()
    old, rotating, only_new = _ring(b"\x71"), _ring(b"\x72", retired=b"\x71"), _ring(b"\x72")
    ref, source, call = f"kek-{uuid.uuid4().hex}", uuid.uuid4(), uuid.uuid4()
    action = seal("action", context=action_secret_context("thinnest", ref), ring=old)
    start = seal("start", context=call_start_secret_context("thinnest", ref), ring=old)
    held = [
        sealed_secret._packed(seal(value, context=source_secret_context(tenant, source), ring=old))
        for value in ("now", "before")
    ]
    async with tenant_session(tenant) as session:
        agent = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, action_secret_ciphertext, action_secret_nonce, action_secret_dek_wrapped, "
                "action_secret_dek_nonce, action_secret_kek_version, call_start_secret_ciphertext, "
                "call_start_secret_nonce, call_start_secret_dek_wrapped, "
                "call_start_secret_dek_nonce, call_start_secret_kek_version, created_at, "
                "updated_at) VALUES ('thinnest', :ref, :tid, :aid, true, :ac, :an, :aw, :adn, :k, "
                ":sc, :sn, :sw, :sdn, :k, now(), now())"
            ),
            {
                "ref": ref,
                "tid": tenant,
                "aid": agent,
                "ac": action.ciphertext,
                "an": action.nonce,
                "aw": action.dek_wrapped,
                "adn": action.dek_nonce,
                "sc": start.ciphertext,
                "sn": start.nonce,
                "sw": start.dek_wrapped,
                "sdn": start.dek_nonce,
                "k": old.active.kek_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, "
                "previous_secret_ref, previous_secret_expires_at, mapping, active, created_at, "
                "updated_at) VALUES (:id, :tid, 'website_form', :now, :before, "
                "now() + interval '1 day', '{}'::jsonb, true, now(), now())"
            ),
            {"id": source, "tid": tenant, "now": held[0], "before": held[1]},
        )
        await session.execute(
            text(
                "INSERT INTO voice_calls (id, tenant_id, engine_agent_ref, direction, carrier, "
                "status, time_limit_s, dial_sealed) VALUES (:id, :tid, :ref, 'inbound', 'plivo', "
                "'in_progress', 60, jsonb_build_object('kek_id', CAST(:kek AS bigint)))"
            ),
            {"id": call, "tid": tenant, "ref": ref, "kek": old.active.kek_id},
        )

    counted = await count_tenant_credential_keks(ring=rotating, tenant_ids=[tenant])
    assert (counted.total, counted.pending) == (5, 5)
    result = await rewrap_tenant_credentials(ring=rotating, tenant_ids=[tenant])
    assert (result.examined, result.rewrapped, result.unreadable) == (4, 4, ())

    async with tenant_session(tenant) as session:
        row = (
            await session.execute(
                text(
                    "SELECT action_secret_ciphertext, action_secret_nonce, "
                    "action_secret_dek_wrapped, action_secret_dek_nonce, "
                    "action_secret_kek_version, call_start_secret_ciphertext, "
                    "call_start_secret_nonce, call_start_secret_dek_wrapped, "
                    "call_start_secret_dek_nonce, call_start_secret_kek_version "
                    "FROM engine_agent_routes WHERE engine_agent_ref = :ref"
                ),
                {"ref": ref},
            )
        ).one()
        sources = (
            await session.execute(
                text("SELECT secret_ref, previous_secret_ref FROM inbound_webhooks WHERE id = :id"),
                {"id": source},
            )
        ).one()
    opened = [
        unseal(Envelope(*row[:5]), context=action_secret_context("thinnest", ref), ring=only_new),
        unseal(
            Envelope(*row[5:]), context=call_start_secret_context("thinnest", ref), ring=only_new
        ),
        *(
            unseal(
                sealed_secret._unpacked(value),
                context=source_secret_context(tenant, source),
                ring=only_new,
            )
            for value in sources
        ),
    ]
    assert opened == ["action", "start", "now", "before"]

    # Only the call on the line still needs the old key, and only until it ends.
    assert (await count_tenant_credential_keks(ring=only_new, tenant_ids=[tenant])).pending == 1
    async with tenant_session(tenant) as session:
        await session.execute(
            text("UPDATE voice_calls SET status = 'completed', settled_at = now() WHERE id = :id"),
            {"id": call},
        )
    assert (await count_tenant_credential_keks(ring=only_new, tenant_ids=[tenant])).pending == 0


@pytest.mark.asyncio
async def test_a_rotation_moves_the_signed_consent_of_a_cloned_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept: dict[str, bytes] = {}

    async def store(*, key: str, data: bytes) -> str:
        kept[key] = data
        return key

    async def read(key: str) -> bytes | None:
        return kept.get(key)

    monkeypatch.setattr(storage, "store_voice_consent", store)
    monkeypatch.setattr(storage, "read_voice_consent", read)
    paper = voice_consent.ConsentDocument("c.pdf", "application/pdf", b"%PDF-signed")
    old, new = _ring(b"\x73"), _ring(b"\x74")
    kept["k"] = voice_consent._packed(
        seal_bytes(paper.data, context="voice_consent:v1", ring=old),
        {"filename": paper.filename, "content_type": paper.content_type},
    )

    moved = await voice_consent.rewrap_consent_document(
        voice_id="v1", key="k", ring=_ring(b"\x74", retired=b"\x73")
    )

    doc = json.loads(kept["k"])
    assert moved and doc["filename"] == "c.pdf" and doc["kek_id"] == new.active.kek_id
    opened = unseal_bytes(voice_consent._unpacked(doc), context="voice_consent:v1", ring=new)
    assert opened == paper.data
    assert not await voice_consent.rewrap_consent_document(voice_id="v1", key="gone", ring=new)


@pytest.mark.asyncio
async def test_a_lead_source_no_key_opens_is_reported_and_left_as_it_was() -> None:
    """Sealed under a key the ring does not hold: it is named as unreadable and kept, so the old
    key is not retired on the strength of a count that skipped it."""
    tenant = await _tenant()
    source = uuid.uuid4()
    stranger = sealed_secret._packed(
        seal("now", context=source_secret_context(tenant, source), ring=_ring(b"\x75"))
    )
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, mapping, active, "
                "created_at, updated_at) VALUES (:id, :tid, 'website_form', :now, '{}'::jsonb, "
                "true, now(), now())"
            ),
            {"id": source, "tid": tenant, "now": stranger},
        )

    result = await rewrap_tenant_credentials(ring=_ring(b"\x76"), tenant_ids=[tenant])

    assert result.examined == 1 and result.rewrapped == 0
    assert str(source) in " ".join(result.unreadable)
    async with tenant_session(tenant) as session:
        kept = (
            await session.execute(
                text("SELECT secret_ref FROM inbound_webhooks WHERE id = :id"), {"id": source}
            )
        ).scalar_one()
    assert kept == stranger


class _Catalogue:
    """The two catalogue rows `rewrap_voice_consents` walks."""

    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self._rows = rows

    async def execute(self, *_: object, **__: object) -> _Catalogue:
        return self

    def all(self) -> list[tuple[str, str]]:
        return self._rows


@pytest.mark.asyncio
async def test_a_consent_the_store_does_not_answer_for_is_named_and_the_rest_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def rewrap(*, voice_id: str, key: str, ring: KekRing) -> bool:
        if voice_id == "down":
            raise storage.StorageUnavailableError("store down")
        return True

    monkeypatch.setattr(voice_consent, "rewrap_consent_document", rewrap)
    moved, left = await rewrap_voice_consents(
        _Catalogue([("down", "k1"), ("up", "k2")]),  # type: ignore[arg-type]
        ring=_ring(b"\x77"),
    )
    assert (moved, left) == (1, ("voice_consent:down",))
