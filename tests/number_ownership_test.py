"""Who pays for a number, kept while the platform that answers it changes.

A number our own Plivo account rents (the main account or a client's sub-account) is ours whichever
engine answers it: the client pays one rent, and it can be released, held and forwarded to. One a
client brought is the client's. Plivo is `plivo_subaccount_fakes.PlivoReseller`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.billing.cost_attestations import AttestedCost
from apps.api.campaigns import number_accounts, number_supply
from apps.api.campaigns.number_holds import place_holds
from apps.api.campaigns.number_pricing import AttestedNumberPrice
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine.carriers import PlivoCarrier, install_carrier, number_handle, on_our_plivo
from apps.api.engine.number_shapes import listed_handle, on_our_carrier, renting_carrier
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.forwarding.service import calevate_numbers
from apps.api.ops import engine_gone
from apps.workers import number_rental
from calevate_shared.engine import ProvisionedNumber
from calevate_shared.engine_scope import vendor_id
from sqlalchemy import text
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.engine_switch_test import Account, NamedEngine, _select
from tests.engine_switch_test import account as account
from tests.engine_switch_test import engines as engines
from tests.number_accounts_test import _e164, _headers, _http
from tests.plivo_subaccount_fakes import MAIN_AUTH, PlivoReseller
from tests.plivo_subaccounts_test import plivo as plivo

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _priced(monkeypatch: pytest.MonkeyPatch) -> None:
    async def price(_session: Any) -> AttestedNumberPrice:
        return AttestedNumberPrice(
            id=uuid.uuid4(),
            inr_per_month=Decimal("700"),
            source="test",
            attested_at=datetime.now(UTC),
        )

    monkeypatch.setattr(number_accounts, "attested_price_inr", price)


def _held(plivo: PlivoReseller, e164: str, *, subaccount: str | None = None) -> None:
    plivo.numbers[e164[1:]] = {
        "number": e164[1:],
        "voice_enabled": True,
        "subaccount": subaccount,
        "application": None,
    }


def _lists(monkeypatch: pytest.MonkeyPatch, engines: dict[str, NamedEngine], e164: str) -> str:
    """Both platforms list the number: our loop from Plivo, Bolna as one it does not rent.
    Bolna's handle for it."""
    raw = f"bolna:{uuid.uuid4()}"

    async def on_bolna() -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(
                e164=e164, provider="plivo", engine_number_ref=raw, engine_owned=False
            )
        ]

    async def on_our_loop() -> Sequence[ProvisionedNumber]:
        ref = number_handle("plivo", e164[1:])
        return [
            ProvisionedNumber(e164=e164, provider="plivo", engine_number_ref=ref, engine_owned=True)
        ]

    monkeypatch.setattr(engines["bolna"], "list_engine_numbers", on_bolna)
    monkeypatch.setattr(engines["pipecat"], "list_engine_numbers", on_our_loop)
    return raw


async def _give(account: Account, provider: str, e164: str) -> Any:
    async with _http() as http:
        return await http.post(
            f"/v1/admin/tenants/{account.tenant_id}/numbers",
            json={"e164": e164, "series": "standard", "provider": provider, "direction": "both"},
            headers={
                **await _headers(),
                "X-Confirm-Action": f"provision_number:{account.tenant_id}",
            },
        )


async def _row(account: Account, e164: str) -> Any:
    async with tenant_session(account.tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT id, provider, engine_number_ref, engine_owned, client_inr_per_month, "
                    "inbound_line_id FROM phone_numbers WHERE e164 = :e AND released_at IS NULL"
                ),
                {"e": e164},
            )
        ).one()


async def _rents_charged(account: Account) -> int:
    async with tenant_session(account.tenant_id) as session:
        return int(
            await session.scalar(
                text(
                    "SELECT (SELECT count(*) FROM credit_ledger "
                    "WHERE meta->>'kind' = 'number_rental') "
                    "+ (SELECT count(*) FROM one_time_charges WHERE kind = 'number_rental')"
                )
            )
            or 0
        )


async def _meter(
    account: Account, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[str], list[Decimal]]:
    """What the monthly cost run asked the rent of, and every rent metered for this client."""
    asked: list[str] = []

    async def only() -> list[uuid.UUID]:
        return [account.tenant_id]

    async def attested(_session: Any, *, subject: Any, at: datetime) -> AttestedCost:
        asked.append(subject)
        return AttestedCost(
            subject=subject,
            value=Decimal("250") if subject == "carrier_number_month" else Decimal("400"),
            effective_from=at,
            attested_at=at,
            attested_by=None,
            source_note="fixture",
        )

    monkeypatch.setattr(number_rental, "_directory", only)
    monkeypatch.setattr(number_rental, "attested_cost", attested)
    await number_rental.meter_number_rentals({"job_try": 3})
    async with tenant_session(account.tenant_id) as session:
        costs = await session.scalars(
            text("SELECT unit_cost_paid FROM usage_events WHERE unit_type = 'number_rental'")
        )
        return asked, [Decimal(c) for c in costs]


