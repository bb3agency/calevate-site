"""What the client number screens are told, so they offer only what the server does.

* `GET /v1/campaigns/numbers` says `releasable` exactly when the client release route would
  accept the number (one the client bought itself), and says `answerable` for a voice-platform
  number from the agent our record has it answer.
* A replayed purchase reports `first_period = "replayed"`.
* Uploading KYC documents and accepting the pledge are named view-as acts, so `/v1/me`
  reports them and the page can disable them with the server's own reason.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import VIEW_AS_WITHHELD_ACTS
from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.bolna_own_numbers_test import _apply, _buy, _client, _offered, vendor  # noqa: F401
from tests.engine_subjects.bolna import BolnaDouble
from tests.numbers_support import attested_price as _attested
from tests.numbers_support import buy_headers as _buy_headers
from tests.numbers_support import client_headers as _client_headers
from tests.numbers_support import http as _http

pytestmark = [pytest.mark.rls]

NUMBERS = "/v1/campaigns/numbers"


async def _operator_number(tenant_id: UUID) -> UUID:
    """A number an operator gave the client from our Bolna account."""
    digits = f"9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(tenant_id) as session:
        return UUID(
            str(
                (
                    await session.execute(
                        text(
                            "INSERT INTO phone_numbers (id, tenant_id, e164, series, provider, "
                            "direction, dlt_status, engine_number_ref, engine_owned, created_at, "
                            "updated_at) VALUES (gen_random_uuid(), :t, :e, 'standard', 'bolna', "
                            "'both', 'pending', :ref, true, now(), now()) RETURNING id"
                        ),
                        {"t": tenant_id, "e": f"+{digits}", "ref": f"bolna:{digits}"},
                    )
                ).scalar_one()
            )
        )


async def _answering(tenant_id: UUID, *, direction: str) -> UUID:
    async with tenant_session(tenant_id) as session:
        agent_id = (
            await session.execute(
                text("SELECT id FROM agents WHERE tenant_id = :tid ORDER BY created_at LIMIT 1"),
                {"tid": tenant_id},
            )
        ).scalar_one()
        await session.execute(
            text(
                "UPDATE agents SET engine_agent_ref = :ref, engine = 'bolna', status = 'live', "
                "direction = :d WHERE id = :aid"
            ),
            {"ref": f"bolna:ag_{uuid.uuid4().hex[:10]}", "d": direction, "aid": agent_id},
        )
    return UUID(str(agent_id))


async def _bind(tenant_id: UUID, number_id: UUID, agent_id: UUID | None) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET agent_id = :a WHERE id = :n"),
            {"a": agent_id, "n": number_id},
        )


async def _listed(tenant_id: UUID) -> dict[str, dict[str, Any]]:
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        response = await http.get(NUMBERS, headers=headers)
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()}


# --- releasable and answerable on the voice platform ----------------------------------------


async def test_only_a_number_the_client_bought_is_releasable(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    bought = await _buy(tenant_id, _offered(vendor))
    given = await _operator_number(tenant_id)

    rows = await _listed(tenant_id)

    assert rows[str(bought.number_id)]["releasable"] is True
    assert rows[str(given)]["releasable"] is False, "an operator's number stays an operator's"


async def test_a_voice_platform_number_answers_from_its_recorded_agent(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    tenant_id = await _client()
    number = await _operator_number(tenant_id)

    assert (await _listed(tenant_id))[str(number)]["answerable"] is False, "no agent on it"

    inbound = await _answering(tenant_id, direction="inbound")
    await _bind(tenant_id, number, inbound)
    assert (await _listed(tenant_id))[str(number)]["answerable"] is True

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'outbound' WHERE id = :a"), {"a": inbound}
        )
    assert (await _listed(tenant_id))[str(number)]["answerable"] is False, "it answers nothing"


# --- purchase replay -------------------------------------------------------------------------


async def test_a_replayed_purchase_says_so_in_first_period(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    headers = await _client_headers(tenant_id)
    body = {
        "number": _offered(vendor)[1:],
        "request_key": f"key-{uuid.uuid4().hex}",
        "inr_per_month": str(price),
    }
    async with _http() as http:
        as_float = await http.post(
            "/v1/numbers/own/purchase",
            json={**body, "inr_per_month": float(price)},
            headers=_buy_headers(headers),
        )
        assert as_float.status_code == 422, "the confirmed price is a string, never a float"
        first = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        again = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
    assert first.status_code == 201, first.text
    assert first.json()["first_period"] == "charged"
    assert (again.json()["replayed"], again.json()["first_period"]) == (True, "replayed")


# --- the business's own acts, named for view-as ---------------------------------------------


def _operator(tenant_id: UUID) -> Principal:
    return Principal(
        realm="admin",
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        role="owner",
        impersonating=True,
    )


class _Request:
    client = None
    headers: dict[str, str] = {}  # noqa: RUF012


async def test_view_as_is_refused_uploads_and_the_pledge_with_the_named_reason() -> None:
    from apps.api.compliance import outbound_pledge
    from apps.api.compliance.kyc_routes import upload_document
    from apps.api.compliance.outbound_pledge_routes import (
        OutboundPledgeIn,
        accept_outbound_pledge,
    )

    tenant_id = await _client()
    operator = _operator(tenant_id)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as upload:
            await upload_document(
                _Request(),  # type: ignore[arg-type]
                session,
                operator,
                None,  # type: ignore[arg-type]
                "business",
                "gst",
                None,  # type: ignore[arg-type]
            )
        with pytest.raises(ProblemError) as pledge:
            await accept_outbound_pledge(
                OutboundPledgeIn(
                    version=outbound_pledge.PLEDGE_VERSION,
                    text_sha256=outbound_pledge.PLEDGE_TEXT_SHA256,
                ),
                _Request(),  # type: ignore[arg-type]
                session,
                operator,
            )
    assert upload.value.detail == VIEW_AS_WITHHELD_ACTS["compliance.kyc_documents"]
    assert pledge.value.detail == VIEW_AS_WITHHELD_ACTS["compliance.outbound_pledge"]
