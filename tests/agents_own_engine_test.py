"""What a screen says about an agent is about the engine the agent works on (D-1097).

While agents are being moved, or one is being tried, the engine in use is not every agent's. The
account here works on `pipecat` with another one selected, so anything still asked of the engine
in use answers for the wrong one.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from apps.api.agents.transfer_providers.registry import PLATFORM_CANNOT_TRANSFER
from apps.api.agents.where_it_works import engines_of_account
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import on_engine, outage
from apps.api.ops import routes as ops_routes
from sqlalchemy import text
from tests.agent_lifecycle_test import _tenant
from tests.engine_setup_routes_test import _client, _operator
from tests.engine_switch_test import (  # noqa: F401 - pytest fixtures
    Account,
    NamedEngine,
    _select,
    account,
    engines,
)


@pytest_asyncio.fixture
async def moved(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Account:
    await account.move("pipecat")
    _select(monkeypatch, "bolna")
    return account


async def _owner(account: Account) -> dict[str, str]:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        user, slug = (
            await session.execute(
                text(
                    "SELECT m.user_id, o.slug FROM memberships m JOIN organizations o "
                    "ON o.id = m.tenant_id WHERE m.role = 'owner'"
                )
            )
        ).one()
    return {"Authorization": f"Bearer dev:client:{user}", "X-Org-Slug": str(slug)}


async def _get(path: str, headers: dict[str, str]) -> dict[str, Any]:
    async with _client() as http:
        answer = await http.get(path, headers=headers)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


async def test_the_settings_a_call_ignores_are_its_own_engines(moved: Account) -> None:
    """Bolna takes no filler line and no loudness; our own loop does. The agent speaks Telugu, in
    which no voice follows an emotion."""
    headers = await _owner(moved)
    agent = f"/v1/agents/{moved.agent_id}"
    handling = await _get(f"{agent}/call-handling", headers)
    assert "filler_lines" not in handling["bounds"]["not_followed"]
    voice = await _get(f"{agent}/voice-tuning", headers)
    assert voice["options"]["not_followed"] == ["emotion"]
    admin = f"/v1/admin/tenants/{moved.tenant_id}/agents/{moved.agent_id}"
    turns = await _get(f"{admin}/turn-detection", await _operator())
    assert turns["modes"], "our loop has turn detection modes, and Bolna none"
    theirs = await _get(f"{admin}/voice-tuning", await _operator())
    assert theirs["options"]["not_followed"] == ["emotion"]


async def test_the_hand_over_note_is_about_its_own_engine(
    moved: Account,
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here = engines["bolna"]
    monkeypatch.setattr(
        here, "capabilities", here.capabilities.model_copy(update={"in_call_handoff": False})
    )
    path = f"/v1/agents/{moved.agent_id}/handoff"
    headers = await _owner(moved)
    assert (await _get(path, headers))["unavailable_reason"] != PLATFORM_CANNOT_TRANSFER
    await moved.move("bolna")
    assert (await _get(path, headers))["unavailable_reason"] == PLATFORM_CANNOT_TRANSFER


async def test_calls_are_paused_only_for_the_clients_of_the_engine_that_stopped(
    moved: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outage, "alert", lambda *_a, **_kw: None)
    _tenant_id, _agent, _token = await _tenant()
    with on_engine("pipecat"):
        await outage.note_dial_failure()
        await outage.note_dial_failure()
        assert await outage.hold_is_on()
    async with tenant_session(moved.tenant_id) as session:
        assert await engines_of_account(session) == ("pipecat",)
    said = await _get("/v1/phone-service", await _owner(moved))
    assert said["state"] == "not_answering" and said["since"] is not None
    with on_engine("pipecat"):
        await outage._lift()
    with on_engine("bolna"):
        await outage.note_dial_failure()
        await outage.note_dial_failure()
    assert (await _get("/v1/phone-service", await _owner(moved)))["state"] == "answering"


async def test_the_drift_totals_count_every_engine_the_sweep_reads(
    moved: Account,
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def live(names: tuple[str, ...]) -> int:
        monkeypatch.setattr(
            ops_routes, "engines_holding_credentials", lambda: [engines[n] for n in names]
        )
        async with untenanted_session() as session:
            found = await ops_routes._platform_out(session, load_shed_mode="normal")
        return found.engine_drift.live_agents

    assert await live(("bolna", "pipecat")) == await live(("bolna",)) + await live(("pipecat",))
    assert await live(("pipecat",)) >= 3, "its own, its line's and its campaign's"
