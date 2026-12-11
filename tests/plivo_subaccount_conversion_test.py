"""A free trial that pays, end to end, on our own loop with Plivo (D-1126, D-697, D-1020): no
sub-account while it is a trial; the first payment makes one; its papers are filed for it, its
number bought into it and answering through its own application; and its test calls move from the
shared number to its own."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from apps.api.agents.paid_test_calls import tests_from_own_number as rings_from_own_number
from apps.api.billing.first_payment import on_payment_credited
from apps.api.billing.trials import start_trial
from apps.api.campaigns import carrier_accounts
from apps.api.campaigns.carrier_accounts import ensure_carrier_account
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import carrier_accounts as carrier_jobs
from apps.workers import new_numbers as jobs
from apps.workers.fleet_walk import resumed_walk
from sqlalchemy import text
from tests.engine_switch_test import Account, NamedEngine, _select
from tests.engine_switch_test import account as account
from tests.engine_switch_test import engines as engines
from tests.new_number_test import (
    PlivoWithSubaccounts,
    _http,
    _on_board,
    _owner,
    _priced,
    _sells,
    _send,
    _verify,
)
from tests.new_number_test import plivo as plivo
from tests.new_number_test import store as store
from tests.number_accounts_test import _headers

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


async def _owed(tenant_id: Any) -> list[dict[str, Any]]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT payload FROM outbox_messages WHERE job = :job "
                "AND payload->>'tenant_id' = :t"
            ),
            {"job": carrier_accounts.CREATE_JOB, "t": str(tenant_id)},
        )
        return [dict(row) for row in rows.scalars()]


# --- a trial that pays, end to end ----------------------------------------------------------------


async def test_a_trial_that_pays_files_buys_and_tests_from_its_own_number_on_its_sub_account(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoWithSubaccounts,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(monkeypatch, "pipecat")
    tenant_id = account.tenant_id

    def this_one(name: str, tenants: Any, budget: Any) -> Any:
        return resumed_walk(name, [t for t in tenants if t == tenant_id], budget)

    monkeypatch.setattr(jobs, "resumed_walk", this_one)
    async with tenant_session(tenant_id) as session:
        # The shared fixture gives the account a number on every engine; a new trial has none.
        await session.execute(
            text("UPDATE phone_numbers SET released_at = now() WHERE released_at IS NULL")
        )
        await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    with pytest.raises(ProblemError):
        await ensure_carrier_account(tenant_id)
    assert plivo.subaccounts == {}

    # The first payment owes the sub-account; its job makes it.
    async with tenant_session(tenant_id) as session:
        assert await on_payment_credited(
            session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
        )
    (payload,) = await _owed(tenant_id)
    assert await carrier_jobs.create_carrier_account({}, payload) == "kept"
    (sub,) = plivo.subaccounts
    async with tenant_session(tenant_id) as session:
        # Paid with no number yet: tests still ring from the shared number.
        assert not await rings_from_own_number(session, tenant_id=tenant_id)

    await _verify(account)
    async with _http(await _headers()) as ops, _http(await _owner(account)) as owner:
        sent = await _send(ops, account)
        assert sent.status_code == 200, sent.text
        (filed,) = plivo.applications.values()
        assert filed["subaccount"] == sub
        plivo.decide("accepted")
        await jobs.check_number_applications({})
        detail = (await ops.get(f"/v1/admin/new-numbers/{tenant_id}")).json()
        assert detail["carrier_account"]["reference"] == sub
        assert detail["carrier_account"]["status"] == "active"
        assert detail["journey"]["application"]["account_reference"] == sub
        # The client's own screen says nothing about it.
        assert sub not in (await owner.get("/v1/new-number")).text

        _sells(monkeypatch, engines["pipecat"], plivo)
        _priced(monkeypatch)
        (offer,) = (await ops.get("/v1/admin/numbers/available?engine=pipecat")).json()
        bought = await ops.post(
            f"/v1/admin/numbers/tenants/{tenant_id}/buy",
            json={
                "e164": offer["e164"],
                "engine": "pipecat",
                "monthly_price_usd": offer["monthly_price_usd"],
                "direction": "both",
            },
            headers={"X-Confirm-Action": f"buy_number:{tenant_id}"},
        )
        assert bought.status_code == 201, bought.text
        assert (await _on_board(ops, account))["step"] != "number"
    rented = plivo.numbers[offer["e164"][1:]]
    assert rented["subaccount"] == sub
    app = plivo.voice_apps[rented["application"].rstrip("/").rsplit("/", 1)[1]]
    assert app["subaccount"] == sub and app["app_name"] == "calevate-calls"
    async with tenant_session(tenant_id) as session:
        assert await rings_from_own_number(session, tenant_id=tenant_id)
