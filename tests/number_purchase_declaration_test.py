"""D-1116: a number is confirmed as a calling number when it is acquired, without a second trip.

* A client's purchase carries the calling-numbers statement (D-941's, the same text and the
  same writer): ticked, it records a new version-2 row listing the numbers already confirmed
  plus the new one. Unticked, the number is bought unconfirmed.
* A list that is not "confirmed so far plus this one" is refused BEFORE anything is rented.
* A number our team records for the account is never confirmed for it: the statement is the
  business's own authorisation, so the calling-numbers read lists it as unconfirmed and the
  phone-number screen offers the one-tick confirm through the existing route.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.compliance.autodialer import (
    DECLARATION_TEXT_SHA256,
    DECLARATION_VERSION,
    read_declaration,
)
from apps.api.db.session import tenant_session
from httpx import AsyncClient
from sqlalchemy import text
from tests.bolna_own_numbers_test import _apply, _client, vendor  # noqa: F401 - the fixture
from tests.engine_subjects.bolna import BolnaDouble
from tests.numbers_support import attested_price as _attested
from tests.numbers_support import buy_headers as _buy_headers
from tests.numbers_support import client_headers as _client_headers
from tests.numbers_support import http as _http

pytestmark = [pytest.mark.rls]

NOTICE = "/v1/compliance/autodialer-notice"


def _tick(numbers: list[str]) -> dict[str, Any]:
    return {
        "declared_clis": numbers,
        "attestation_version": DECLARATION_VERSION,
        "attestation_sha256": DECLARATION_TEXT_SHA256,
    }


async def _offered(http: AsyncClient, headers: dict[str, str], index: int = 0) -> dict[str, Any]:
    page = await http.get("/v1/numbers/own/available?city=Karnataka", headers=headers)
    assert page.status_code == 200, page.text
    return dict(page.json()["numbers"][index])


async def _rows(tenant_id: UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM autodialer_notices WHERE tenant_id = :t"),
                    {"t": tenant_id},
                )
            ).scalar_one()
        )


async def _declare(tenant_id: UUID, numbers: list[str]) -> None:
    """A confirmation already on file, through the calling-numbers screen's route."""
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        made = await http.post(NOTICE, json=_tick(numbers), headers=headers)
    assert made.status_code == 201, made.text


async def test_a_purchase_with_the_tick_confirms_the_new_number_beside_the_old(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    await _declare(tenant_id, ["+919848022338"])
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        offer = await _offered(http, headers)
        body = {
            "number": offer["number"],
            "request_key": f"key-{uuid.uuid4().hex}",
            "calling_numbers": _tick(["+919848022338", offer["e164"]]),
        }
        bought = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert bought.status_code == 201, bought.text
        assert bought.json()["calling_number_confirmed"] is True
        e164 = bought.json()["e164"]

        # A replay of the same press records nothing new and still says it is confirmed.
        rows = await _rows(tenant_id)
        again = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert again.json()["replayed"] is True
        assert again.json()["calling_number_confirmed"] is True
        assert await _rows(tenant_id) == rows

        read = (await http.get(NOTICE, headers=headers)).json()
    async with tenant_session(tenant_id) as session:
        declaration = await read_declaration(session, tenant_id=tenant_id)
    assert declaration.attested and declaration.state == "notified"
    assert set(declaration.declared_clis) == {"+919848022338", e164}
    assert e164 in read["confirmed_clis"] and e164 not in read["unconfirmed_rented"]


async def test_a_purchase_without_the_tick_leaves_the_number_to_confirm(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        offer = await _offered(http, headers)
        body = {"number": offer["number"], "request_key": f"key-{uuid.uuid4().hex}"}
        bought = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert bought.status_code == 201, bought.text
        assert bought.json()["calling_number_confirmed"] is False
        read = (await http.get(NOTICE, headers=headers)).json()
    assert await _rows(tenant_id) == 0
    assert read["unconfirmed_rented"] == [bought.json()["e164"]]


async def test_a_list_that_is_not_the_confirmed_numbers_plus_the_new_one_buys_nothing(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    await _declare(tenant_id, ["+919848022338"])
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        offer = await _offered(http, headers)
        # The screen lost the number confirmed earlier: recording this would withdraw it.
        body = {
            "number": offer["number"],
            "request_key": f"key-{uuid.uuid4().hex}",
            "calling_numbers": _tick([offer["e164"]]),
        }
        refused = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["type"].endswith("/a2p_declaration_numbers_changed")

        stale = {
            **body,
            "calling_numbers": {
                **_tick(["+919848022338", offer["e164"]]),
                "attestation_version": 1,
            },
        }
        refused = await http.post(
            "/v1/numbers/own/purchase", json=stale, headers=_buy_headers(headers)
        )
        assert refused.json()["type"].endswith("/a2p_declaration_version_stale"), refused.text
    assert vendor.sent("POST", "/phone-numbers/buy") == [], "bought behind a refused tick"
    assert await _rows(tenant_id) == 1


async def test_a_number_our_team_records_is_listed_unconfirmed_until_the_business_confirms(
    vendor: BolnaDouble,  # noqa: F811 - the fixture
) -> None:
    tenant_id = await _client()
    await _declare(tenant_id, ["+919848022338"])
    # Unique per run: a live e164 is unique across every tenant.
    recorded = f"+91804{uuid.uuid4().int % 10_000_000:07d}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, dlt_status, "
                "created_at, updated_at) VALUES (:id, :tid, :e, '160', 'registered', "
                "now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "e": recorded},
        )
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        read = (await http.get(NOTICE, headers=headers)).json()
        assert read["unconfirmed_rented"] == [recorded]
        assert read["confirmed_clis"] == ["+919848022338"]

        # The inline confirm: the confirmed numbers plus this one, on the same route.
        confirmed = await http.post(
            NOTICE, json=_tick([*read["confirmed_clis"], recorded]), headers=headers
        )
        assert confirmed.status_code == 201, confirmed.text
        assert confirmed.json()["unconfirmed_rented"] == []
        assert set(confirmed.json()["confirmed_clis"]) == {"+919848022338", recorded}