# --- the handle says who rents it ----------------------------------------------------------------


async def test_a_handle_says_which_carrier_of_ours_rents_the_number() -> None:
    carried = on_our_carrier("bolna:abc", "plivo")
    assert carried == "bolna:plivo:abc" == on_our_carrier(carried, "plivo")
    assert listed_handle(carried) == "bolna:abc" == listed_handle("bolna:abc")
    assert renting_carrier(carried) == "plivo" == renting_carrier("pipecat:plivo:9180")
    assert renting_carrier("pipecat:exotel:SID1") == "exotel"
    for other in (None, "", "bolna:abc", "bolna:trunk-1", "num_1"):
        assert renting_carrier(other) is None
    # Our own loop's list names the carrier itself.
    assert listed_handle("pipecat:plivo:9180") == "pipecat:plivo:9180"


# --- recorded on Bolna ---------------------------------------------------------------------------


async def test_a_number_of_our_plivo_account_recorded_on_bolna_is_ours(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    raw = _lists(monkeypatch, engines, number)
    given = await _give(account, "bolna", number)
    assert given.status_code == 201, given.text
    row = await _row(account, number)
    assert (row.provider, row.engine_owned) == ("bolna", True)
    assert row.engine_number_ref == on_our_carrier(raw, "plivo")
    assert row.client_inr_per_month == Decimal("700")
    assert await _rents_charged(account) == 1
    async with tenant_session(account.tenant_id) as session:
        assert row.id in {n.id for n in await calevate_numbers(session)}
        assert row.id in await place_holds(
            session, tenant_id=account.tenant_id, reason="account_closed"
        )
    # What it costs us is the carrier's rent, not Bolna's.
    asked, costs = await _meter(account, monkeypatch)
    assert "carrier_number_month" in asked and costs == [Decimal("250")]


async def test_a_number_the_client_brought_stays_the_clients(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    raw = _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    row = await _row(account, number)
    assert (row.engine_owned, row.engine_number_ref) == (False, raw)
    assert row.client_inr_per_month is None and await _rents_charged(account) == 0
    async with tenant_session(account.tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await number_supply.release_number(session, engines["bolna"], number_id=row.id)
    assert refused.value.code == "number_not_ours_to_release"


async def test_a_number_in_another_clients_sub_account_is_not_given_on_bolna(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number, subaccount=plivo.make_subaccount("another client's"))
    _lists(monkeypatch, engines, number)
    refused = await _give(account, "bolna", number)
    assert refused.json()["type"].endswith("carrier_number_tied_to_account")


# --- moved between our loop and Bolna ------------------------------------------------------------


async def test_a_number_moves_to_bolna_and_back_on_one_record_and_one_rent(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    number = _e164()
    _held(plivo, number)
    raw = _lists(monkeypatch, engines, number)
    assert (await _give(account, "pipecat", number)).status_code == 201
    first = await _row(account, number)
    assert first.inbound_line_id == account.line_id and await _rents_charged(account) == 1

    _select(monkeypatch, "bolna")
    await account.move("bolna")
    async with _http() as http:
        path = "/v1/admin/numbers/accounts/bolna/held"
        nobody = await http.get(path, headers=await _headers())
        theirs = await http.get(
            path, params={"tenant_id": str(account.tenant_id)}, headers=await _headers()
        )
    assert nobody.json() == []
    assert [(n["e164"], n["moves"]) for n in theirs.json()] == [(number, True)]

    moved = await _give(account, "bolna", number)
    assert moved.status_code == 201, moved.text
    assert moved.json()["id"] == str(first.id) and moved.json()["answered_by_line"]
    on_bolna = await _row(account, number)
    carried = on_our_carrier(raw, "plivo")
    assert (on_bolna.provider, on_bolna.engine_number_ref) == ("bolna", carried)
    assert (on_bolna.engine_owned, on_bolna.inbound_line_id) == (True, account.line_id)
    assert engines["bolna"].inbound_agent_for(carried) == (await account.refs())["line"]

    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    back = await _give(account, "pipecat", number)
    assert back.json()["id"] == str(first.id), back.text
    home = await _row(account, number)
    assert tuple(home) == tuple(first)
    assert engines["bolna"].inbound_agent_for(carried) is None
    assert engines["pipecat"].inbound_agent_for(home.engine_number_ref) is not None
    assert await _rents_charged(account) == 1
    _asked, costs = await _meter(account, monkeypatch)
    assert costs == [Decimal("250")]


async def test_a_number_does_not_move_to_a_platform_its_agent_is_not_on(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    refused = await _give(account, "pipecat", number)
    assert refused.json()["type"].endswith("number_agent_elsewhere")
    assert (await _row(account, number)).provider == "bolna"


async def test_a_number_the_platform_does_not_take_stays_recorded_where_it_was(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    before = await _row(account, number)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    async def refuses(*_a: Any) -> None:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="No", detail="No")

    with monkeypatch.context() as failing:
        failing.setattr(engines["pipecat"], "bind_inbound_number", refuses)
        failed = await _give(account, "pipecat", number)
    assert failed.json()["type"].endswith("number_not_moved")
    assert tuple(await _row(account, number)) == tuple(before)
    assert (await _give(account, "pipecat", number)).status_code == 201
    assert (await _row(account, number)).provider == "pipecat"


async def test_a_number_taken_back_and_recorded_again_is_not_charged_twice(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three records of one number in one month: the first paid for it, the second was covered by
    the first, and the third by the second."""
    number = _e164()
    _held(plivo, number)
    _lists(monkeypatch, engines, number)
    for _record in range(3):
        assert (await _give(account, "bolna", number)).status_code == 201
        held = await _row(account, number)
        _asked, costs = await _meter(account, monkeypatch)
        assert costs == [Decimal("250")]
        assert await _rents_charged(account) == 1
        async with tenant_session(account.tenant_id) as session:
            await number_supply.release_number(
                session, engines["bolna"], number_id=held.id, keep=True, knowingly=True
            )
    assert number[1:] in plivo.numbers


# --- given up ------------------------------------------------------------------------------------


async def test_bolna_giving_up_our_number_ends_the_rent_at_the_phone_company(
    plivo: PlivoReseller,
) -> None:
    number, held = _e164(), str(uuid.uuid4())
    _held(plivo, number)
    vendor = BolnaDouble()
    vendor.numbers[held] = {"id": held, "phone_number": number, "telephony_provider": "plivo"}
    engine = over(vendor)
    await engine.release_number(
        ProvisionedNumber(e164=number, engine_number_ref=f"bolna:plivo:{held}")
    )
    assert held not in vendor.numbers and number[1:] not in plivo.numbers


async def test_our_number_is_given_up_though_the_platform_answering_it_is_out_of_reach(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    row = await _row(account, number)
    monkeypatch.setattr(number_supply, "number_holder_in_reach", lambda _provider: False)
    async with tenant_session(account.tenant_id) as session:
        await number_supply.release_number(
            session, engines["pipecat"], number_id=row.id, knowingly=True
        )
    assert number[1:] not in plivo.numbers


async def test_an_engine_is_not_closed_while_it_answers_numbers_we_rent(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    async def only() -> list[uuid.UUID]:
        return [account.tenant_id]

    monkeypatch.setattr(engine_gone, "_accounts", only)
    actor = Principal(user_id=uuid.uuid4(), tenant_id=None, realm="admin", role="superadmin")
    with pytest.raises(ProblemError) as refused:
        await engine_gone.close_records(
            "bolna", label="Bolna", actor=actor, ip=None, knowingly=True
        )
    assert refused.value.code == "engine_answers_our_numbers"
    assert (await _give(account, "pipecat", number)).status_code == 201
    await engine_gone.close_records("bolna", label="Bolna", actor=actor, ip=None, knowingly=True)
    assert (await _row(account, number)).provider == "pipecat"


async def test_the_number_check_knows_our_number_on_bolna(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number = _e164()
    _held(plivo, number)
    raw = _lists(monkeypatch, engines, number)
    assert (await _give(account, "bolna", number)).status_code == 201
    assert vendor_id(raw) in (await _row(account, number)).engine_number_ref

    async def only() -> list[uuid.UUID]:
        return [account.tenant_id]

    raised: list[str] = []
    monkeypatch.setattr(number_rental, "_directory", only)
    monkeypatch.setattr(number_rental, "alert", lambda _stage, code, **_kw: raised.append(code))
    assert get_settings().engine == "bolna"
    await number_rental.reconcile_engine_numbers({})
    assert raised == []


# --- what Plivo cannot say, and what is not ours to move -----------------------------------------


async def test_a_number_that_is_not_ours_is_not_moved_off_the_platform_it_is_on(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoReseller,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    number = _e164()
    _lists(monkeypatch, engines, number)
    assert (await _give(account, "pipecat", number)).status_code == 201
    before = await _row(account, number)
    refused = await _give(account, "bolna", number)
    assert refused.status_code == 409, refused.text
    assert tuple(await _row(account, number)) == tuple(before)


async def test_without_a_plivo_account_of_ours_no_number_is_ours_there(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = _e164()
    _held(plivo, number)
    assert await on_our_plivo(number) is not None
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    assert await on_our_plivo(number) is None


async def test_plivo_failing_to_answer_is_not_read_as_the_clients_number() -> None:
    """Recorded as the client's, it would be rented by us and charged to nobody."""

    def refuses(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "not authorised"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(refuses), base_url="https://api.plivo.com"
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(get_settings(), "plivo_auth_id", MAIN_AUTH)
        patch.setattr(get_settings(), "plivo_auth_token", "token")
        install_carrier(PlivoCarrier(client))
        try:
            with pytest.raises(EngineRejectedError):
                await on_our_plivo(_e164())
        finally:
            install_carrier(None)
