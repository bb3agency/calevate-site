"""The go-live guide where clients do not buy a number themselves (D-859, D-1099)."""

from __future__ import annotations

from typing import Any

import pytest
from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.engine_switch_test import Account, NamedEngine, _select
from tests.engine_switch_test import account as account
from tests.engine_switch_test import engines as engines
from tests.new_number_test import _http, _old_only, _owner, _verify
from tests.new_number_test import plivo as plivo
from tests.new_number_test import store as store
from tests.number_papers_fakes import PlivoAccount

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


async def test_the_go_live_guide_says_who_gets_the_number_where_clients_do_not_buy_one(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is no calling account of its own to wait for there: the owner asks for the number,
    sends what is wanted, and is told when the rest is with us."""
    _select(monkeypatch, "pipecat")
    await _old_only(account)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(text("UPDATE phone_numbers SET released_at = now()"))

    async with _http(await _owner(account)) as owner:

        async def guide() -> dict[str, Any]:
            return dict((await owner.get("/v1/go-live")).json())

        first = await guide()
        assert first["number"] == "locked"
        assert first["move"] == {"state": "done", "agents": [], "total": 0}

        await _verify(account)
        assert (await guide())["number"] == "ask"
        assert (await owner.post("/v1/new-number/start")).status_code == 200
        assert (await guide())["number"] == "being_got"

        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE new_number_tasks SET certificate_wanted = 'registration', "
                    "certificate_asked_at = now()"
                )
            )
        assert (await guide())["number"] == "send_certificate"
