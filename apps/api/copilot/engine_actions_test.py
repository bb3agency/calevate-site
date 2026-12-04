"""Pip's actions on an agent, its calls and its numbers, with the account on Bolna and on our own
call loop, and on one while the account is being moved to the other. Both are stand-ins, each of
which refuses a handle that is not its own."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from calevate_shared.config import SELECTABLE_ENGINES
from sqlalchemy import text
from tests.conftest import declare_calling_numbers_for_tests, fund_wallet
from tests.engine_switch_test import (
    Account,
    NamedEngine,
    _number_on,
    _select,
    account,
    engines,
)

from apps.api.copilot import write_tools
from apps.api.copilot.write_tools_test import _confirm, _principal
from apps.api.db.session import tenant_session

__all__ = ["account", "engines"]

#: The engine the agent is on, and the one selected.
_NEW = sorted(n for n in SELECTABLE_ENGINES if n != "thinnest" and n != "fake")
_PLACES = [*((name, name) for name in _NEW), (_NEW[0], _NEW[1])]


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _approve(place: Account, name: str, args: dict[str, Any]) -> Any:
    user_id = (await _one(place.tenant_id, "SELECT user_id FROM memberships LIMIT 1"))[0]
    actor = write_tools.actor_for(_principal(place.tenant_id, user_id))
    proposal = await write_tools.plan_write(name, json.dumps(args), actor=actor)
    return await _confirm(place.tenant_id, user_id, proposal.token)


async def _put_on(monkeypatch: pytest.MonkeyPatch, place: Account, on: str, selected: str) -> None:
    _select(monkeypatch, on)
    if on != "bolna":
        await place.move(on)
    _select(monkeypatch, selected)


@pytest.mark.parametrize(("on", "selected"), _PLACES)
async def test_settings_reach_the_engine_the_agent_is_on(
    monkeypatch: pytest.MonkeyPatch,
    engines: dict[str, NamedEngine],
    account: Account,
    on: str,
    selected: str,
) -> None:
    await _put_on(monkeypatch, account, on, selected)
    updated: list[str] = []
    for name, engine in engines.items():
        before = engine.update_agent

        async def update(ref: str, cfg: Any, *, _before: Any = before, _name: str = name) -> None:
            updated.append(_name)
            await _before(ref, cfg)

        monkeypatch.setattr(engine, "update_agent", update)
    done = await _approve(
        account,
        "agent_settings_set",
        {
            "agent_id": str(account.agent_id),
            "changes": [{"setting": "longest_call_minutes", "value": "5"}],
            "scope": "this_agent",
        },
    )
    assert done.applied is True, done.detail
    assert updated and set(updated) == {on}
    assert all(ref.startswith(f"{on}:") for ref in (await account.refs()).values())


@pytest.mark.parametrize(("on", "selected"), _PLACES)
async def test_a_call_pip_places_goes_out_where_the_agent_is(
    monkeypatch: pytest.MonkeyPatch,
    engines: dict[str, NamedEngine],
    account: Account,
    on: str,
    selected: str,
) -> None:
    await _put_on(monkeypatch, account, on, selected)
    await fund_wallet(account.tenant_id)
    await _number_on(account, on, line=False)
    await declare_calling_numbers_for_tests(account.tenant_id, account.agent_id)

    async def allows(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(allowed=True, rule=None, reason=None)

    for module in ("compliance.service", "crm.one_call", "crm.lead_dial"):
        monkeypatch.setattr(f"apps.api.{module}.check_dispatch", allows)
    done = await _approve(
        account,
        "call_place",
        {
            "lead_id": None,
            "phone": f"90{uuid.uuid4().int % 10**8:08d}",
            "name": "Ravi",
            "agent_id": str(account.agent_id),
            "note": None,
        },
    )
    assert done.applied is True, done.detail
    call = await _one(
        account.tenant_id, "SELECT engine_call_id FROM calls WHERE lead_id IS NOT NULL"
    )
    assert call is not None and str(call[0]).startswith(f"{on}:")


@pytest.mark.parametrize(("on", "selected"), _PLACES)
async def test_switching_an_agent_off_reaches_the_engine_it_is_on(
    monkeypatch: pytest.MonkeyPatch,
    engines: dict[str, NamedEngine],
    account: Account,
    on: str,
    selected: str,
) -> None:
    await _put_on(monkeypatch, account, on, selected)
    done = await _approve(account, "agent_deactivate", {"agent_id": str(account.agent_id)})
    assert done.applied is True, done.detail
    row = await _one(
        account.tenant_id, "SELECT status FROM agents WHERE id = :a", a=account.agent_id
    )
    assert row[0] == "paused"


@pytest.mark.parametrize("on", _NEW)
async def test_pip_offers_no_number_it_cannot_buy_or_give_up_there(
    monkeypatch: pytest.MonkeyPatch, engines: dict[str, NamedEngine], account: Account, on: str
) -> None:
    await _put_on(monkeypatch, account, on, on)
    ref = await _number_on(account, on, line=False)
    number = await _one(
        account.tenant_id, "SELECT id FROM phone_numbers WHERE engine_number_ref = :r", r=ref
    )
    with pytest.raises(write_tools.WriteRefusedError) as buy:
        await _approve(
            account,
            "number_buy",
            {"city": "Hyderabad", "agent_id": None, "direction": "both"},
        )
    assert "not bought in the app" in buy.value.reason
    with pytest.raises(write_tools.WriteRefusedError) as release:
        await _approve(account, "number_release", {"number_id": str(number[0])})
    assert release.value.plain == "This number is managed for you. Contact support to release it."
