"""Giving a client a phone number from one of our own accounts (D-1097).

Pinned: the account of an engine not in use yet is offered, since a client gets its number there
before the switch; a number another client has is never offered; a number given goes on the
client's first line, is paid for by the client from today and can be taken back without giving
it up; a bought number is recorded with the rent it will cost.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from apps.api.agents.trial_calls import trial_calling_ready
from apps.api.campaigns import new_number_papers, number_accounts
from apps.api.campaigns.number_pricing import AttestedNumberPrice
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine.carrier_refusals import NUMBER_TIED_TO_ACCOUNT
from apps.api.engine.hosted_platform import settings_not_followed
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.conftest import create_org_with_receptionist
from tests.engine_switch_test import Account, NamedEngine, _select
from tests.engine_switch_test import account as account
from tests.engine_switch_test import engines as engines
from whyb_shared.engine import AvailableNumber, ProvisionedNumber

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


def _e164() -> str:
    return f"+9180{uuid.uuid4().int % 10**8:08d}"


async def _headers(role: str = "superadmin") -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with admin_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops Numbers', :role, now(), now())"
            ),
            {"id": admin_id, "role": role},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _hold(
    monkeypatch: pytest.MonkeyPatch, engine: NamedEngine, *numbers: str, rent: str = "5"
) -> None:
    async def listed() -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(
                e164=e164,
                provider="plivo",
                engine_number_ref=f"{engine.name}:{e164[1:]}",
                engine_owned=True,
                monthly_rental_usd=Decimal(rent),
            )
            for e164 in numbers
        ]

    monkeypatch.setattr(engine, "list_engine_numbers", listed)


async def _row(account: Account, number_id: str) -> Any:
    async with tenant_session(account.tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT provider, engine_number_ref, engine_owned, monthly_rental_usd, "
                    "client_inr_per_month, inbound_line_id, released_at, direction "
                    "FROM phone_numbers WHERE id = :id"
                ),
                {"id": number_id},
            )
        ).one()


async def _give(account: Account, provider: str, e164: str, headers: dict[str, str]) -> Any:
    async with _http() as http:
        return await http.post(
            f"/v1/admin/tenants/{account.tenant_id}/numbers",
            json={"e164": e164, "series": "standard", "provider": provider, "direction": "both"},
            headers={**headers, "X-Confirm-Action": f"provision_number:{account.tenant_id}"},
        )


async def test_the_next_engines_account_is_offered_before_the_switch(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await _headers()
    free, taken = _e164(), _e164()
    _hold(monkeypatch, engines["pipecat"], free, taken)
    async with _http() as http:
        accounts = await http.get("/v1/admin/numbers/accounts", headers=headers)
        assert accounts.status_code == 200, accounts.text
        assert [(a["engine"], a["in_use"]) for a in accounts.json()] == [
            ("bolna", True),
            ("pipecat", False),
        ]
        given = await _give(account, "pipecat", taken, headers)
        assert given.status_code == 201, given.text
        held = await http.get("/v1/admin/numbers/accounts/pipecat/held", headers=headers)
        assert [n["e164"] for n in held.json()] == [free]
        unknown = await http.get("/v1/admin/numbers/accounts/plivo/held", headers=headers)
        assert unknown.json()["type"].endswith("number_account_not_reachable")


async def test_a_number_given_is_ours_is_on_the_first_line_and_is_paid_for_by_the_client(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await _headers()

    async def priced(_session: AsyncSession) -> AttestedNumberPrice:
        return AttestedNumberPrice(
            id=uuid.uuid4(),
            inr_per_month=Decimal("700"),
            source="test",
            attested_at=datetime.now(UTC),
        )

    monkeypatch.setattr(number_accounts, "attested_price_inr", priced)
    number = _e164()
    _hold(monkeypatch, engines["bolna"], number)
    given = await _give(account, "bolna", number, headers)
    assert given.status_code == 201, given.text
    row = await _row(account, given.json()["id"])
    assert row.provider == "bolna"
    assert row.engine_number_ref == f"bolna:{number[1:]}"
    assert row.engine_owned is True
    assert row.monthly_rental_usd == Decimal("5")
    assert row.client_inr_per_month == Decimal("700")
    assert row.inbound_line_id == account.line_id
    assert given.json()["answered_by_line"]

    # Taken back: off the client, still ours, and free to give again.
    async with _http() as http:
        back = await http.post(
            f"/v1/admin/numbers/tenants/{account.tenant_id}/{given.json()['id']}/release?keep=true",
            headers={
                **headers,
                "X-Confirm-Action": (
                    f"give_up_last_number:{account.tenant_id}:{given.json()['id']}"
                ),
            },
        )
        assert back.status_code == 204, back.text
    assert (await _row(account, given.json()["id"])).released_at is not None
    assert [n.e164 for n in await number_accounts.free_numbers("bolna")] == [number]


async def test_another_clients_number_is_not_put_under_this_ones_documents(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two operators with the same list open. The second press is refused, and the phone company
    is not asked to move the first client's number into the second one's name."""
    headers, number = await _headers(), _e164()
    _hold(monkeypatch, engines["bolna"], number)
    assert (await _give(account, "bolna", number, headers)).status_code == 201
    asked: list[str] = []

    async def moved(*_args: Any, e164: str, **_more: Any) -> None:
        asked.append(e164)

    monkeypatch.setattr(new_number_papers, "put_in_own_name", moved)
    other = await create_org_with_receptionist(
        name="Second Co",
        slug=f"second-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    async with _http() as http:
        refused = await http.post(
            f"/v1/admin/tenants/{other['id']}/numbers",
            json={
                "e164": number,
                "series": "standard",
                "provider": "bolna",
                "direction": "both",
            },
            headers={**headers, "X-Confirm-Action": f"provision_number:{other['id']}"},
        )
    assert refused.status_code == 409 and refused.json()["type"].endswith("number_taken")
    assert asked == []


async def test_a_number_on_an_engine_not_in_use_waits_on_the_line_without_being_bound(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await _headers()
    number = _e164()
    _hold(monkeypatch, engines["pipecat"], number)
    given = await _give(account, "pipecat", number, headers)
    row = await _row(account, given.json()["id"])
    assert row.inbound_line_id == account.line_id
    assert engines["pipecat"].inbound_agent_for(row.engine_number_ref) is None
    # The switch makes the line there, and the line's numbers ring from then on.
    from apps.api.inbound.publish import put_line_live

    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert (
        engines["pipecat"].inbound_agent_for(row.engine_number_ref)
        == (await account.refs())["line"]
    )


@pytest.mark.parametrize(("recorded", "stated"), [(None, None), ("INR", "INR"), ("USD", "USD")])
async def test_a_rent_is_named_in_the_currency_of_the_account_that_charges_it(
    account: Account,
    engines: dict[str, NamedEngine],
    monkeypatch: pytest.MonkeyPatch,
    recorded: str | None,
    stated: str | None,
) -> None:
    """Plivo's is in what an operator confirmed, and in nothing while nobody has: 2.50 of a
    number that is ₹200 a month must not be read as rupees (D-1138)."""
    monkeypatch.setattr(get_settings(), "plivo_rent_currency", recorded)
    monkeypatch.setattr(get_settings(), "plivo_inr_per_usd", None)
    headers = await _headers()
    number = _e164()
    _hold(monkeypatch, engines["pipecat"], number)
    async with _http() as http:
        accounts = (await http.get("/v1/admin/numbers/accounts", headers=headers)).json()
        assert {a["engine"]: a["rent_currency"] for a in accounts} == {
            "bolna": "USD",
            "pipecat": stated,
        }
    await _give(account, "pipecat", number, headers)
    async with _http() as http:
        rows = (
            await http.get(f"/v1/admin/numbers/tenants/{account.tenant_id}", headers=headers)
        ).json()
    assert [r["rent_currency"] for r in rows if r["e164"] == number] == [stated]


async def test_a_rent_plivo_states_as_2_50_reads_200_rupees_once_confirmed(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production's first Plivo number: 2.50 from the API, ₹200 in Plivo's console (19 Dec 2026),
    the same before it is given to a client and from the figure its row keeps after."""
    cfg = get_settings()
    monkeypatch.setattr(cfg, "plivo_rent_currency", None)
    monkeypatch.setattr(cfg, "plivo_inr_per_usd", None)
    # Another of Plivo's figures being confirmed says nothing of this one.
    monkeypatch.setattr(cfg, "plivo_price_list_currency", "INR")
    headers, number = await _headers(), _e164()
    _hold(monkeypatch, engines["pipecat"], number, rent="2.50")

    async def free() -> dict[str, Any]:
        async with _http() as http:
            rows = (
                await http.get("/v1/admin/numbers/accounts/pipecat/held", headers=headers)
            ).json()
        return next(r for r in rows if r["e164"] == number)

    async def given() -> dict[str, Any]:
        async with _http() as http:
            rows = (
                await http.get(f"/v1/admin/numbers/tenants/{account.tenant_id}", headers=headers)
            ).json()
        return next(r for r in rows if r["e164"] == number)

    assert (await free())["monthly_rental_inr"] is None
    await _give(account, "pipecat", number, headers)
    before = await given()
    assert (before["rent_currency"], before["monthly_rental_inr"]) == (None, None)

    monkeypatch.setattr(cfg, "plivo_rent_currency", "USD")
    assert (await given())["monthly_rental_inr"] is None, "nor while Plivo's rate is not known"
    monkeypatch.setattr(cfg, "plivo_inr_per_usd", Decimal(80))
    after = await given()
    assert (after["rent_currency"], after["monthly_rental_inr"]) == ("USD", "200")


async def test_buying_is_refused_until_permitted_and_then_records_the_rent(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await _headers()
    sold = _e164()

    async def searched(_query: Any) -> Sequence[AvailableNumber]:
        return [AvailableNumber(e164=sold, provider="plivo", monthly_price_usd=Decimal("5"))]

    monkeypatch.setattr(engines["pipecat"], "search_numbers", searched)
    async with _http() as http:
        accounts = (await http.get("/v1/admin/numbers/accounts", headers=headers)).json()
        # It names where the permission is recorded, and the way that needs none.
        assert all("Number Resale Authorization" in a["buying_blocked"] for a in accounts)
        refused = await http.get("/v1/admin/numbers/available?engine=pipecat", headers=headers)
        assert refused.json()["type"].endswith("number_resale_not_authorized")

        monkeypatch.setattr(get_settings(), "number_resale_authorization", "VNO-1")
        accounts = (await http.get("/v1/admin/numbers/accounts", headers=headers)).json()
        assert [a["buying_blocked"] for a in accounts] == [None, None]
        offers = (
            await http.get("/v1/admin/numbers/available?engine=pipecat", headers=headers)
        ).json()
        (offer,) = offers
        # Rented in the client's own name, so its documents are accepted first (D-1117).
        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text(
                    "INSERT INTO number_applications (id, tenant_id, account, status, vendor_ref, "
                    "filed_by, sent_at) VALUES (:id, :t, 'plivo', 'accepted', 'app-1', 'request', "
                    "now())"
                ),
                {"id": uuid.uuid4(), "t": account.tenant_id},
            )
        bought = await http.post(
            f"/v1/admin/numbers/tenants/{account.tenant_id}/buy",
            json={
                "e164": offer["e164"],
                "engine": "pipecat",
                "monthly_price_usd": offer["monthly_price_usd"],
                "direction": "both",
            },
            headers={**headers, "X-Confirm-Action": f"buy_number:{account.tenant_id}"},
        )
        assert bought.status_code == 201, bought.text
    row = await _row(account, bought.json()["id"])
    assert row.provider == "pipecat"
    assert row.direction == "both"
    assert row.monthly_rental_usd == Decimal(offer["monthly_price_usd"])
    assert row.inbound_line_id == account.line_id


async def test_a_free_trials_shared_number_works_on_the_engines_with_one_account(
    engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch, platform_line: Any
) -> None:
    monkeypatch.setattr(get_settings(), "trial_caller_number", None)
    assert not trial_calling_ready()
    number = _e164()
    monkeypatch.setattr(get_settings(), "trial_caller_number", number)
    assert trial_calling_ready()
    # And it is never offered to a client.
    await platform_line("trial_caller_number", number)
    _hold(monkeypatch, engines["bolna"], number)
    assert await number_accounts.free_numbers("bolna") == []


async def test_every_setting_a_call_ignores_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "plivo")
    assert {"loudness", "emotion", "waits_for_hello"} <= settings_not_followed("bolna")
    assert "background_sound" not in settings_not_followed("bolna")
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "trunk")
    assert "background_sound" in settings_not_followed("bolna")
    # Our own loop follows every one of them (D-1118).
    assert settings_not_followed("pipecat") == frozenset()


# --- a number in a client's own sub-account at the phone company (D-1126) -------------------------

_THEIRS = "SA1111111111111111"
#: Its own each run: the account table holds one row for a sub-account, across every client.
_OWN = f"SA{uuid.uuid4().hex[:16].upper()}"


def _hold_in(
    monkeypatch: pytest.MonkeyPatch, engine: NamedEngine, e164: str, account_ref: str
) -> None:
    async def listed() -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(
                e164=e164,
                provider="plivo",
                engine_number_ref=f"{engine.name}:{e164[1:]}",
                engine_owned=True,
                monthly_rental_usd=Decimal("5"),
                account_ref=account_ref,
            )
        ]

    monkeypatch.setattr(engine, "list_engine_numbers", listed)


async def _record(account: Account, e164: str, *, under_own_application: bool = False) -> Any:
    async with tenant_session(account.tenant_id) as session:
        return await number_accounts.record_held_number(
            session,
            tenant_id=account.tenant_id,
            provider="pipecat",
            e164=e164,
            series="standard",
            direction="both",
            agent_id=None,
            purpose=None,
            under_own_application=under_own_application,
        )


@pytest.fixture
def papers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The sub-account this client's accepted papers were filed for, and every number put in
    its own name."""
    state: dict[str, Any] = {"accepted_for": None, "moved": []}

    async def account_for(*_args: Any, **_kw: Any) -> str | None:
        return state["accepted_for"]

    async def put_in_own_name(*_args: Any, e164: str, **_kw: Any) -> None:
        state["moved"].append(e164)

    monkeypatch.setattr(new_number_papers, "account_for", account_for)
    monkeypatch.setattr(new_number_papers, "put_in_own_name", put_in_own_name)
    return state


async def test_a_number_kept_in_another_clients_sub_account_is_given_only_once_it_can_move(
    account: Account,
    engines: dict[str, NamedEngine],
    papers: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Taken back from one client with `keep`, a number stays in that client's sub-account under
    its papers. Given as it is, this client's calls on it would be placed as the other business.
    It is given once this client's own accepted papers will move it into its own account."""
    number = _e164()
    _hold_in(monkeypatch, engines["pipecat"], number, _THEIRS)
    with pytest.raises(ProblemError) as refused:
        await _record(account, number)
    assert refused.value.code == NUMBER_TIED_TO_ACCOUNT
    # Bought under its own papers is never moved, so it must already be in its own account.
    papers["accepted_for"] = _OWN
    with pytest.raises(ProblemError):
        await _record(account, number, under_own_application=True)
    assert papers["moved"] == []
    await _record(account, number)
    assert papers["moved"] == [number]


async def test_a_number_already_in_this_clients_own_sub_account_is_given(
    account: Account,
    engines: dict[str, NamedEngine],
    papers: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO carrier_accounts (id, tenant_id, carrier, name, vendor_ref, status, "
                "checked_at) VALUES (:id, :tid, 'plivo', 'whyb-own', :ref, 'active', now())"
            ),
            {"id": uuid.uuid4(), "tid": account.tenant_id, "ref": _OWN},
        )
    number = _e164()
    _hold_in(monkeypatch, engines["pipecat"], number, _OWN)
    assert (await _record(account, number, under_own_application=True)).number_id
